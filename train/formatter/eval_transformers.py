"""Transformersで整形モデルを一括推論し、`voiceime.eval.report`用のJSONLを作る。"""

from __future__ import annotations

import argparse
import json
import os
import re
import statistics
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

import torch
import transformers
from transformers.generation.logits_process import LogitsProcessor, LogitsProcessorList

from voiceime.formatter.glossary import (
    DEFAULT_MAX_ENTRIES,
    DEFAULT_MIN_SCORE,
    GlossaryEntry,
    load_glossary,
    select_glossary,
)
from voiceime.formatter.prompt import needs_special_tokens, render_prompt
from voiceime.formatter.style import apply_output_style

from model_loader import load_formatter_model

MIN_MAX_TOKENS = 64
MAX_TOKENS_PER_INPUT_TOKEN = 1.5
THINK_PATTERN = re.compile(r"<think>.*?(</think>|$)", re.DOTALL)


@dataclass
class EvaluationJob:
    """1種類のASR入力、manifest、用語集除外条件をまとめる。"""

    name: str
    manifest: Path
    asr_run: Path
    excluded_terms: Path | None


@dataclass
class PreparedJob:
    """推論に必要なprompt、語彙、ASR遅延を準備した評価一式。"""

    name: str
    items: list[dict[str, Any]]
    glossary_size: int
    excluded_count: int


class PerRowLengthCap(LogitsProcessor):
    """各入力に対応する出力上限で行ごとにEOSを出し、長い行の終了を待たせない。"""

    def __init__(self, prompt_width: int, limits: list[int], eos_token_id: int):
        self.prompt_width = prompt_width
        self.limits = torch.tensor(limits, dtype=torch.long, device="cuda")
        self.eos_token_id = eos_token_id

    def __call__(self, input_ids: torch.LongTensor, scores: torch.FloatTensor) -> torch.FloatTensor:
        generated = input_ids.shape[1] - self.prompt_width
        stop_rows = self.limits <= generated
        scores[stop_rows] = -torch.inf
        scores[stop_rows, self.eos_token_id] = 0
        return scores


def read_jsonl(path: Path) -> list[dict[str, Any]]:
    """JSONLを読み、行番号とともに構文エラーを知らせる。"""
    rows = []
    with path.open(encoding="utf-8") as source:
        for line_number, line in enumerate(source, start=1):
            if not line.strip():
                continue
            try:
                row = json.loads(line)
            except json.JSONDecodeError as error:
                raise ValueError(f"{path}:{line_number}: JSONを読めません") from error
            if not isinstance(row, dict):
                raise ValueError(f"{path}:{line_number}: JSON objectが必要です")
            rows.append(row)
    return rows


def read_excluded_terms(path: Path | None) -> set[str]:
    """1行1語の一覧を読み、表記が完全一致する用語を除く。"""
    if path is None:
        return set()
    return {line.strip() for line in path.read_text(encoding="utf-8").splitlines() if line.strip()}


def prepare_job(
    job: EvaluationJob,
    tokenizer: Any,
    full_glossary: list[GlossaryEntry],
    max_glossary: int,
    min_score: float,
) -> PreparedJob:
    """manifestとASR runをidで結び、既定の絞り込みでpromptを作る。"""
    manifest_rows = read_jsonl(job.manifest)
    asr_rows = read_jsonl(job.asr_run)
    manifest_ids = [row.get("id") for row in manifest_rows]
    if any(not isinstance(sample_id, str) for sample_id in manifest_ids):
        raise ValueError(f"{job.manifest}: idがありません")
    if len(set(manifest_ids)) != len(manifest_ids):
        raise ValueError(f"{job.manifest}: idが重複しています")

    asr_by_id: dict[str, dict[str, Any]] = {}
    for row in asr_rows:
        sample_id = row.get("id")
        if not isinstance(sample_id, str):
            continue
        if sample_id in asr_by_id:
            raise ValueError(f"{job.asr_run}: idが重複しています: {sample_id}")
        asr_by_id[sample_id] = row

    missing_ids = [sample_id for sample_id in manifest_ids if sample_id not in asr_by_id]
    if missing_ids:
        raise ValueError(f"{job.asr_run}: manifestの入力が{len(missing_ids)}件ありません")

    excluded = read_excluded_terms(job.excluded_terms)
    candidates = [entry for entry in full_glossary if entry.surface not in excluded]
    items = []
    for index, row in enumerate(manifest_rows):
        sample_id = row["id"]
        asr_row = asr_by_id[sample_id]
        text = asr_row.get("hyp")
        if not isinstance(text, str):
            raise ValueError(f"{job.asr_run}: {sample_id} のhypがありません")
        glossary = select_glossary(text, candidates, max_glossary, min_score)
        prompt = render_prompt(tokenizer, text, glossary)
        prompt_ids = tokenizer.encode(
            prompt, add_special_tokens=needs_special_tokens(tokenizer, prompt)
        )
        input_token_count = len(tokenizer.encode(text, add_special_tokens=False))
        asr_latency = asr_row.get("latency_s", 0.0)
        if not isinstance(asr_latency, (int, float)) or isinstance(asr_latency, bool):
            asr_latency = 0.0
        items.append(
            {
                "index": index,
                "id": sample_id,
                "text": text,
                "asr_latency_s": float(asr_latency),
                "glossary": glossary,
                "prompt_ids": prompt_ids,
                "max_new_tokens": max(
                    MIN_MAX_TOKENS, int(input_token_count * MAX_TOKENS_PER_INPUT_TOKEN)
                ),
            }
        )
    return PreparedJob(job.name, items, len(candidates), len(full_glossary) - len(candidates))


def parse_args() -> argparse.Namespace:
    """一度のモデル読み込みで複数の比較条件を受け取る。"""
    parser = argparse.ArgumentParser(description="整形モデルをTransformersで一括評価します")
    parser.add_argument("--model", required=True, type=Path)
    parser.add_argument("--glossary", required=True, nargs="+", type=Path)
    parser.add_argument("--out-dir", required=True, type=Path)
    parser.add_argument(
        "--job",
        required=True,
        action="append",
        nargs=4,
        metavar=("NAME", "MANIFEST", "ASR_RUN", "EXCLUDE_TERMS"),
        help="1件の評価条件。除外語ファイルが無い場合は`-`を指定",
    )
    parser.add_argument("--batch-size", type=int, default=32)
    parser.add_argument("--max-glossary", type=int, default=DEFAULT_MAX_ENTRIES)
    parser.add_argument("--min-score", type=float, default=DEFAULT_MIN_SCORE)
    args = parser.parse_args()
    if args.batch_size < 1 or args.max_glossary < 1:
        parser.error("batch-sizeとmax-glossaryは1以上にしてください")
    if any(Path(spec[0]).name != spec[0] for spec in args.job):
        parser.error("job名にpathを指定できません")
    return args


def run_job(
    job: PreparedJob,
    model: Any,
    tokenizer: Any,
    args: argparse.Namespace,
    eos_ids: list[int],
    pad_token_id: int,
) -> dict[str, Any]:
    """長さが近いpromptをbatch化し、1条件分の結果と処理量を保存する。"""
    out_path = args.out_dir / f"{job.name}.jsonl"
    summary_path = out_path.with_suffix(".summary.json")
    if out_path.exists() or summary_path.exists():
        raise FileExistsError(f"出力先が既にあります: {out_path}")

    ordered_items = sorted(job.items, key=lambda item: len(item["prompt_ids"]))
    outputs: dict[int, dict[str, Any]] = {}
    total_generation_s = 0.0
    total_generation_tokens = 0
    batch_count = 0
    forced_lengths = 0

    for start in range(0, len(ordered_items), args.batch_size):
        batch = ordered_items[start : start + args.batch_size]
        encoded = tokenizer.pad(
            {"input_ids": [item["prompt_ids"] for item in batch]},
            padding=True,
            return_tensors="pt",
        )
        prompt_width = encoded["input_ids"].shape[1]
        limits = [item["max_new_tokens"] for item in batch]
        max_new_tokens = max(limits) + 1
        stopper = PerRowLengthCap(prompt_width, limits, eos_ids[0])

        torch.cuda.synchronize()
        started = time.perf_counter()
        with torch.inference_mode():
            sequences = model.generate(
                input_ids=encoded["input_ids"].to("cuda"),
                attention_mask=encoded["attention_mask"].to("cuda"),
                max_new_tokens=max_new_tokens,
                do_sample=False,
                temperature=1.0,
                top_k=50,
                top_p=1.0,
                num_beams=1,
                use_cache=True,
                eos_token_id=eos_ids,
                pad_token_id=pad_token_id,
                logits_processor=LogitsProcessorList([stopper]),
            )
        torch.cuda.synchronize()
        batch_seconds = time.perf_counter() - started
        total_generation_s += batch_seconds
        batch_count += 1
        generated_batch = sequences[:, prompt_width:].tolist()
        amortized_s = batch_seconds / len(batch)

        for item, token_ids in zip(batch, generated_batch, strict=True):
            eos_position = next(
                (position for position, token_id in enumerate(token_ids) if token_id in eos_ids),
                None,
            )
            visible_ids = token_ids if eos_position is None else token_ids[:eos_position]
            hypothesis = tokenizer.decode(visible_ids, skip_special_tokens=True)
            hypothesis = apply_output_style(
                THINK_PATTERN.sub("", hypothesis).strip()
            )
            hit_length_limit = eos_position is None or eos_position >= item["max_new_tokens"]
            forced_lengths += int(hit_length_limit)
            total_generation_tokens += len(visible_ids)
            row = {
                "id": item["id"],
                "system": job.name,
                "stage": "e2e",
                "hyp": hypothesis,
                "latency_s": item["asr_latency_s"] + amortized_s,
                "format_latency_s": amortized_s,
                "input_text": item["text"],
                "glossary": [entry.surface for entry in item["glossary"]],
                "generation_tokens": len(visible_ids),
                "finish_reason": "length" if hit_length_limit else "eos",
                "batch_size": len(batch),
                "batch_elapsed_s": batch_seconds,
                "latency_kind": "amortized_batch_throughput",
            }
            outputs[item["index"]] = row

        print(
            f"{job.name}: {min(start + len(batch), len(ordered_items))}/{len(ordered_items)} "
            f"items, batch={batch_seconds:.2f}s",
            flush=True,
        )

    records = [outputs[index] for index in range(len(job.items))]
    temporary_path = out_path.with_suffix(".jsonl.partial")
    with temporary_path.open("x", encoding="utf-8") as target:
        for record in records:
            target.write(json.dumps(record, ensure_ascii=False) + "\n")
    temporary_path.replace(out_path)

    summary = {
        "system": job.name,
        "model": str(args.model),
        "runtime": "Transformers",
        "runtime_dtype": "bfloat16",
        "decoding": "greedy",
        "max_new_tokens_rule": "max(64, floor(input_tokens * 1.5))",
        "repetition_stop": "not applied during batched inference",
        "n": len(records),
        "glossary_size": job.glossary_size,
        "excluded_term_count": job.excluded_count,
        "mean_glossary_entries": statistics.mean(len(row["glossary"]) for row in records),
        "batch_size": args.batch_size,
        "batches": batch_count,
        "generation_wall_s": total_generation_s,
        "generation_tokens": total_generation_tokens,
        "generation_tokens_per_second": total_generation_tokens / total_generation_s,
        "format_latency_mean_s_amortized": total_generation_s / len(records),
        "length_limited": forced_lengths,
        "max_memory_allocated_gb": torch.cuda.max_memory_allocated() / 1e9,
        "latency_note": "latency_sはbatch wall timeを件数で割ったthroughput換算値で、単発遅延ではない",
    }
    temporary_summary = summary_path.with_suffix(".json.partial")
    temporary_summary.write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temporary_summary.replace(summary_path)
    return summary


def main() -> None:
    """モデルをbf16で一度読み込み、指定した全条件を一括推論する。"""
    args = parse_args()
    if not torch.cuda.is_available():
        raise RuntimeError("CUDAが使えません。CUDA_VISIBLE_DEVICESを確認してください")
    args.out_dir.mkdir(parents=True, exist_ok=True)
    if any(args.out_dir.iterdir()):
        raise FileExistsError(f"出力dirが空ではありません: {args.out_dir}")

    started_at = datetime.now().astimezone().isoformat(timespec="seconds")
    wall_started = time.perf_counter()
    load_started = time.perf_counter()
    tokenizer = transformers.AutoTokenizer.from_pretrained(args.model, local_files_only=True)
    tokenizer.padding_side = "left"
    if tokenizer.pad_token_id is None:
        tokenizer.pad_token = tokenizer.eos_token
    model = load_formatter_model(
        args.model, dtype=torch.bfloat16, local_files_only=True
    ).to("cuda")
    model.eval()
    model.config.use_cache = True
    if hasattr(model.config, "text_config"):
        model.config.text_config.use_cache = True
    model_load_s = time.perf_counter() - load_started
    torch.cuda.reset_peak_memory_stats()

    # Qwen3.5のgeneration configとtokenizerはEOS IDが異なるため、学習時に応答へ付けるtokenizer EOSを優先する。
    eos_ids: list[int] = []
    for eos_value in (tokenizer.eos_token_id, model.generation_config.eos_token_id):
        if eos_value is None:
            continue
        values = [eos_value] if isinstance(eos_value, int) else list(eos_value)
        for token_id in values:
            if int(token_id) not in eos_ids:
                eos_ids.append(int(token_id))
    if not eos_ids:
        raise ValueError("EOS token idが設定されていません")
    pad_token_id = tokenizer.pad_token_id if tokenizer.pad_token_id is not None else eos_ids[0]
    full_glossary = load_glossary(*args.glossary)

    jobs = []
    for name, manifest, asr_run, excluded_terms in args.job:
        jobs.append(
            prepare_job(
                EvaluationJob(
                    name,
                    Path(manifest),
                    Path(asr_run),
                    None if excluded_terms == "-" else Path(excluded_terms),
                ),
                tokenizer,
                full_glossary,
                args.max_glossary,
                args.min_score,
            )
        )

    summaries = [run_job(job, model, tokenizer, args, eos_ids, pad_token_id) for job in jobs]
    finished_at = datetime.now().astimezone().isoformat(timespec="seconds")
    wall_seconds = time.perf_counter() - wall_started
    runner_summary = {
        "model": str(args.model),
        "runtime": "Transformers",
        "runtime_dtype": "bfloat16",
        "decoding": "greedy",
        "torch_version": torch.__version__,
        "transformers_version": transformers.__version__,
        "cuda_visible_devices": os.environ.get("CUDA_VISIBLE_DEVICES"),
        "gpu": torch.cuda.get_device_name(0),
        "batch_size": args.batch_size,
        "max_glossary": args.max_glossary,
        "min_score": args.min_score,
        "jobs": [summary["system"] for summary in summaries],
        "samples": sum(summary["n"] for summary in summaries),
        "model_load_s": model_load_s,
        "generation_wall_s": sum(summary["generation_wall_s"] for summary in summaries),
        "wall_seconds": wall_seconds,
        "started_at": started_at,
        "finished_at": finished_at,
        "max_memory_allocated_gb": torch.cuda.max_memory_allocated() / 1e9,
        "latency_note": "batch推論のwall timeを件数で割ったthroughput換算。単発遅延やMLX 4bitとの直接比較には使わない",
        "repetition_stop_note": "MLXの逐次生成で使う反復による途中停止は、batch推論では適用していない",
        "results": summaries,
    }
    summary_path = args.out_dir / "transformers-bf16-summary.json"
    summary_path.write_text(json.dumps(runner_summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(runner_summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()

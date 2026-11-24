"""第2回のTTS入力・評価と、学習用の2形式を第1回の実行環境で作る。"""
from __future__ import annotations

import json
import sys
import time
from collections import Counter
from dataclasses import replace
from pathlib import Path

import evaluate
import prepare
import recognize
from final_checks import sentence_key
from teacher import read, write
from teacher_round2 import ROOT, WORK
from voiceime.formatter.glossary import GlossaryIndex, load_glossary, load_term_list

# 初見語の集合は、既存評価にだけ使う。新語の評価文は表記と文の組で学習から分ける。
CUSTOM_SETS = ("val-custom", "novel-custom", "add-custom")
TRAIN_SETS = ("train-custom", "add-train")
EXTRA = WORK / "glossary-v3-additions.jsonl"
CUSTOM = WORK / "glossary-custom-readings.jsonl"
BEST = Path.home() / "voiceime-work-asrft/models/ASRFT-b/best"


def novel_terms() -> set[str]:
    """既存test-novelの表記を大小文字・全半角をそろえて返す。"""
    return {prepare.key(t) for r in read(prepare.NOVEL) for t in r["terms"]}


def val_plan() -> tuple[list[dict], dict, dict]:
    """既存のvalで評価できる行と、追加の文に使える学習済み語を得る。"""
    aliases = {r["surface"]: r["readings"] for r in read(WORK / "pronunciations.jsonl") if not r["new"]}
    protected = novel_terms() | {prepare.key(t) for t in load_term_list(prepare.HELDOUT)}
    learned = set()
    with prepare.FORMATTER_TRAIN.open() as source:
        for row in map(json.loads, source):
            learned.update(t for t in row["terms"] if t in row["target_text"])
    val_aliases = {s:r for s,r in aliases.items() if s in learned and prepare.key(s) not in protected}
    rows, notes = prepare.plan(read(prepare.VAL), val_aliases, "val-custom", 1000, 3, protected, set())
    return rows, notes, val_aliases


def plan_existing() -> None:
    """既存文のタグ位置だけを替え、評価は語あたり最大3文、学習は最大8文とする。"""
    audited = json.loads((WORK / "source-audit.json").read_text())
    if any(prepare.file_hash(WORK / name) != digest for name, digest in audited["sha256"].items()):
        raise ValueError("抜き取り確認後に辞書が変わっています")
    aliases = {r["surface"]: r["readings"] for r in read(WORK / "pronunciations.jsonl") if not r["new"]}
    val, novel = read(prepare.VAL), read(prepare.NOVEL)
    protected = novel_terms() | {prepare.key(t) for t in load_term_list(prepare.HELDOUT)}
    val_rows, val_notes, _ = val_plan()
    supplement = read(WORK / "val-supplement.jsonl")
    novel_rows, novel_notes = prepare.plan(novel, aliases, "novel-custom", len(novel), 3, set(), set())
    counts = Counter(prepare.key(r["custom"]["surface"]) for r in val_rows + supplement)
    if max(counts.values(), default=0) > 3 or len(val_rows) + len(supplement) > 1000:
        raise ValueError("valの行数か1語3件の上限を超えています")
    write(WORK / "val-custom-input.jsonl", val_rows + supplement)
    write(WORK / "novel-custom-input.jsonl", novel_rows)
    summary = {"val-custom":{**val_notes, "existing_selected":len(val_rows),
               "supplemental_selected":len(supplement),"selected":len(val_rows)+len(supplement),
               "term_types":len(counts),"max_per_term":max(counts.values(),default=0)},
               "novel-custom":novel_notes}
    eval_rows = val_rows + supplement + novel_rows
    eval_rows.extend(read(WORK / "add-custom-input.jsonl"))
    pairs = {(r["target_text"],prepare.key(r["custom"]["surface"])) for r in eval_rows}
    eval_source = {r["id"] for r in val + novel}
    tagged = [r for source in prepare.TRAIN for r in read(source) if r["id"] not in eval_source]
    pattern = prepare.heldout_pattern(novel_terms())
    remaining = [r for r in tagged if not any(pattern.search(prepare.key(r[field]))
                 for field in ("target_text","spoken_text_mixed"))]
    chosen, notes = prepare.plan(remaining, aliases, "train-custom", 40_000, 8, protected, pairs)
    write(WORK / "train-custom-input.jsonl", chosen)
    summary["train-custom"] = {**notes, "removed_unmarked_test_term":len(tagged) - len(remaining)}
    (WORK / "existing-plan.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2)+"\n")
    print(summary, flush=True)


def selection(name: str, mode: str) -> GlossaryIndex:
    """基準の辞書と、慣習読み・新規表記を補った辞書を同じ優先比で作る。"""
    excluded = set()
    if name in {"novel-custom", "test-novel"}:
        excluded = load_term_list(recognize.NOVEL / "exclude-v2-83.txt")
    if name in (*TRAIN_SETS, "add-custom"):
        excluded = load_term_list(prepare.HELDOUT)
    protected = {prepare.key(s) for s in excluded}
    base = recognize.DICT
    if mode == "base":
        entries = load_glossary(*base, exclude_terms=excluded)
    else:
        entries = load_glossary(*base, EXTRA, exclude_terms=excluded, alt_readings_path=CUSTOM)
        extra = {r["surface"] for r in read(EXTRA)}
        entries = [replace(e,priority=False) if e.surface in extra else e for e in entries]
    return GlossaryIndex([e for e in entries if prepare.key(e.surface) not in protected])


def recognize_split(name: str) -> None:
    """第1回のHaas初回・2回目と元のQwen 0.6Bをそのまま使う。"""
    recognize.WORK = WORK
    recognize.selection = selection
    metadata = WORK / "tts" / name / "tts_meta.jsonl"
    lengths = {r["id"]:r["duration_s"] for r in read(metadata)}
    original_qwen = recognize.prior_asr.qwen_firstpass

    def similar_length(shard, rows):
        """元のQwenの一括推論を同程度の長さで揃える。後段の照合はIDで行う。"""
        return original_qwen(shard, sorted(rows, key=lambda r:(lengths[r["id"]],r["id"])))

    recognize.prior_asr.qwen_firstpass = similar_length
    if name == "add-train":
        original = recognize.run_hypotheses

        def train_only(row, qwen, indexes, worker):
            """追加語の学習行では辞書を増やした条件だけ認識する。"""
            return original(row, qwen, {"custom": indexes["custom"]}, worker)

        recognize.run_hypotheses = train_only
    recognize.recognize(name)


def format_eval() -> None:
    """拡張した3集合と通常文を、同じFULL-scratchで比較する。"""
    evaluate.WORK = WORK
    evaluate.CUSTOM_SPLITS = CUSTOM_SETS
    evaluate.DICT = (*recognize.DICT, EXTRA)
    evaluate.selection = selection
    evaluate.evaluate()
    summary_path = WORK / "evaluation-summary.json"
    report = json.loads(summary_path.read_text())
    val = read(WORK / "tts/val-custom/manifest.jsonl")
    recognition = index(read(WORK / "asr/val-custom/combined.jsonl"))
    strata = {}
    for cohort in ("existing", "supplement"):
        rows = [r for r in val if r["id"].startswith("val-support-r2-") == (cohort == "supplement")]
        stats = {"rows":len(rows)}
        for mode in ("base", "custom"):
            output = index(read(WORK / "inference" / f"val-custom-{mode}.jsonl"))
            stats[mode] = {
                "selected":sum(r["custom"]["surface"] in {e["surface"] for e in recognition[r["id"]][mode]["glossary"]}
                               for r in rows),
                "correct":sum(evaluate.calculate_term_accuracy([r["custom"]["surface"]], [],
                              output[r["id"]]["hyp"])["correct"] for r in rows),
            }
        strata[cohort] = stats
    report["val-custom"]["partitions"] = strata
    summary_path.write_text(json.dumps(report,ensure_ascii=False,indent=2)+"\n")
    with (ROOT / "PROGRESS.md").open("a") as progress:
        progress.write("- 第2回 評価 " + "、".join(
            f"{name} {report[name]['base']['changed_term_correct']}→{report[name]['custom']['changed_term_correct']}/{report[name]['rows']}"
            for name in CUSTOM_SETS if report[name]["rows"]) + "。\n")


def index(rows: list[dict]) -> dict:
    """認識とmanifestの照合で重複をエラーにする。"""
    by_id = {row["id"]: row for row in rows}
    if len(by_id) != len(rows):
        raise ValueError("IDが重複")
    return by_id


def asrft() -> None:
    """同じ新しい音声をASRFT-b bestでBF16・日本語greedy認識する。"""
    from voiceime.asr.base import SAMPLE_RATE, load_audio
    pipeline = recognize.prior_asr
    records = json.loads(pipeline.QWEN_MODEL_METADATA.read_text())
    records["models"][pipeline.QWEN_SYSTEM]["path"] = str(BEST)
    metadata = WORK / "asrft-checkpoint.json"
    metadata.write_text(json.dumps(records, ensure_ascii=False, indent=2)+"\n")
    pipeline.QWEN_MODEL_METADATA = metadata
    model, torch, _ = pipeline.load_qwen_model()
    for split in TRAIN_SETS:
        folder = WORK / "tts" / split
        rows = read(folder / "manifest.jsonl")
        durations = {r["id"]: r["duration_s"] for r in read(folder / "tts_meta.jsonl")}
        rows.sort(key=lambda r: (durations[r["id"]], r["id"]))
        output = WORK / "asr" / split / "asrft"
        output.mkdir(parents=True, exist_ok=True)
        combined = []
        for offset in range(0,len(rows),1024):
            chunk = rows[offset:offset+1024]
            path = output / f"{offset:06d}.jsonl"
            if path.exists():
                decoded = read(path)
            else:
                decoded = []
                for step in range(0,len(chunk),32):
                    group = chunk[step:step+32]
                    audio = [(load_audio(folder / r["audio_path"]), SAMPLE_RATE) for r in group]
                    started = time.perf_counter()
                    with torch.inference_mode():
                        predictions = model.transcribe(audio, context="", language="Japanese")
                    latency = (time.perf_counter() - started) / len(group)
                    decoded.extend({"id":r["id"],"hyp":p.text,"latency_s":latency}
                                   for r,p in zip(group,predictions,strict=True))
                write(path, decoded)
            if [r["id"] for r in decoded] != [r["id"] for r in chunk]:
                raise ValueError(f"{split} ASRFT-bのID不一致")
            combined.extend(decoded)
            print(f"{split} ASRFT-b {len(combined)}/{len(rows)}", flush=True)
        write(output / "predictions.jsonl", combined)


def transcripts(row: dict) -> str:
    """読み上げた話し言葉を保ち、変更語と周囲の用語を英字表記にする。"""
    left, right = row["custom"]["context"]["multi"]
    return left + row["custom"]["surface"] + right


def material() -> None:
    """全音声に3種の認識結果を突合し、ASR学習と条件Dを別に保存する。"""
    outputs = WORK / "train-material"
    outputs.mkdir(exist_ok=True)
    protected = novel_terms()
    pattern = prepare.heldout_pattern(protected)
    evaluation = [r for name in CUSTOM_SETS for r in read(WORK / f"{name}-input.jsonl")]
    pairs = {(r["target_text"],prepare.key(r["custom"]["surface"])) for r in evaluation}
    reserved = {r["custom"]["source_id"] for r in evaluation}
    # 教師が評価用と学習用に句読点だけ違う同じ文を返した例がある。照合用に正規化した文でも分ける。
    eval_sentences = {sentence_key(r["target_text"]) for r in evaluation}
    result = {}
    for split in TRAIN_SETS:
        tts = WORK / "tts" / split
        rows = read(tts / "manifest.jsonl")
        source = index(read(WORK / f"{split}-input.jsonl"))
        first = index(read(WORK / "asr" / split / "combined.jsonl"))
        fine = index(read(WORK / "asr" / split / "asrft/predictions.jsonl"))
        if set(index(rows)) != set(first) or set(first) != set(fine):
            raise ValueError(f"{split}: 音声と3 ASRでIDの過不足があります")
        asr, formatted, omitted = [], [], []
        for row in rows:
            i = row["id"]
            meta = row["custom"]
            surface = prepare.key(meta["surface"])
            if (row["target_text"], surface) in pairs or meta["source_id"] in reserved:
                raise ValueError("評価側の文と語の組が混入")
            if sentence_key(row["target_text"]) in eval_sentences:
                omitted.append({"id":i,"reason":"評価セットの文と句読点などの差だけで同じ"})
                continue
            if any(row[k] != source[i][k] for k in ("target_text","speaker","source")):
                raise ValueError("正解文、話者またはTTSが変わっています")
            hypothesis = first[i]
            encoded = {"first_pass":hypothesis["first_pass"],"combined_text":hypothesis["custom"]["combined_text"],
                       "qwen_hypothesis":hypothesis["qwen_hypothesis"],"asrft_b_hypothesis":fine[i]["hyp"]}
            transcript = transcripts(row)
            if any(pattern.search(prepare.key(s)) for s in (*encoded.values(),row["target_text"],transcript)):
                omitted.append({"id":i,"reason":"test-novelの表記が本文または仮説にある"})
                continue
            glossary = hypothesis["custom"]["glossary"]
            if any(prepare.key(e["surface"]) in protected for e in glossary) or len(glossary) > 20:
                raise ValueError("学習用の候補にtest-novelの語があるか上限超過")
            audio = tts / row["audio_path"]
            if not audio.is_file() or not transcript.strip():
                raise ValueError(f"{i}: 音声か書き起こしがありません")
            asr.append({"id":i,"audio":str(audio),"text":transcript,"prompt":"",**encoded})
            formatted.append({"id":i,"source_id":meta["source_id"],"split":"train","target_text":row["target_text"],
                              "spoken_text":row["spoken_text"],"spoken_marked":row["spoken_marked"],
                              "gold_glossary":row["glossary"],
                              "terms":row["terms"],"glossary":glossary,"glossary_fixed":True,"custom":meta,**encoded})
        folder = outputs / split
        folder.mkdir(exist_ok=True)
        for filename, payload in (("asr-train",asr),("train",formatted),("excluded",omitted)):
            write(folder / f"{filename}.jsonl",payload)
        for filename, field in (("first-pass","first_pass"),("segment-merge","combined_text"),
                                ("qwen06-hypothesis","qwen_hypothesis"),("asrft-b-hypothesis","asrft_b_hypothesis")):
            write(folder / f"{filename}.jsonl",[{"id":r["id"],"hyp":r[field]} for r in formatted])
        write(folder / "formatter-glossary.jsonl",[{"id":r["id"],"glossary":r["glossary"]} for r in formatted])
        result[split] = {"input":len(source),"tts_recognized":len(rows),"kept":len(asr),"excluded":len(omitted),
                         "terms":len({r["custom"]["surface"] for r in formatted}),
                         "forms":dict(Counter(r["custom"].get("form","custom") for r in formatted)),
                         "path":str(folder)}
        if split == "train-custom" and max(Counter(prepare.key(r["custom"]["surface"]) for r in formatted).values(),default=0) > 8:
            raise ValueError("既存語1語あたりの制限を超えています")
    (WORK / "train-summary.json").write_text(json.dumps(result, ensure_ascii=False, indent=2)+"\n")
    with (ROOT / "PROGRESS.md").open("a") as progress:
        progress.write(f"- 第2回 学習材料 {result['train-custom']['kept']}＋{result['add-train']['kept']}音声。ASR用と条件Dを {outputs} に保存。\n")


if __name__ == "__main__":
    steps = {"plan":plan_existing,"eval":format_eval,"asrft":asrft,"material":material}
    if sys.argv[1] in steps:
        steps[sys.argv[1]]()
    else:
        recognize_split(sys.argv[1])

"""Gemma 4 E2B（学習前、または LoRA を足したもの）で評価集合を推論し、採点コードが読む形（id、hyp、glossary）で保存する。

一覧は今の評価と同じ保存済みのもの（上限48、F3の辞書）を data/eval/<集合>.jsonl から使う。貪欲法で生成し、
<turn|> か <eos> で止める。生成の上限に達した行は truncated として数える。GPU 1枚で実行する。
"""
from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

import torch
from transformers import AutoModelForMultimodalLM, AutoProcessor

from gemma_common import MODEL_ID, FixedDataset, make_generation_collator, read_jsonl

# 生成を止める token（<eos> と <turn|>）。公式の手引きと同じ。
STOP_IDS = [1, 106]


def parse_args() -> argparse.Namespace:
    """推論の引数。"""
    p = argparse.ArgumentParser()
    p.add_argument("--adapter", help="LoRA の重みのディレクトリ。省略すると学習前のモデル")
    p.add_argument("--eval-dir", required=True)
    p.add_argument("--splits", nargs="+", required=True)
    p.add_argument("--out-dir", required=True)
    p.add_argument("--max-rows", type=int, default=0, help="0なら全行。正なら先頭から")
    p.add_argument("--batch-size", type=int, default=16)
    p.add_argument("--max-new-tokens", type=int, default=512)
    return p.parse_args()


def main() -> None:
    """集合ごとに <out-dir>/<集合>.jsonl と <集合>.summary.json を書く。"""
    args = parse_args()
    out = Path(args.out_dir)
    out.mkdir(parents=True, exist_ok=True)
    processor = AutoProcessor.from_pretrained(MODEL_ID)
    model = AutoModelForMultimodalLM.from_pretrained(MODEL_ID, dtype=torch.bfloat16, device_map="cuda")
    if args.adapter:
        from peft import PeftModel
        model = PeftModel.from_pretrained(model, args.adapter).merge_and_unload()
    model.eval()
    collate = make_generation_collator(processor)
    for split in args.splits:
        rows = read_jsonl(Path(args.eval_dir) / f"{split}.jsonl")
        if args.max_rows:
            rows = rows[: args.max_rows]
        loader = torch.utils.data.DataLoader(FixedDataset(rows), batch_size=args.batch_size,
                                             collate_fn=collate, num_workers=4)
        results, start, truncated = [], time.time(), 0
        for batch in loader:
            inputs = {k: v.to("cuda") for k, v in batch["inputs"].items()}
            with torch.inference_mode():
                generated = model.generate(**inputs, max_new_tokens=args.max_new_tokens, do_sample=False,
                                           eos_token_id=STOP_IDS, pad_token_id=processor.tokenizer.pad_token_id)
            new = generated[:, inputs["input_ids"].shape[1]:]
            for meta, ids in zip(batch["meta"], new.tolist(), strict=True):
                stopped = any(t in STOP_IDS for t in ids)
                truncated += not stopped
                text = processor.tokenizer.decode(ids, skip_special_tokens=True).split("<turn|>")[0].strip()
                # input_text は採点コード（score_fix.score）が読む欄。認識結果の文は入力に無いので None。
                results.append({"id": meta["id"], "hyp": text, "glossary": meta["glossary"],
                                "input_text": {"combined_text": None},
                                "output_tokens": sum(t not in (0, *STOP_IDS) for t in ids), "truncated": not stopped})
        with (out / f"{split}.jsonl").open("w", encoding="utf-8") as sink:
            for r in results:
                sink.write(json.dumps(r, ensure_ascii=False) + "\n")
        summary = {"split": split, "rows": len(results), "truncated": truncated, "adapter": args.adapter,
                   "seconds": round(time.time() - start, 1), "batch_size": args.batch_size,
                   "max_new_tokens": args.max_new_tokens}
        (out / f"{split}.summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n")
        print(json.dumps(summary, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()

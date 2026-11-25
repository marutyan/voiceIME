"""学習・評価のバッチを CPU で作り、一覧の長さ・正解語の載り方・token 列の長さ・損失のかかる位置を監査する。GPUは使わない。

学習行は全行について1回ずつ一覧を作り（seed 0）、token の長さは無作為の2,000行と評価集合の全行で測る。
結果は data/loader-audit.json。損失のかかる token を文字に戻した例も載せ、応答だけに損失がかかることを目で確かめる。
"""
from __future__ import annotations

import json
import random
import statistics
import sys
from collections import Counter
from pathlib import Path

from transformers import AutoProcessor

from gemma_common import (
    IGNORE_INDEX, MODEL_ID, FixedDataset, make_train_collator, read_jsonl, training_example,
)
from voiceime.formatter.glossary import load_glossary

WORK = Path.home() / "voiceime-work-gemma"
POOL = Path.home() / "voiceime-work-f3custom/data/training-glossary-f3.jsonl"


class _Rows:
    """TrainDataset と同じ中身を seed 固定の乱数で作る（監査の再現のため）。"""

    def __init__(self, rows, pool, seed):
        self.rows, self.pool, self.rng = rows, pool, random.Random(seed)

    def __getitem__(self, i):
        from gemma_common import load_audio, prompt_text
        glossary, target = training_example(self.rows[i], self.pool, self.rng)
        return {"audio": load_audio(self.rows[i]["audio"]), "text": prompt_text(glossary), "target": target}


def lengths(collate, items) -> tuple[list[int], list[int], dict]:
    """1件ずつバッチにして、token 列の長さと損失のかかる token 数を測る。最初の1件の損失部分を文字に戻して返す。"""
    total, supervised, example = [], [], None
    for item in items:
        enc = collate([item])
        total.append(enc["input_ids"].shape[1])
        mask = enc["labels"][0] != IGNORE_INDEX
        supervised.append(int(mask.sum()))
        if example is None:
            example = {"target": item["target"], "supervised_ids": enc["input_ids"][0][mask].tolist()}
    return total, supervised, example


def main() -> None:
    """監査を data/loader-audit.json に書く。"""
    processor = AutoProcessor.from_pretrained(MODEL_ID)
    collate = make_train_collator(processor)
    pool = load_glossary(POOL)
    rows = read_jsonl(WORK / "data/train.jsonl")
    rng = random.Random(0)
    sizes, gold_listed, gold_total, rewrites, rewrite_rows = Counter(), 0, 0, 0, 0
    for row in rows:
        glossary, target = training_example(row, pool, rng)
        sizes[len(glossary)] += 1
        surfaces = {e.surface for e in glossary}
        gold_total += len(set(row.get("terms", [])))
        gold_listed += len(set(row.get("terms", [])) & surfaces)
        if row.get("cue_rewrite"):
            rewrite_rows += 1
            rewrites += target != row["target_text"]
    sample = random.Random(0).sample(range(len(rows)), 2000)
    tot, sup, example = lengths(collate, (_Rows(rows, pool, 0)[i] for i in sample))
    example["supervised_text"] = processor.tokenizer.decode(example.pop("supervised_ids"))
    audit = {
        "train_rows": len(rows),
        "glossary_size": dict(sorted(sizes.items())),
        "gold_terms_in_list": {"listed": gold_listed, "total": gold_total},
        "cue_rewrite": {"rows": rewrite_rows, "rewritten_once": rewrites},
        "train_tokens_2000": {"max": max(tot), "median": statistics.median(tot), "mean": round(statistics.mean(tot), 1)},
        "train_supervised_tokens_2000": {"max": max(sup), "median": statistics.median(sup)},
        "supervised_example": example,
        "eval_tokens": {},
    }
    for name in ("internal-val", *(f"eval/{s}" for s in ("val", "test-novel", "val-custom", "novel-custom", "add-custom"))):
        ds = FixedDataset(read_jsonl(WORK / "data" / f"{name}.jsonl"))
        t, s, _ = lengths(collate, (ds[i] for i in range(len(ds))))
        audit["eval_tokens"][name] = {"max": max(t), "median": statistics.median(t), "max_supervised": max(s)}
    (WORK / "data/loader-audit.json").write_text(json.dumps(audit, ensure_ascii=False, indent=2) + "\n")
    json.dump(audit, sys.stdout, ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()

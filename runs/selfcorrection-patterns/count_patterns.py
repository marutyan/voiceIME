"""F3b-subの学習材料と合成valの言い直しの行を、patterns.py の規則で5つの型に分けて数える（CPU）。

学習材料は `tags` に self_correction を持つ行（24,402行）を主に数え、型1と型5は言いよどみの条件の行にも
出るため、全行（111,528行）での数も併記する。合成valは言い直しの203行を同じ規則で分け、
既定の整形モデル（F3b-sub-soup01）の出力で型ごとのCERと完全一致（CERの正規化後に誤り0）の行数を出す。
各型の例は random.Random(0) で5行ずつ選ぶ。結果は faculty の ~/voiceime-work-f4sc/data/patterns.json。
"""
from __future__ import annotations

import json
import random
import sys
from collections import Counter
from pathlib import Path

from patterns import classify

HOME = Path.home()
TRAIN = HOME / "voiceime-work-f3b/data/F3b-sub/train.jsonl"
VAL = HOME / "voiceime-work-fr3/inputs/manifest-val-no-audio.jsonl"
SOUP01 = HOME / "voiceime-work-f3b/seeds/evaluation/F3b-sub-soup01/inference/val.jsonl"
OUT = HOME / "voiceime-work-f4sc/data/patterns.json"
TYPES = ("1", "1_term", "2", "2_carry", "3", "4", "4_close", "5", "repeat_both_dropped")


def read(path: Path) -> list[dict]:
    """JSONLを順序どおりに読む。"""
    with path.open(encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def summarize(rows: list[dict], results: list[dict], n_examples: int = 5) -> dict:
    """型ごとの行数と例。"""
    counts = Counter(t for r in results for t in TYPES if r[t])
    none = sum(1 for r in results if not any(r[t] for t in ("1", "2", "3", "4", "5")))
    rng = random.Random(0)
    examples = {}
    for t in TYPES:
        hit = [i for i, r in enumerate(results) if r[t]]
        examples[t] = [{"id": rows[i]["id"], "spoken_marked": rows[i]["spoken_marked"],
                        "target_text": rows[i]["target_text"], "match": results[i][t]}
                       for i in rng.sample(hit, min(n_examples, len(hit)))]
    # 型2・型3の合図の語の内訳（1行に複数あれば各1回）
    marker_words = {t: Counter(w for r in results for w in {m.rsplit("…", 1)[1] for m in r[t]}) for t in ("2", "3")}
    return {"rows": len(rows), "counts": {t: counts.get(t, 0) for t in TYPES}, "none_of_5": none,
            "marker_words": marker_words, "examples": examples}


def val_scores(rows: list[dict], results: list[dict]) -> dict:
    """既定の整形モデルの型ごとのCER（行をまとめた文字誤り率）と完全一致の数。"""
    from voiceime.eval.metrics import calculate_cer
    hyps = {r["id"]: r["hyp"] for r in read(SOUP01)}
    out = {}
    groups = {"all_self_correction": list(range(len(rows))),
              "none_of_5": [i for i, r in enumerate(results) if not any(r[t] for t in ("1", "2", "3", "4", "5"))]}
    for t in TYPES:
        groups[t] = [i for i, r in enumerate(results) if r[t]]
    for name, idx in groups.items():
        if not idx:
            out[name] = {"rows": 0}
            continue
        per = [calculate_cer([rows[i]["target_text"]], [hyps[rows[i]["id"]]]) for i in idx]
        errors = sum(c["edit_errors"] for c in per)
        chars = sum(c["reference_characters"] for c in per)
        out[name] = {"rows": len(idx), "cer": errors / chars, "exact": sum(c["edit_errors"] == 0 for c in per),
                     "ids": [rows[i]["id"] for i in idx]}
    return out


def main() -> None:
    """学習材料と合成valを分類し、集計を保存する。"""
    train = read(TRAIN)
    train_results = [classify(r["spoken_marked"], r["target_text"]) for r in train]
    sc = [i for i, r in enumerate(train) if "self_correction" in r.get("tags", [])]
    other = sorted(set(range(len(train))) - set(sc))
    val = [r for r in read(VAL) if "self_correction" in (r.get("tags") or [])]
    val_results = [classify(r["spoken_marked"], r["target_text"]) for r in val]
    payload = {
        "train_self_correction": summarize([train[i] for i in sc], [train_results[i] for i in sc]),
        "train_all_rows": summarize(train, train_results, n_examples=0),
        "train_other_rows": summarize([train[i] for i in other], [train_results[i] for i in other]),
        "val_self_correction": summarize(val, val_results),
        "val_soup01": val_scores(val, val_results),
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(payload, ensure_ascii=False, indent=1) + "\n")
    for key in ("train_self_correction", "train_all_rows", "train_other_rows", "val_self_correction"):
        print(key, payload[key]["rows"], payload[key]["counts"], "none", payload[key]["none_of_5"])
    print({k: (v["rows"], round(100 * v.get("cer", 0), 2), v.get("exact")) for k, v in payload["val_soup01"].items()})


if __name__ == "__main__":
    sys.exit(main())

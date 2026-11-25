"""seedを替えた学習と重みの平均の評価出力を、F3b-subと同じ関数（score_f3.py の regular・custom）で採点し、
条件（FULL-scratch／F3b-sub）ごとにseedの平均と範囲をまとめる。GPUは使わない。

先にFULL-scratch・F3b-sub・F3b-sub-s1を同じ関数で採点し直し、記録（evaluation/scores.json、s1/scores.json）と
全項目で一致しなければ止める。評価出力が5集合そろったモデルだけを採点する。
"""
from __future__ import annotations

import json
from collections import Counter
from pathlib import Path

from score_f3 import CUSTOM, REGULAR, custom, read, regular
from score_fix import MANIFESTS
from score_fix2 import common_seen_terms

HOME = Path.home()
F3 = HOME / "voiceime-work-f3custom"
F3B = HOME / "voiceime-work-f3b"
SEEDS = F3B / "seeds"
# 評価出力を置いた作業場。既存の3本は元の作業場、seedsで作ったものは seeds の作業場にある。
ROOTS = {"FULL-scratch": F3, "F3b-sub": F3B, "F3b-sub-s1": F3B,
         "F3b-sub-soup01": SEEDS, "F3b-sub-s10": SEEDS, "FULL-scratch-s10": SEEDS,
         "F3b-sub-soup3": SEEDS, "FULL-soup2": SEEDS}
# 条件ごとの、seedだけが違う学習（seed 0・1・10）。平均と範囲はこの単独の学習から出す。
CONDITIONS = {"FULL-scratch": ("FULL-scratch", "FULL-scratch-s10"),
              "F3b-sub": ("F3b-sub", "F3b-sub-s1", "F3b-sub-s10")}
# 記録の値を再現する既存のモデルと、その記録のファイル。
RECORDS = {"FULL-scratch": F3B / "evaluation/scores.json", "F3b-sub": F3B / "evaluation/scores.json",
           "F3b-sub-s1": F3B / "s1/scores.json"}
# 片方だけ正答の数を出す組（比較対象、平均のモデル）。
PAIRS = (("F3b-sub", "F3b-sub-soup01"), ("F3b-sub-s1", "F3b-sub-soup01"),
         ("F3b-sub", "F3b-sub-soup3"), ("F3b-sub-s1", "F3b-sub-soup3"), ("F3b-sub-s10", "F3b-sub-soup3"),
         ("FULL-scratch", "FULL-soup2"), ("FULL-scratch-s10", "FULL-soup2"), ("FULL-soup2", "F3b-sub-soup3"),
         ("F3b-sub-soup01", "F3b-sub-soup3"), ("FULL-soup2", "F3b-sub-soup01"))


def run_path(model: str, split: str) -> Path:
    """評価出力のファイル。"""
    return ROOTS[model] / "evaluation" / model / "inference" / f"{split}.jsonl"


def available(model: str) -> bool:
    """評価5集合の出力がそろっているか。"""
    return all(run_path(model, s).with_suffix(".summary.json").exists() for s in (*REGULAR, *CUSTOM))


def score_model(model: str, seen: set) -> tuple[dict, dict]:
    """1つの整形モデルの評価5集合を採点する。専用評価は行ごとの対象語の正誤も返す。"""
    result, per_row = {}, {}
    for split in (*REGULAR, *CUSTOM):
        lists = F3 / "evaluation/inputs" / split / "glossary.jsonl"
        if split in REGULAR:
            result[split] = regular(run_path(model, split), lists, split, seen)
        else:
            result[split], per_row[split] = custom(run_path(model, split), lists, split)
    return result, per_row


def term_hits(model: str, split: str) -> dict[tuple[str, str], int]:
    """通常の評価で、（行、用語の表記）ごとの厳密一致の正答数（score_f3b_s1.py と同じ数え方）。"""
    hyps = {r["id"]: r["hyp"] for r in read(run_path(model, split))}
    hits = {}
    for g in read(MANIFESTS[split]):
        for surface, expected in Counter(g["terms"]).items():
            hits[(g["id"], surface)] = min(expected, hyps[g["id"]].count(surface))
    return hits


def metrics(score: dict) -> dict[str, float]:
    """条件の集計に使う指標を1モデル分取り出す。CERは%。"""
    out = {}
    for split in REGULAR:
        s = score[split]
        out[f"{split}/terms"] = s["terms_correct"]
        out[f"{split}/cer"] = 100 * s["cer"]
        out[f"{split}/self_correction_cer"] = 100 * s["self_correction"]["cer"]
        out[f"{split}/list_cer"] = 100 * s["list"]["cer"]
        out[f"{split}/insertions"] = s["unspoken_insertions"]
    for split in CUSTOM:
        out[f"{split}/target"] = score[split]["target_correct"]
        out[f"{split}/cer"] = 100 * score[split]["cer"]
    return out


def summarize(result: dict) -> dict:
    """条件ごとのseedの平均・最小・最大と、条件の差（F3b-sub − FULL-scratch）を出す。
    差がseedの範囲を超えるとは、2条件の[最小, 最大]が重ならないこととする。"""
    per_cond = {}
    for cond, models in CONDITIONS.items():
        values = [metrics(result[m]) for m in models if m in result]
        if len(values) < 2:
            continue
        per_cond[cond] = {"models": [m for m in models if m in result], "metrics": {
            k: {"mean": sum(v[k] for v in values) / len(values), "min": min(v[k] for v in values),
                "max": max(v[k] for v in values), "values": [v[k] for v in values]} for k in values[0]}}
    if len(per_cond) == 2:
        a, b = per_cond["FULL-scratch"]["metrics"], per_cond["F3b-sub"]["metrics"]
        per_cond["F3b-sub - FULL-scratch"] = {
            k: {"mean_diff": b[k]["mean"] - a[k]["mean"], "range_full": a[k]["max"] - a[k]["min"],
                "range_f3b": b[k]["max"] - b[k]["min"],
                "ranges_overlap": not (b[k]["min"] > a[k]["max"] or a[k]["min"] > b[k]["max"])} for k in a}
    return per_cond


def main() -> None:
    """記録の再現を確かめてから、そろったモデルを採点し、seeds/scores.json に保存する。"""
    seen = common_seen_terms()
    result, per_row = {}, {}
    for model in ROOTS:
        if not available(model):
            continue
        result[model], per_row[model] = score_model(model, seen)
        if model in RECORDS:
            reported = json.loads(RECORDS[model].read_text())["scores"][model]
            if result[model] != reported:
                raise ValueError(f"記録の値を再現できない: {model}")
    swaps = {}
    for ref, new in PAIRS:
        if ref not in result or new not in result:
            continue
        for split in REGULAR:
            a, b = term_hits(ref, split), term_hits(new, split)
            if sum(a.values()) != result[ref][split]["terms_correct"] or sum(b.values()) != result[new][split]["terms_correct"]:
                raise ValueError(f"用語の正答数が採点と合わない: {ref} {new} {split}")
            swaps[f"{new} vs {ref}/{split}"] = {"new_only": sum(max(0, b[k] - a[k]) for k in a),
                                                "ref_only": sum(max(0, a[k] - b[k]) for k in a)}
        for split in CUSTOM:
            a, b = per_row[ref][split], per_row[new][split]
            swaps[f"{new} vs {ref}/{split}"] = {"new_only": sum(b[i] and not a[i] for i in a),
                                                "ref_only": sum(a[i] and not b[i] for i in a)}
    payload = {"reproduced": [m for m in RECORDS if m in result], "scores": result, "swaps": swaps,
               "conditions": summarize(result)}
    (SEEDS / "scores.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n")
    print(json.dumps({k: payload[k] for k in ("reproduced", "swaps")}, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()

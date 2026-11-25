"""F3-customとFULL-scratch（同じF3の辞書）の評価出力を採点する。GPUは使わない。

通常のvalとtest-novelはF2・F2-mixの集計（score_fix.score、score_fix2.extra_counts、言い直し・箇条書きの区分）と同じ関数、
専用評価3集合は第2回の採点（round1 evaluate.score）と同じ関数で数える。最初に第2回の保存済み出力を採点し、
既報の値（FULL-scratch＋第2回の辞書）を再現できることを確かめる。
"""
from __future__ import annotations

import json
import sys
from collections import Counter
from pathlib import Path

from score_fix import score
from score_fix2 import common_seen_terms, extra_counts
from voiceime.eval.metrics import calculate_cer, calculate_tag_metrics, calculate_term_accuracy

HOME = Path.home()
F3 = HOME / "voiceime-work-f3custom"
ROUND2 = HOME / "voiceime-work-custom/round2"
REGULAR = ("val", "test-novel")
CUSTOM = ("val-custom", "novel-custom", "add-custom")
# 第2回の記録の値（FULL-scratch＋第2回の辞書、上限48）。採点の取り違えを防ぐために再現を確かめる。
EXPECTED_R2 = {"val": (1349, 0.0268), "test-novel": (412, 0.0336),
               "val-custom": (571, 562), "novel-custom": (19, 22), "add-custom": (362, 404)}


def read(path):
    """JSONLを順序どおりに読む。"""
    with open(path, encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def paths(model: str, split: str) -> tuple[Path, Path]:
    """評価出力と、評価時の一覧。"""
    if model == "FULL-scratch-r2":
        job = f"{split}-custom"
        return ROUND2 / "inference" / f"{job}.jsonl", ROUND2 / "evaluation" / split / "custom-glossary.jsonl"
    return F3 / "evaluation" / model / "inference" / f"{split}.jsonl", F3 / "evaluation/inputs" / split / "glossary.jsonl"


def regular(run: Path, lists: Path, split: str, seen: set) -> dict:
    """用語、CER、発話にない用語の挿入、言い直し・箇条書き行のCER。"""
    m = score(run, split, lists)["raw"]
    m.update(extra_counts(run, split, lists, seen)["raw"])
    manifest = json.loads((F3 / "evaluation/inputs/jobs.json").read_text())[split]["manifest"]
    hyps = {r["id"]: r["hyp"] for r in read(run)}
    tags = calculate_tag_metrics([{**r, "hyp": hyps[r["id"]]} for r in read(manifest)])
    out = {"terms_correct": m["correct"], "terms": m["terms"], "cer": m["cer"]["rate"],
           "unspoken_insertions": m["unspoken_insertions"]}
    for tag in ("self_correction", "list"):
        out[tag] = {"rows": tags[tag]["count"], "cer": tags[tag]["cer"]["rate"], "exact": tags[tag]["exact_matches"]}
    return out


def custom(run: Path, lists: Path, split: str) -> tuple[dict, dict]:
    """全用語、対象語（読みを替えた語）、CER、一覧に入った数。行ごとの対象語の正誤も返す。"""
    gold = read(ROUND2 / "tts" / split / "manifest.jsonl")
    rows = {r["id"]: r for r in read(run)}
    listed = {r["id"]: [e["surface"] for e in r["glossary"]] for r in read(lists)}
    if set(rows) != {g["id"] for g in gold}:
        raise ValueError(f"{run}: 行の過不足")
    counts, per_row = Counter(), {}
    for g in gold:
        row = rows[g["id"]]
        if row["glossary"] != listed[g["id"]]:
            raise ValueError(f"{run} {g['id']}: 評価時の一覧が指定の一覧と違う")
        surface = g["custom"]["surface"]
        correct = calculate_term_accuracy([surface], [], row["hyp"])["correct"] == 1
        in_list = surface in listed[g["id"]]
        counts["terms"] += len(g["terms"])
        counts["terms_correct"] += calculate_term_accuracy(g["terms"], g.get("glossary", []), row["hyp"])["correct"]
        counts["target_correct"] += correct
        counts["listed"] += in_list
        counts["target_correct_listed"] += correct and in_list
        counts["target_correct_unlisted"] += correct and not in_list
        form = g["custom"].get("form")
        if form:
            counts[f"form:{form}:rows"] += 1
            counts[f"form:{form}:correct"] += correct
        per_row[g["id"]] = correct
    cer = calculate_cer([g["target_text"] for g in gold], [rows[g["id"]]["hyp"] for g in gold])
    return {"rows": len(gold), **counts, "cer": cer["rate"]}, per_row


def main() -> None:
    """存在する評価出力をすべて採点し、evaluation/scores.json に保存する。"""
    seen = common_seen_terms()
    models = sys.argv[1:] or ["FULL-scratch-r2", "FULL-scratch", "F3-custom"]
    result, per_row = {}, {}
    for model in models:
        result[model] = {}
        for split in (*REGULAR, *CUSTOM):
            run, lists = paths(model, split)
            if not run.exists():
                continue
            if split in REGULAR:
                result[model][split] = regular(run, lists, split, seen)
            else:
                result[model][split], per_row[(model, split)] = custom(run, lists, split)
    if "FULL-scratch-r2" in result:
        r2 = result["FULL-scratch-r2"]
        for split, (a, b) in EXPECTED_R2.items():
            if split in REGULAR:
                ok = r2[split]["terms_correct"] == a and round(r2[split]["cer"], 4) == b
            else:
                ok = r2[split]["target_correct"] == a and r2[split]["listed"] == b
            if not ok:
                raise ValueError(f"第2回の値を再現できない: {split} {r2[split]}")
    # 同じ入力どうしで、対象語の正誤が入れ替わった行数（F3-customだけ正答・FULL-scratchだけ正答）。
    swaps = {}
    for split in CUSTOM:
        a, b = per_row.get(("FULL-scratch", split)), per_row.get(("F3-custom", split))
        if a and b:
            swaps[split] = {"F3_only": sum(b[i] and not a[i] for i in a), "FULL_only": sum(a[i] and not b[i] for i in a)}
    payload = {"scores": result, "target_swaps": swaps}
    (F3 / "evaluation/scores.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n")
    print(json.dumps(payload, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()

"""候補を記録した正式評価（`traced_eval.py`の出力）から、語を落とした段と本人録音での回帰の内訳を出す。

frequentでは、正解の優先語の各出現を「正答」「候補落ち」「候補にあったがASRで誤り」「ASRも候補も正しいのに整形で落とした」に分ける。
本人録音では、基準の条件と比べて用語の正誤が変わった語、話していない優先語の挿入、候補から押し出された正解語を数える。
実行場所：手元のMac（リポジトリ直下）。
    PYTHONPATH=runs/personal-ai-vocabulary:src .venv/bin/python runs/personal-ai-vocabulary/breakdown.py
"""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import json
from pathlib import Path

from prepare import read_jsonl
from score import scorer
from traced_eval import MANIFESTS, OUT, WORK

# 分類名。ASRの出力（整形前）と整形に渡した候補一覧と最終出力の3点から決める。
CAUSES = ("正答", "候補落ち", "候補あり・ASR誤り", "整形で落とした")


def load(name: str, arm: str) -> tuple[dict[str, dict], dict[str, list[str]]]:
    """1条件の計測行と候補一覧を、発話IDで引ける形で読む。"""
    rows = {row["id"]: row for row in read_jsonl(OUT / f"{name}-{arm}-e2e.jsonl")}
    candidates = {row["id"]: row["candidates"] for row in read_jsonl(OUT / f"{name}-{arm}-selection.jsonl")}
    return rows, candidates


def frequent_causes(arm: str, terms: set[str]) -> dict:
    """frequentの優先語の各出現を4分類へ振り分け、群別・語別に数える。"""
    match = scorer(terms)
    rows, candidates = load("frequent", arm)
    by_group: dict[str, Counter] = defaultdict(Counter)
    by_term: dict[str, Counter] = defaultdict(Counter)
    for gold in read_jsonl(MANIFESTS["frequent"]):
        row = rows[gold["id"]]
        in_raw = Counter(word for word in match.findall(row["raw_text"]) if word in terms)
        in_hyp = Counter(word for word in match.findall(row["hyp"]) if word in terms)
        for word, count in Counter(gold.get("terms", [])).items():
            for occurrence in range(count):
                if in_hyp[word] > occurrence:
                    cause = "正答"
                elif word not in candidates[gold["id"]]:
                    cause = "候補落ち"
                elif in_raw[word] <= occurrence:
                    cause = "候補あり・ASR誤り"
                else:
                    cause = "整形で落とした"
                by_group[gold["group"]][cause] += 1
                by_term[word][cause] += 1
    return {"groups": by_group, "terms": by_term}


def term_hits(row: dict, hyp: str) -> dict[str, bool]:
    """本人録音の正解語ごとに、出力に正しい表記が必要な回数だけ現れたかを返す（既存の採点と同じ厳密一致）。"""
    expected = Counter(row.get("terms", []))
    return {word: hyp.count(word) >= count for word, count in expected.items()}


def real_regression(name: str, base: str, arm: str, terms: set[str]) -> dict:
    """本人録音で、基準の条件から用語の正誤と誤挿入と候補がどう変わったかを発話ごとに集める。"""
    match = scorer(terms)
    base_rows, base_candidates = load(name, base)
    rows, candidates = load(name, arm)
    changes = []
    for gold in read_jsonl(MANIFESTS[name]):
        before, after = base_rows[gold["id"]], rows[gold["id"]]
        hit_before, hit_after = term_hits(gold, before["hyp"]), term_hits(gold, after["hyp"])
        spoken = set(match.findall(gold["target_text"]))
        inserted = sorted({w for w in match.findall(after["hyp"]) if w in terms} - spoken)
        pushed_out = sorted(w for w in gold.get("terms", [])
                            if w in base_candidates[gold["id"]] and w not in candidates[gold["id"]])
        new_frequent = sorted(set(candidates[gold["id"]]) - set(base_candidates[gold["id"]]))
        record = {
            "id": gold["id"], "target": gold["target_text"], "base_hyp": before["hyp"], "hyp": after["hyp"],
            "lost": sorted(w for w, ok in hit_before.items() if ok and not hit_after[w]),
            "gained": sorted(w for w, ok in hit_before.items() if not ok and hit_after[w]),
            "inserted_priority": inserted, "pushed_out_terms": pushed_out,
            "new_candidates": new_frequent, "raw_changed": before["raw_text"] != after["raw_text"],
        }
        if before["hyp"] != after["hyp"] or pushed_out or inserted:
            changes.append(record)
    return {"changed_rows": changes}


def main() -> None:
    """frequentの原因別の集計と、本人録音の回帰の内訳をJSONへ保存し、要点を表示する。"""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--arms", nargs="+", default=["A", "B", "Aplus"])
    parser.add_argument("--base", default="A")
    parser.add_argument("--target", default="Aplus")
    args = parser.parse_args()
    terms = {row["surface"] for row in read_jsonl(WORK / "dataset/glossary.jsonl")}
    report = {"frequent": {arm: frequent_causes(arm, terms) for arm in args.arms}}
    for name in ("general", "real1", "real2", "real3"):
        report[name] = real_regression(name, args.base, args.target, terms)
    (OUT / "breakdown.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    for arm in args.arms:
        total = Counter()
        for counts in report["frequent"][arm]["groups"].values():
            total.update(counts)
        print(arm, {cause: total[cause] for cause in CAUSES})
    for name in ("general", "real1", "real2", "real3"):
        print(name, "変化した発話", len(report[name]["changed_rows"]))


if __name__ == "__main__":
    main()

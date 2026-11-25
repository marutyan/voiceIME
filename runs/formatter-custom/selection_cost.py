"""val-customの分析で見積もった選択規則の変更を、通常のval（1,000発話）に当てた場合の影響を数える（CPUだけ）。

一覧に入る正解用語の数と、正解でない語の数（一覧の長さ）を、現在の規則（第2回の統合辞書）と比べる。
"""
from __future__ import annotations

import json
import multiprocessing
from collections import defaultdict
from dataclasses import replace

from voiceime.formatter.glossary import GlossaryIndex

from analyze_val_custom import plain_entries
from check_selection import regular_inputs
from f3_common import CUSTOM_SOURCE, DATA, EXTRA_SOURCE, FR3, ROUND2, merged_entries, read

RULES = {}


def evaluate(task):
    """1発話について、規則ごとの一覧に入った正解用語数と一覧の長さを返す。"""
    text, terms = task
    out = {}
    for name, (index, min_score) in RULES.items():
        listed = {e.surface for e in index.select(text, max_entries=48, min_score=min_score)}
        out[name] = (sum(t in listed for t in terms), len(listed - set(terms)))
    return out


def main() -> None:
    """規則ごとの合計を data/analysis/selection-cost-val.json に保存する。"""
    entries = merged_entries(set(), CUSTOM_SOURCE, EXTRA_SOURCE)
    homophones = defaultdict(list)
    for r in read(ROUND2 / "pronunciations.jsonl"):
        homophones[r["surface"]].extend(r["readings"])
    with_homophones = [replace(e, alt_readings=tuple(dict.fromkeys(e.alt_readings + tuple(
        r for r in homophones.get(e.surface, ()) if r not in e.readings)))) for e in entries]
    RULES.update({
        "current": (GlossaryIndex(entries), 75.0),
        "min70": (GlossaryIndex(entries), 70.0),
        "alt_fuzzy": (GlossaryIndex(plain_entries(entries)), 75.0),
        "with_homophone_readings": (GlossaryIndex(with_homophones), 75.0),
        "combined": (GlossaryIndex(plain_entries(with_homophones)), 70.0),
    })
    terms = {r["id"]: r["terms"] for r in read(FR3 / "manifest-val-no-audio.jsonl")}
    tasks = [(text, terms[i]) for i, text in regular_inputs("val")]
    with multiprocessing.get_context("fork").Pool(32) as pool:
        results = pool.map(evaluate, tasks, chunksize=8)
    summary = {name: {"gold_terms_listed": sum(r[name][0] for r in results),
                      "gold_terms": sum(len(t[1]) for t in tasks),
                      "non_gold_entries_mean": round(sum(r[name][1] for r in results) / len(results), 2)}
               for name in RULES}
    (DATA / "analysis" / "selection-cost-val.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n")
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()

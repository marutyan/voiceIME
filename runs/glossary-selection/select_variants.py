"""4つの選び方で評価5集合の一覧（上限48）とHaasのヒントを作り、件数を数える（CPUだけ）。

最初に2つを確かめる。
- 現行の選び方をリポジトリのコードで選び直し、F3-customの評価で使った一覧とヒント（F3の data/selection/）と全行一致すること。
- 第2回の辞書に当てると、val-customの分析の見積もり（包含 562・708・609・577・798、通常valの正解用語と正解でない語）を再現すること。
出力は data/selection/<条件>/<集合>.jsonl と data/selection-summary.json。
"""
from __future__ import annotations

import json
import multiprocessing
import sys
from collections import Counter

from voiceime.formatter.glossary import DEFAULT_MIN_SCORE

from check_selection import hint_key, regular_inputs
from f3_common import CUSTOM_SOURCE, EXTRA_SOURCE, DATA as F3_DATA, FR3, NOVEL, ROUND2, read, records, write
from sel_common import CAP, CUSTOM_SETS, DATA, HOMOPHONE_R2, RULES, SPLITS, Rule, selection

INDEXES = {}
# 分析（runs/formatter-custom/val-custom-summary.json と selection-cost-val.json）の値。
EXPECTED_ESTIMATES = {
    "val-custom": {"current": 562, "h": 708, "f": 609, "t": 577, "hft": 798},
    "val": {"current": (1304, 35.27), "h": (1307, 35.37), "f": (1307, 35.33), "t": (1323, 38.03),
            "hft": (1327, 38.44)},
}
# 見積もりの再現に使う、単独の変更(2)・(3)の条件。
ESTIMATE_RULES = {**{k: RULES[k] for k in ("current", "h", "hf", "hft")},
                  "f": Rule(None, True, DEFAULT_MIN_SCORE), "t": Rule(None, False, 70.0)}


def inputs(split: str) -> list[tuple[str, str]]:
    """F3-customの評価と同じ選択の入力（Haas初回＋改行＋元のQwen）。"""
    if split in CUSTOM_SETS:
        return [(r["id"], r["first_pass"] + "\n" + r["qwen_hypothesis"])
                for r in read(ROUND2 / "asr" / split / "combined.jsonl")]
    return regular_inputs(split)


def gold(split: str) -> dict[str, dict]:
    """行ごとの対象語（専用評価）または正解用語（通常文）。"""
    if split in CUSTOM_SETS:
        return {r["id"]: {"target": r["custom"]["surface"], "terms": r["terms"]}
                for r in read(ROUND2 / "tts" / split / "manifest.jsonl")}
    manifest = FR3 / "manifest-val-no-audio.jsonl" if split == "val" else NOVEL / "test-novel.jsonl"
    return {r["id"]: {"target": None, "terms": r["terms"]} for r in read(manifest)}


def choose(task):
    """1行について、各条件の一覧（表記と読み）とヒントを返す。"""
    split, sample_id, text = task
    out = {}
    for name, index in INDEXES[split].items():
        entries = index.select(text, max_entries=CAP)
        out[name] = {"glossary": records(entries), "hints": hint_key(entries)}
    return sample_id, out


def count(split: str, results: list, names) -> dict:
    """条件ごとの一覧の長さ、対象語・正解用語の包含、現行からのヒントと一覧の変化を数える。"""
    answers = gold(split)
    summary = {}
    for name in names:
        c = Counter()
        for sample_id, out in results:
            listed = [e["surface"] for e in out[name]["glossary"]]
            terms = answers[sample_id]["terms"]
            c["rows"] += 1
            c["list_entries"] += len(listed)
            c["gold_terms"] += len(terms)
            c["gold_terms_listed"] += sum(t in listed for t in terms)
            c["non_gold_entries"] += len(set(listed) - set(terms))
            c["target_listed"] += answers[sample_id]["target"] in listed
            if "current" in out:
                c["list_changed"] += out[name]["glossary"] != out["current"]["glossary"]
                c["hints_changed"] += out[name]["hints"] != out["current"]["hints"]
        summary[name] = {**c, "list_entries_mean": round(c["list_entries"] / c["rows"], 2),
                         "non_gold_entries_mean": round(c["non_gold_entries"] / c["rows"], 2)}
    return summary


def run(splits, rules, **dictionary) -> dict[str, list]:
    """集合ごとに全条件で選ぶ。"""
    results = {}
    for split in splits:
        INDEXES[split] = {name: selection(split, rule, **dictionary) for name, rule in rules.items()}
    with multiprocessing.get_context("fork").Pool(16) as pool:
        for split in splits:
            tasks = [(split, i, text) for i, text in inputs(split)]
            results[split] = pool.map(choose, tasks, chunksize=16)
    INDEXES.clear()
    return results


def check_estimates() -> dict:
    """第2回の辞書で、分析の見積もりを同じ数で再現できるかを確かめる。"""
    results = run(("val-custom", "val"), ESTIMATE_RULES, custom=CUSTOM_SOURCE, extra=EXTRA_SOURCE,
                  homophone=HOMOPHONE_R2)
    counts = {split: count(split, results[split], ESTIMATE_RULES) for split in results}
    report = {}
    for name, expected in EXPECTED_ESTIMATES["val-custom"].items():
        got = counts["val-custom"][name]["target_listed"]
        report[f"val-custom/{name}"] = {"expected": expected, "got": got}
    for name, (terms, non_gold) in EXPECTED_ESTIMATES["val"].items():
        c = counts["val"][name]
        report[f"val/{name}"] = {"expected": [terms, non_gold],
                                 "got": [c["gold_terms_listed"], c["non_gold_entries_mean"]]}
    return report


def main() -> None:
    """再現を確かめてから、F3の辞書で4条件の一覧を保存する。"""
    estimates = check_estimates()
    print(json.dumps(estimates, ensure_ascii=False, indent=1), flush=True)
    results = run(SPLITS, RULES)
    summary = {"estimate_reproduction": estimates, "reproduction": {}, "counts": {}}
    for split in SPLITS:
        saved = {r["id"]: r for r in read(F3_DATA / "selection" / f"{split}.jsonl")}
        mismatched = [i for i, out in results[split]
                      if out["current"]["glossary"] != saved[i]["glossary"] or out["current"]["hints"] != saved[i]["hints"]]
        summary["reproduction"][split] = {"rows": len(results[split]), "mismatched": len(mismatched),
                                          "examples": mismatched[:5]}
        summary["counts"][split] = count(split, results[split], RULES)
        for name in RULES:
            folder = DATA / "selection" / name
            folder.mkdir(parents=True, exist_ok=True)
            write(folder / f"{split}.jsonl", [{"id": i, **out[name]} for i, out in results[split]])
        print(split, summary["reproduction"][split], flush=True)
    (DATA / "selection-summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n")
    print(json.dumps(summary["counts"], ensure_ascii=False, indent=1))
    if any(v["mismatched"] for v in summary["reproduction"].values()):
        sys.exit("現行の選び方でF3-customの一覧を再現できない")


if __name__ == "__main__":
    main()

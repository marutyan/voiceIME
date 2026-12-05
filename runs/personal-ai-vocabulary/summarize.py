"""事前に固定した用語評価と、一般会話・本人録音の回帰指標を集計する。"""

import argparse
import json
from pathlib import Path
import re
from statistics import median
import unicodedata

from prepare import read_jsonl
from score import evaluate, scorer
from traced_eval import MANIFESTS, WORK
from voiceime.eval.metrics import calculate_cer, calculate_term_accuracy, count_residual_fillers

ASCII = re.compile(r"[A-Za-z][A-Za-z0-9]*")


def ascii_words(text: str) -> set[str]:
    """英字の語を抽出して全角と大文字・小文字を揃える。"""
    return {word.casefold() for word in ASCII.findall(unicodedata.normalize("NFKC", text))}


def case_summary(reference: list[dict], output: dict[str, dict], match: re.Pattern, terms: set[str]) -> dict:
    """一般文の誤挿入、本人録音の誤り、処理時間を同じ計算方法で比較する。"""
    if {row["id"] for row in reference} != output.keys():
        raise ValueError("比較用の発話IDが一致しません")
    refs = [row["target_text"] for row in reference]
    hyps = [output[row["id"]]["hyp"] for row in reference]
    self_correction = [
        (ref, hyp) for row, ref, hyp in zip(reference, refs, hyps, strict=True)
        if "self_correction" in row.get("tags", [])
    ]
    term_counts = [
        calculate_term_accuracy(row["terms"], row["glossary"], hyp)
        for row, hyp in zip(reference, hyps, strict=True) if row.get("terms")
    ]
    return {
        "rows": len(reference),
        "cer": calculate_cer(refs, hyps),
        "unspoken_english": sum(bool(ascii_words(hyp) - ascii_words(ref))
                                for ref, hyp in zip(refs, hyps, strict=True)),
        "unspoken_priority": sum(bool((set(match.findall(hyp)) - set(match.findall(ref))) & terms)
                                 for ref, hyp in zip(refs, hyps, strict=True)),
        "self_correction_rows": len(self_correction),
        "self_correction_cer": calculate_cer([r for r, _ in self_correction], [h for _, h in self_correction]),
        "term_correct": sum(row["correct"] for row in term_counts),
        "term_total": sum(row["total"] for row in term_counts),
        "residual_fillers": sum(count_residual_fillers(ref, hyp) for ref, hyp in zip(refs, hyps, strict=True)),
        "format_fallbacks": sum(not row["format_ok"] for row in output.values()),
        "median_s": median(row["latency_s"] for row in output.values()),
    }


def main() -> None:
    """完了した条件の集計と、条件間で認識結果が変わった件数を保存する。"""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dir", type=Path, default=WORK / "formal-eval", help="`<集合>-<条件>-e2e.jsonl`の置き場所")
    parser.add_argument("--arms", nargs="+", default=["A", "B", "C"])
    args = parser.parse_args()
    out, arms = args.dir, args.arms
    terms = {row["surface"] for row in read_jsonl(WORK / "dataset/glossary.jsonl")}
    match = scorer(terms)
    report = {}
    for name, manifest in MANIFESTS.items():
        gold = read_jsonl(manifest)
        conditions = {}
        for arm in arms:
            output_file = out / f"{name}-{arm}-e2e.jsonl"
            if not output_file.is_file():
                continue
            rows = read_jsonl(output_file)
            outputs = {row["id"]: row for row in rows}
            if len(rows) != len(outputs):
                raise ValueError(f"重複行: {output_file}")
            conditions[arm] = outputs
            entry = report.setdefault(name, {})
            entry[arm] = case_summary(gold, outputs, match, terms)
            if name == "frequent":
                entry[arm]["term_score"] = evaluate(gold, output_file, terms)
        if "B" in conditions and "C" in conditions:
            report[name]["raw_asr_changes_B_to_C"] = sum(
                row["raw_text"] != conditions["C"][identifier]["raw_text"]
                for identifier, row in conditions["B"].items()
            )
    (out / "summary.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    for name, entry in report.items():
        for arm in arms:
            if arm in entry:
                s = entry[arm]
                frequent = s.get("term_score", {})
                print(name, arm, s["rows"], frequent.get("groups", {}), s["cer"]["rate"],
                      s["unspoken_english"], s["unspoken_priority"], s["term_correct"], s["term_total"],
                      s["self_correction_cer"]["rate"], s["format_fallbacks"], round(s["median_s"], 3))
        if "raw_asr_changes_B_to_C" in entry:
            print(name, "B/C_ASR差", entry["raw_asr_changes_B_to_C"])


if __name__ == "__main__":
    main()

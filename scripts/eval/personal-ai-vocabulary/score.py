"""同じ音声で処理した評価結果の、優先語の正答と誤挿入を数える。

入力は、`prepare.py`で作った`test-scripted.jsonl`と、それを`scripts/eval/bench_engine.py --manifest`で測った結果。
実行例（手元のMac、リポジトリの直下で）：
    PYTHONPATH=src .venv/bin/python scripts/eval/personal-ai-vocabulary/score.py \
        --manifest data/personal-ai-vocabulary/<名前>/test-scripted.jsonl --outputs runs/engine-multiasr/<ラベル>-e2e.jsonl
"""

from collections import Counter, defaultdict
import argparse
import json
from pathlib import Path
import re

from prepare import read_jsonl
from voiceime.eval.metrics import calculate_cer


def scorer(terms: set[str]) -> re.Pattern:
    """長い名前を優先し、表記の一部を短い名前の正答に数えない。"""
    variants = {"Claude Code": r"Claude[ -]*Code", "Qwen3": r"Qwen[ -]*3"}
    patterns = []
    for term in sorted(terms, key=lambda term: (-len(term), term)):
        pattern = variants.get(term, re.escape(term))
        if term.isascii():
            pattern = rf"(?<![A-Za-z0-9_]){pattern}(?![A-Za-z0-9_])"
        patterns.append(pattern)
    return re.compile("|".join(patterns), re.IGNORECASE)


def evaluate(manifest: list[dict], output: Path, terms: set[str]) -> dict:
    """既存のエンジン計測JSONLを採点し、語別の分母と誤挿入を残す。"""
    results = read_jsonl(output)
    by_id = {row["id"]: row["hyp"] for row in results}
    if len(by_id) != len(results) or by_id.keys() != {row["id"] for row in manifest}:
        raise ValueError(f"評価行のIDが一致しません: {output}")
    match = scorer(terms)
    groups = defaultdict(Counter)
    words = defaultdict(Counter)
    controls = []
    for row in manifest:
        text = by_id[row["id"]]
        expected = Counter(row.get("terms", []))
        found = Counter(word for word in match.findall(text) if word in terms)
        if not expected:
            controls.append((row["target_text"], text, sum(found.values())))
        for word, count in expected.items():
            correct = min(count, found[word])
            groups[row["group"]].update(correct=correct, total=count)
            words[word].update(correct=correct, total=count)
    return {
        "groups": groups, "terms": words,
        "word_accuracy": sum(v["correct"] / v["total"] for v in groups.values()) / len(groups),
        "controls": len(controls),
        "control_insertions": sum(number > 0 for _, _, number in controls),
        "control_cer": calculate_cer([ref for ref, _, _ in controls], [hyp for _, hyp, _ in controls]),
    }


def main() -> None:
    """指定された条件を同一のルールで評価する。"""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", required=True, type=Path)
    parser.add_argument("--outputs", required=True, nargs="+", type=Path)
    args = parser.parse_args()
    manifest = read_jsonl(args.manifest)
    terms = {term for row in manifest for term in row.get("terms", [])}
    print(json.dumps({str(path): evaluate(manifest, path, terms) for path in args.outputs}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()

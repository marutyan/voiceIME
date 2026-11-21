#!/usr/bin/env python3
"""YODAS候補manifestに対するASRの用語正答率を集計する。"""

from __future__ import annotations

import argparse
import json
import unicodedata
from collections import Counter
from pathlib import Path
from typing import Any

from voiceime.eval.metrics import calculate_term_accuracy


# projectの評価指標を再利用し、ASR出力と字幕上の表記別に集計する。
def read_jsonl(path: Path) -> list[dict[str, Any]]:
    """JSONLを辞書の配列として読み、行番号付きで不正データを示す。"""
    rows: list[dict[str, Any]] = []
    with path.open(encoding="utf-8") as file:
        for line_number, line in enumerate(file, start=1):
            if not line.strip():
                continue
            value = json.loads(line)
            if not isinstance(value, dict):
                raise ValueError(f"{path}:{line_number}: JSON objectが必要です")
            rows.append(value)
    return rows


# 用語出現数を分母にして、厳密表記と読み許容の正答数を合算する。
def score_rows(
    manifest: list[dict[str, Any]],
    results_by_id: dict[str, dict[str, Any]],
    term_field: str,
) -> dict[str, Any]:
    """字幕の表記種別を指定し、既存のterm accuracy実装で評価する。"""
    exact_correct = 0
    loose_correct = 0
    total = 0
    for row in manifest:
        terms = row[term_field]
        if not terms:
            continue
        metrics = calculate_term_accuracy(
            terms, row["glossary"], results_by_id[row["id"]]["hyp"]
        )
        exact_correct += int(metrics["correct"])
        loose_correct += int(metrics["loose_correct"])
        total += int(metrics["total"])
    return {
        "correct": exact_correct,
        "total": total,
        "accuracy": exact_correct / total if total else None,
        "loose_correct": loose_correct,
        "loose_accuracy": loose_correct / total if total else None,
    }


# 認識時に渡した用語集に、正解用語が含まれていた割合を集計する。
def glossary_coverage(
    manifest: list[dict[str, Any]], glossary_path: Path
) -> dict[str, Any]:
    """NFKC・casefold後のsurfaceで、期待用語の用語集収録率を返す。"""
    glossary = read_jsonl(glossary_path)
    normalized_surfaces = {
        unicodedata.normalize("NFKC", row["surface"]).casefold()
        for row in glossary
        if isinstance(row.get("surface"), str)
    }
    counts = Counter(
        unicodedata.normalize("NFKC", term).casefold()
        for row in manifest
        for term in row["terms"] + row["terms_katakana_in_caption"]
    )
    total = sum(counts.values())
    covered = sum(count for surface, count in counts.items() if surface in normalized_surfaces)
    covered_unique = sum(surface in normalized_surfaces for surface in counts)
    return {
        "glossary_entries": len(glossary),
        "expected_occurrences": total,
        "covered_occurrences": covered,
        "occurrence_coverage": covered / total if total else None,
        "unique_expected_surfaces": len(counts),
        "unique_covered_surfaces": covered_unique,
    }


# 出力とmanifestのID対応を検証してから、二つのASR結果を同じ条件で測る。
def evaluate(
    manifest_path: Path,
    plain_path: Path,
    two_pass_path: Path,
    glossary_path: Path,
    output_path: Path,
) -> dict[str, Any]:
    """ヒントなしとtwo-passの結果を全体・字幕表記別に集計する。"""
    manifest = read_jsonl(manifest_path)
    expected_ids = [row["id"] for row in manifest]
    if len(expected_ids) != len(set(expected_ids)):
        raise ValueError("manifestに重複したidがあります")
    combined_manifest = [
        {
            **row,
            "terms": row["terms"] + row["terms_katakana_in_caption"],
        }
        for row in manifest
    ]

    outputs: dict[str, dict[str, Any]] = {}
    for name, path in (("plain", plain_path), ("two-pass", two_pass_path)):
        rows = read_jsonl(path)
        by_id = {row["id"]: row for row in rows}
        if len(by_id) != len(rows) or set(by_id) != set(expected_ids):
            raise ValueError(f"{name}結果のidがmanifestと一致しません")
        if any(not isinstance(row.get("hyp"), str) for row in rows):
            raise ValueError(f"{name}結果のhypは文字列が必要です")
        outputs[name] = {
            "all_terms": score_rows(combined_manifest, by_id, "terms"),
            "english_surface_in_caption": score_rows(manifest, by_id, "terms"),
            "katakana_in_caption": score_rows(
                manifest, by_id, "terms_katakana_in_caption"
            ),
        }

    report = {
        "split": manifest[0].get("split") if manifest else None,
        "segments": len(manifest),
        "expected_term_occurrences": sum(
            len(row["terms"]) + len(row["terms_katakana_in_caption"])
            for row in manifest
        ),
        "hint_glossary_coverage": glossary_coverage(manifest, glossary_path),
        "results": outputs,
    }
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return report


# CLIでmanifestと二つのASR結果を指定して集計JSONを保存する。
def main() -> None:
    """引数を読み、ASRの用語正答率を計算する。"""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--plain", type=Path, required=True)
    parser.add_argument("--two-pass", type=Path, required=True)
    parser.add_argument("--asr-glossary", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    print(
        json.dumps(
            evaluate(
                args.manifest,
                args.plain,
                args.two_pass,
                args.asr_glossary,
                args.output,
            ),
            ensure_ascii=False,
            separators=(",", ":"),
        )
    )


if __name__ == "__main__":
    main()

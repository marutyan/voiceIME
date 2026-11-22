"""保存済みの1回目のASR結果で用語選択を比較し、集計値だけをJSONへ保存する。"""

from __future__ import annotations

import argparse
import hashlib
import json
import statistics
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Sequence

from voiceime.formatter.glossary import (
    DEFAULT_MIN_SCORE,
    GlossaryEntry,
    GlossaryIndex,
    SELECTION_MAX_BIGRAM_POSTINGS,
    SELECTION_MAX_TRIGRAM_POSTINGS,
    _find_matches_in_runs,
    _text_runs,
    load_glossary,
    load_term_list,
    normalize_kana,
    normalize_latin,
)

# 評価スクリプトと辞書・実験出力の既定位置。
ROOT = Path(__file__).resolve().parents[1]
RUNS_ROOT = ROOT / "runs"
DATA_ROOT = ROOT / "data"
# ASRへ渡す既定の候補数と、上位率を集計する件数。
MAX_ENTRIES = 16
HIT_CUTOFFS = (4, 8, 16)


@dataclass(frozen=True)
class SelectionItem:
    """選択結果と正解語を結び付ける評価用の1発話。"""

    item_id: str
    text: str
    gold_terms: tuple[str, ...]


def read_jsonl(path: Path) -> list[dict]:
    """JSON Linesを読み込み、空行を除いたレコードを返す。"""
    with path.open(encoding="utf-8") as file:
        return [json.loads(line) for line in file if line.strip()]


def sha256(path: Path) -> str:
    """評価に使った入力ファイルを識別するSHA-256を返す。"""
    return hashlib.sha256(path.read_bytes()).hexdigest()


def load_items(source_path: Path, asr_path: Path, asr_field: str) -> list[SelectionItem]:
    """sourceとASR出力をIDで結び、発話文と用語正解をまとめる。"""
    source_rows = {row["id"]: row for row in read_jsonl(source_path)}
    asr_rows = {row["id"]: row for row in read_jsonl(asr_path)}
    if source_rows.keys() != asr_rows.keys():
        raise ValueError(
            f"sourceとASRのIDが一致しない: source={len(source_rows)}, asr={len(asr_rows)}"
        )
    items = []
    for item_id, row in source_rows.items():
        text = asr_rows[item_id][asr_field]
        if not isinstance(text, str):
            raise TypeError(f"{item_id}の{asr_field}が文字列ではない")
        terms = row.get("terms")
        if terms is None:
            terms = [term["surface"] for term in row.get("glossary", [])]
        items.append(SelectionItem(item_id, text, tuple(terms)))
    return items


def legacy_score_entry(
    entry: GlossaryEntry,
    text: str,
    kana_runs,
    latin_runs,
) -> float:
    """変更前のselect_glossaryと同じ部分一致スコアを1語について計算する。"""
    scores = [
        match.score
        for reading in entry.readings
        for match in _find_matches_in_runs(reading, kana_runs, "kana", 0.0, True, True, True)
    ]
    if entry.surface in text:
        scores.append(100.0)
    else:
        scores.extend(
            match.score
            for match in _find_matches_in_runs(entry.surface, latin_runs, "latin", 0.0, False)
        )
    return max(scores, default=0.0)


def legacy_select_glossary(
    text: str,
    entries: Sequence[GlossaryEntry],
    max_entries: int = MAX_ENTRIES,
    min_score: float = DEFAULT_MIN_SCORE,
) -> list[GlossaryEntry]:
    """保存済み結果を比較するため、変更前の全件採点と順位付けを再現する。"""
    kana_runs = _text_runs(text, "kana", ignore_long_vowel=True)
    latin_runs = _text_runs(text, "latin")
    scored = [
        (legacy_score_entry(entry, text, kana_runs, latin_runs), index, entry)
        for index, entry in enumerate(entries)
    ]
    ranked = sorted(
        (item for item in scored if item[0] >= min_score),
        key=lambda item: (-item[0], item[1]),
    )
    return [entry for _, _, entry in ranked[:max_entries]]


def percentile(values: list[float], fraction: float) -> float:
    """線形補間で分位点を計算する。"""
    ordered = sorted(values)
    position = (len(ordered) - 1) * fraction
    lower = int(position)
    upper = min(lower + 1, len(ordered) - 1)
    return ordered[lower] + (ordered[upper] - ordered[lower]) * (position - lower)


def compare_selector(
    items: Sequence[SelectionItem],
    entries: Sequence[GlossaryEntry],
    selector_name: str,
    selector: Callable[[str], list[GlossaryEntry]],
    index_build_ms: float | None,
) -> dict:
    """上位K語の正解含有率と、16語中の正解外候補数・選択時間を集計する。"""
    vocabulary = {entry.surface for entry in entries}
    hit_counts = dict.fromkeys(HIT_CUTOFFS, 0)
    total_gold = 0
    missing_gold = 0
    unrelated = 0
    selected_counts = []
    selection_ms = []

    for item in items:
        eligible_gold = [term for term in item.gold_terms if term in vocabulary]
        total_gold += len(eligible_gold)
        missing_gold += len(item.gold_terms) - len(eligible_gold)
        started = time.perf_counter()
        selected = selector(item.text)
        selection_ms.append((time.perf_counter() - started) * 1000)
        selected_counts.append(len(selected))
        gold_set = set(item.gold_terms)
        unrelated += sum(entry.surface not in gold_set for entry in selected)
        for cutoff in HIT_CUTOFFS:
            selected_surfaces = {entry.surface for entry in selected[:cutoff]}
            hit_counts[cutoff] += sum(term in selected_surfaces for term in eligible_gold)

    return {
        "selector": selector_name,
        "glossary_size": len(entries),
        "utterances": len(items),
        "gold_terms_available": total_gold,
        "gold_terms_not_in_glossary": missing_gold,
        "hit_counts": {str(k): hit_counts[k] for k in HIT_CUTOFFS},
        "hit_rates": {
            str(k): hit_counts[k] / total_gold if total_gold else None for k in HIT_CUTOFFS
        },
        "unrelated_candidates_at_16": unrelated,
        "unrelated_per_utterance_at_16": unrelated / len(items) if items else 0,
        "mean_selected_at_16": statistics.mean(selected_counts) if selected_counts else 0,
        "selection_ms_median": statistics.median(selection_ms) if selection_ms else 0,
        "selection_ms_p90": percentile(selection_ms, 0.9) if selection_ms else 0,
        "index_build_ms": index_build_ms,
    }


def timed_index(entries: Sequence[GlossaryEntry]) -> tuple[GlossaryIndex, float]:
    """索引構築を選択時間と分けて測る。"""
    started = time.perf_counter()
    index = GlossaryIndex(entries)
    return index, (time.perf_counter() - started) * 1000


def evaluate_dataset(
    items: list[SelectionItem],
    v1: list[GlossaryEntry],
    v2_old: list[GlossaryEntry],
    v2_new: list[GlossaryEntry],
) -> dict:
    """同じ1回目のASR文でv1、旧v2、新v2を全て比較する。"""
    v1_index, v1_build_ms = timed_index(v1)
    v2_new_index, v2_new_build_ms = timed_index(v2_new)
    selectors = [
        ("v1_old", v1, lambda text: legacy_select_glossary(text, v1), None),
        (
            "v1_new",
            v1,
            lambda text: v1_index.select(text, MAX_ENTRIES, DEFAULT_MIN_SCORE),
            v1_build_ms,
        ),
        ("v2_old", v2_old, lambda text: legacy_select_glossary(text, v2_old), None),
        (
            "v2_new_priority_v1_plus_v2",
            v2_new,
            lambda text: v2_new_index.select(text, MAX_ENTRIES, DEFAULT_MIN_SCORE),
            v2_new_build_ms,
        ),
    ]
    return {
        "utterances": len(items),
        "results": [
            compare_selector(items, entries, name, selector, build_ms)
            for name, entries, selector, build_ms in selectors
        ],
    }


def parse_args() -> argparse.Namespace:
    """評価に使う辞書、保存済み結果、出力先を受け取る。"""
    parser = argparse.ArgumentParser(description="用語選択を保存済みASR結果で比較する")
    parser.add_argument("--data-root", type=Path, default=DATA_ROOT)
    parser.add_argument("--runs-root", type=Path, default=RUNS_ROOT)
    parser.add_argument("--user-glossary", type=Path, action="append", default=[])
    parser.add_argument(
        "--output", type=Path, default=RUNS_ROOT / "term-select" / "selection-comparison.json"
    )
    return parser.parse_args()


def main() -> None:
    """保存済みASR出力を再利用して比較し、個別の発話内容を出さずに集計を保存する。"""
    args = parse_args()
    v1_path = args.data_root / "text" / "glossary.jsonl"
    v2_path = args.data_root / "text" / "glossary-v2.jsonl"
    excluded_path = args.data_root / "text" / "glossary-v2-excluded.txt"
    v1 = load_glossary(v1_path)
    excluded = load_term_list(excluded_path)
    v2_raw = load_glossary(v2_path)
    v2_old = load_glossary(v2_path, exclude_terms=excluded)
    v2_new = load_glossary(v1_path, *args.user_glossary, v2_path, exclude_terms=excluded)

    datasets = {
        "dev-user": load_items(
            args.data_root / "dev-user" / "manifest.jsonl",
            args.runs_root / "v2gloss" / "asr-v2-t16-s75.hints.jsonl",
            "first_pass",
        ),
        "test-novel": load_items(
            args.runs_root / "asr-tts" / "r3-audio-20261122" / "test-novel-source.jsonl",
            args.runs_root
            / "asr-tts"
            / "r3-audio-20261122"
            / "test-novel-include-novel-plain.jsonl",
            "hyp",
        ),
        "val": load_items(
            args.data_root / "tts" / "val" / "manifest.jsonl",
            args.runs_root / "asr-tts" / "haas-val.jsonl",
            "hyp",
        ),
    }

    result = {
        "conditions": {
            "min_score": DEFAULT_MIN_SCORE,
            "max_entries": MAX_ENTRIES,
            "v1": {"path": "data/text/glossary.jsonl", "entries": len(v1), "sha256": sha256(v1_path)},
            "v2_old": {
                "path": "data/text/glossary-v2.jsonl",
                "raw_entries": len(v2_raw),
                "entries": len(v2_old),
                "excluded_terms_listed": len(excluded),
                "excluded_entries_removed": len(v2_raw) - len(v2_old),
                "sha256": sha256(v2_path),
                "exclude_sha256": sha256(excluded_path),
            },
            "v2_new": {
                "priority_order": ["v1", "user glossary", "v2"],
                "entries": len(v2_new),
                "user_glossary_files": len(args.user_glossary),
            },
            "k_values": list(HIT_CUTOFFS),
            "selection_max_bigram_postings": SELECTION_MAX_BIGRAM_POSTINGS,
            "selection_max_trigram_postings": SELECTION_MAX_TRIGRAM_POSTINGS,
            "unit": "gold-term occurrence; unrelated means not listed in that utterance's terms",
            "index_build_time_excluded_from_selection_ms": True,
        },
        "datasets": {
            name: evaluate_dataset(items, v1, v2_old, v2_new)
            for name, items in datasets.items()
        },
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"output": str(args.output), "datasets": {
        name: {
            row["selector"]: {
                "rates": row["hit_rates"],
                "unrelated_at_16": row["unrelated_candidates_at_16"],
                "median_ms": row["selection_ms_median"],
                "p90_ms": row["selection_ms_p90"],
            }
            for row in dataset["results"]
        }
        for name, dataset in result["datasets"].items()
    }}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()

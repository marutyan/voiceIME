"""CER、用語、フィラー、遅延の共通計算をまとめる。"""

from __future__ import annotations

import math
import re
import unicodedata
from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping, Sequence
from statistics import median
from typing import Any

import numpy as np
from rapidfuzz.distance import Levenshtein

# 評価でフィラーとして数える語形をここに集約する。`like` は指示どおり除外する。
FILLER_FORMS = (
    "えーと",
    "えっと",
    "えー",
    "あのー",
    "あの",
    "その",
    "まあ",
    "なんか",
    "うーん",
    "ええ",
    "um",
    "uh",
    "er",
    "ah",
)

# 長い語形を先に照合し、`えーと` を `えー` と二重に数えない。
_FILLER_PATTERN = re.compile(
    "|".join(
        (
            rf"(?<![A-Za-z0-9_]){re.escape(form)}(?![A-Za-z0-9_])"
            if form.isascii() and form.isalpha()
            else re.escape(form)
        )
        for form in sorted(FILLER_FORMS, key=len, reverse=True)
    ),
    re.IGNORECASE,
)


def normalize_for_cer(text: str) -> str:
    """NFKC、小文字化の後、句読点・記号・空白を除く。"""
    normalized = unicodedata.normalize("NFKC", text).lower()
    return "".join(
        character
        for character in normalized
        if not character.isspace()
        and unicodedata.category(character)[0] not in {"P", "S"}
    )


def calculate_cer(
    references: Sequence[str], hypotheses: Sequence[str]
) -> dict[str, int | float | None]:
    """文字誤り数と正解文字数を合算し、コーパスCERを返す。"""
    if len(references) != len(hypotheses):
        raise ValueError("references と hypotheses の件数が一致しません")

    edit_errors = 0
    reference_characters = 0
    for reference, hypothesis in zip(references, hypotheses, strict=True):
        normalized_reference = normalize_for_cer(reference)
        normalized_hypothesis = normalize_for_cer(hypothesis)
        edit_errors += Levenshtein.distance(
            normalized_reference, normalized_hypothesis
        )
        reference_characters += len(normalized_reference)

    rate = (
        edit_errors / reference_characters if reference_characters else None
    )
    return {
        "edit_errors": edit_errors,
        "reference_characters": reference_characters,
        "rate": rate,
    }


def calculate_term_accuracy(
    terms: Sequence[str], glossary: Sequence[Mapping[str, Any]], hypothesis: str
) -> dict[str, int | float | None]:
    """正解termsを出現回数で数え、厳密表記と読みを許す正答率を返す。"""
    readings_by_surface: dict[str, set[str]] = defaultdict(set)
    for entry in glossary:
        surface = entry.get("surface")
        reading = entry.get("reading")
        if isinstance(surface, str) and isinstance(reading, str):
            readings_by_surface[surface].add(reading)

    exact_correct = 0
    loose_correct = 0
    for surface, expected_count in Counter(terms).items():
        exact_correct += min(expected_count, hypothesis.count(surface))
        matching_forms = {surface, *readings_by_surface.get(surface, ())}
        loose_matches = sum(hypothesis.count(form) for form in matching_forms)
        loose_correct += min(expected_count, loose_matches)

    total = len(terms)
    return {
        "correct": exact_correct,
        "total": total,
        "accuracy": exact_correct / total if total else None,
        "loose_correct": loose_correct,
        "loose_accuracy": loose_correct / total if total else None,
    }


def count_fillers(text: str) -> dict[str, int]:
    """定義済み語形の出現数を数え、英語語形は大小文字をまとめる。"""
    counts = {form: 0 for form in FILLER_FORMS}
    for match in _FILLER_PATTERN.finditer(text):
        form = match.group(0)
        canonical_form = form.lower() if form.isascii() else form
        counts[canonical_form] += 1
    return counts


def count_residual_fillers(reference_text: str, hypothesis: str) -> int:
    """正解文にある同じフィラー語形の回数を出力から差し引く。"""
    reference_counts = count_fillers(reference_text)
    hypothesis_counts = count_fillers(hypothesis)
    return sum(
        max(hypothesis_counts[form] - reference_counts[form], 0)
        for form in FILLER_FORMS
    )


def summarize_latency(latencies: Iterable[float]) -> dict[str, int | float | None]:
    """遅延の件数、中央値、線形補間による90パーセンタイルを返す。"""
    values = [float(value) for value in latencies]
    if any(not math.isfinite(value) or value < 0 for value in values):
        raise ValueError("latency_s は有限の0以上の値である必要があります")
    if not values:
        return {"count": 0, "median_s": None, "p90_s": None}
    return {
        "count": len(values),
        "median_s": float(median(values)),
        "p90_s": float(np.percentile(values, 90, method="linear")),
    }

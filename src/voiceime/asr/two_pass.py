"""2回認識（two-pass）：1回目の結果から用語のヒントを選び、2回目の認識結果を採否して1つの文にする。

アプリのエンジン、一括の書き起こし、評価が同じ選び方と結合を使うよう、ここに1つだけ置く。
"""

from __future__ import annotations

import math
import time
import unicodedata
from contextlib import contextmanager
from dataclasses import dataclass, replace
from difflib import SequenceMatcher
from typing import Iterator

import numpy as np
from rapidfuzz.distance import Levenshtein

from voiceime.asr.base import Term, Transcriber, Transcription
from voiceime.formatter.glossary import (
    DEFAULT_MIN_SCORE,
    GlossaryEntry,
    GlossaryIndex,
    find_short_reading_matches,
    normalize_kana,
    score_entry_in_text,
    score_entry_readings,
    select_glossary,
    to_katakana,
)

# ASRの初期プロンプトが長くなりすぎないように、語数と合計文字数を制限する。
ASR_GLOSSARY_MAX_TERMS = 16
ASR_GLOSSARY_MAX_CHARS = 240
# two-passの再認識結果の選び方。既定のalwaysは従来の出力を保つ。
TWO_PASS_POLICIES = ("always", "reading-near", "no-farther", "segment-merge")
# 区間の元文字列と候補語の読みを比べる正規化Levenshtein類似度の下限。
# valで0.60〜0.80を整形まで通して比べ、CERが最も低い0.80を選んだ（`docs/results.csv`の`2026-11-22-segment-merge`）。
SEGMENT_MERGE_MIN_READING_SIMILARITY = 0.80


@contextmanager
def _measure(timings: dict[str, float] | None, stage: str) -> Iterator[None]:
    """段の経過秒を加算する。計測先がない呼び出しでは時計を読まない。"""
    if timings is None:
        yield
        return
    started_at = time.perf_counter()
    try:
        yield
    finally:
        elapsed = time.perf_counter() - started_at
        timings[stage] = timings.get(stage, 0.0) + elapsed


@dataclass(frozen=True)
class MergedEdit:
    """2回目の差分区間と、採否の根拠を記録する。"""

    first_start: int
    first_end: int
    second_start: int
    second_end: int
    old_text: str
    new_text: str
    candidate_surface: str | None
    reading_similarity: float | None
    match_basis: str | None
    accepted: bool
    rejection_reason: str | None


@dataclass(frozen=True)
class MergedTranscription:
    """採用した2回目の差分と、1回目を残した区間を含む結合結果。"""

    text: str
    edits: tuple[MergedEdit, ...]


class TwoPassResult(tuple):
    """two-passの1回目と最終結果を2要素タプルとして保ち、補助仮説と選択用文字列を添える。

    既存の呼び出し側（2要素アンパックや添字参照）を壊さず、
    補助ASRの仮説と整形の用語選択に再利用する合併文字列を返すために使う。
    """

    aux_text: str | None
    selection_text: str

    def __new__(
        cls,
        first_pass: Transcription,
        final: Transcription,
        aux_text: str | None = None,
        selection_text: str | None = None,
    ) -> TwoPassResult:
        instance = super().__new__(cls, (first_pass, final))
        instance.aux_text = aux_text
        instance.selection_text = (
            first_pass.text if selection_text is None else selection_text
        )
        return instance

    @property
    def first_pass(self) -> Transcription:
        """ヒント無しの1回目の認識結果を返す。"""
        return self[0]

    @property
    def final(self) -> Transcription:
        """two-pass後の最終の認識結果を返す。"""
        return self[1]

    def __repr__(self) -> str:
        return (
            f"TwoPassResult(first_pass={self[0]!r}, final={self[1]!r}, "
            f"aux_text={self.aux_text!r}, selection_text={self.selection_text!r})"
        )


def _merge_selection_text(primary_text: str, aux_text: str | None) -> str:
    """用語選択の入力文字列を作る。補助仮説があれば改行でつなぎ、無ければ元の文を返す。"""
    if aux_text and aux_text.strip():
        return f"{primary_text}\n{aux_text}"
    return primary_text


def _normalize_merge_text_with_offsets(
    text: str,
) -> tuple[str, tuple[int, ...], tuple[int, ...]]:
    """比較用文字列と各文字の元位置を作り、分割後の置換位置を復元する。"""
    normalized_chars: list[str] = []
    starts: list[int] = []
    ends: list[int] = []
    for index, character in enumerate(text):
        normalized = to_katakana(unicodedata.normalize("NFKC", character)).casefold()
        for normalized_char in normalized:
            if normalized_char.isspace() or unicodedata.category(normalized_char)[0] in {"P", "S"}:
                continue
            normalized_chars.append(normalized_char)
            starts.append(index)
            ends.append(index + 1)
    return "".join(normalized_chars), tuple(starts), tuple(ends)


def _surface_occurrences(
    text: str, hinted_entries: list[GlossaryEntry]
) -> list[tuple[int, int, int, int, GlossaryEntry]]:
    """2回目の差分内でヒント表記を探し、正規化位置と元位置を返す。"""
    normalized, starts, ends = _normalize_merge_text_with_offsets(text)
    matches: list[tuple[int, int, int, int, int, GlossaryEntry]] = []
    for order, entry in enumerate(hinted_entries):
        surface = _normalize_merge_text_with_offsets(entry.surface)[0]
        if len(surface) < 2:
            continue
        offset = 0
        while (start := normalized.find(surface, offset)) >= 0:
            end = start + len(surface)
            matches.append(
                (starts[start], ends[end - 1], start, end, order, entry)
            )
            offset = end

    selected: list[tuple[int, int, int, int, GlossaryEntry]] = []
    last_normalized_end = -1
    for raw_start, raw_end, start, end, _, entry in sorted(
        matches, key=lambda match: (match[0], -(match[3] - match[2]), match[4])
    ):
        if start < last_normalized_end:
            continue
        selected.append((raw_start, raw_end, start, end, entry))
        last_normalized_end = end
    return selected


def _merge_case_only_hint_surfaces(
    old_text: str,
    new_text: str,
    first_offset: int,
    second_offset: int,
    hinted_entries: list[GlossaryEntry],
) -> tuple[str, list[MergedEdit]]:
    """英字の大小文字だけが変わった区間は、ヒント語の表記部分だけ更新する。"""
    normalized_old, old_starts, old_ends = _normalize_merge_text_with_offsets(old_text)
    normalized_new, new_starts, new_ends = _normalize_merge_text_with_offsets(new_text)
    replacements: list[tuple[int, int, int, int, GlossaryEntry]] = []
    last_normalized_end = 0
    for _, _, normalized_start, normalized_end, entry in _surface_occurrences(
        new_text, hinted_entries
    ):
        surface = _normalize_merge_text_with_offsets(entry.surface)[0]
        if (
            normalized_start < last_normalized_end
            or normalized_old[normalized_start:normalized_end] != surface
            or normalized_new[normalized_start:normalized_end] != surface
        ):
            continue
        old_start = old_starts[normalized_start]
        old_end = old_ends[normalized_end - 1]
        new_start = new_starts[normalized_start]
        new_end = new_ends[normalized_end - 1]
        if old_text[old_start:old_end] == new_text[new_start:new_end]:
            continue
        replacements.append((old_start, old_end, new_start, new_end, entry))
        last_normalized_end = normalized_end

    if not replacements:
        return old_text, []
    parts: list[str] = []
    edits: list[MergedEdit] = []
    old_cursor = 0
    for old_start, old_end, new_start, new_end, entry in replacements:
        parts.append(old_text[old_cursor:old_start])
        parts.append(new_text[new_start:new_end])
        edits.append(
            MergedEdit(
                first_offset + old_start,
                first_offset + old_end,
                second_offset + new_start,
                second_offset + new_end,
                old_text[old_start:old_end],
                new_text[new_start:new_end],
                entry.surface,
                None,
                "surface",
                True,
                None,
            )
        )
        old_cursor = old_end
    parts.append(old_text[old_cursor:])
    return "".join(parts), edits


def _best_reading_span(
    old_normalized: str,
    starts_at: int,
    entry: GlossaryEntry,
    old_text: str,
    old_starts: tuple[int, ...],
    old_ends: tuple[int, ...],
    source_text: str,
    source_offset: int,
) -> tuple[int, int, float] | None:
    """元区間で候補語の読みと最も近い連続範囲を探す。"""
    best: tuple[int, int, float] | None = None
    for reading in entry.readings:
        normalized_reading = _normalize_merge_text_with_offsets(reading)[0]
        if not normalized_reading:
            continue
        if len(normalize_kana(reading)) <= 2:
            for match in find_short_reading_matches(
                reading, source_text, SEGMENT_MERGE_MIN_READING_SIMILARITY * 100
            ):
                local_start = match.start - source_offset
                local_end = match.end - source_offset
                if local_start < 0 or local_end > len(old_text):
                    continue
                normalized_positions = [
                    index
                    for index, (raw_start, raw_end) in enumerate(zip(old_starts, old_ends))
                    if raw_start >= local_start and raw_end <= local_end
                ]
                if not normalized_positions or normalized_positions[0] < starts_at:
                    continue
                candidate = (
                    normalized_positions[0],
                    normalized_positions[-1] + 1,
                    match.score / 100.0,
                )
                if best is None or candidate[2] > best[2]:
                    best = candidate
            continue
        minimum_length = max(
            1,
            math.ceil(len(normalized_reading) * SEGMENT_MERGE_MIN_READING_SIMILARITY),
        )
        maximum_length = math.floor(
            len(normalized_reading) / SEGMENT_MERGE_MIN_READING_SIMILARITY
        )
        for start in range(starts_at, len(old_normalized)):
            for length in range(
                minimum_length,
                min(maximum_length, len(old_normalized) - start) + 1,
            ):
                end = start + length
                similarity = Levenshtein.normalized_similarity(
                    old_normalized[start:end], normalized_reading
                )
                if best is None or similarity > best[2] or (
                    similarity == best[2] and (start, abs(length - len(normalized_reading)))
                    < (best[0], abs((best[1] - best[0]) - len(normalized_reading)))
                ):
                    best = (start, end, similarity)
    return best


def merge_two_pass_text(
    first_text: str, second_text: str, hinted_entries: list[GlossaryEntry]
) -> MergedTranscription:
    """差分区間内で読みと対応したヒント語だけ置き換え、残りは1回目を残す。"""
    # ASCII英字の大小文字だけを等価にして、surfaceのcase修正を分割しない。
    first_key = "".join(
        chr(ord(character) + 32) if "A" <= character <= "Z" else character
        for character in first_text
    )
    second_key = "".join(
        chr(ord(character) + 32) if "A" <= character <= "Z" else character
        for character in second_text
    )
    matcher = SequenceMatcher(None, first_key, second_key, autojunk=False)
    merged_parts: list[str] = []
    edits: list[MergedEdit] = []
    for tag, first_start, first_end, second_start, second_end in matcher.get_opcodes():
        if tag == "equal":
            old_text = first_text[first_start:first_end]
            new_text = second_text[second_start:second_end]
            if old_text == new_text:
                merged_parts.append(old_text)
                continue
            case_merged, case_edits = _merge_case_only_hint_surfaces(
                old_text,
                new_text,
                first_start,
                second_start,
                hinted_entries,
            )
            merged_parts.append(case_merged)
            edits.extend(case_edits)
            continue

        old_text = first_text[first_start:first_end]
        new_text = second_text[second_start:second_end]
        normalized_old, old_starts, old_ends = _normalize_merge_text_with_offsets(old_text)
        surface_matches = _surface_occurrences(new_text, hinted_entries)
        accepted_spans: list[
            tuple[int, int, int, int, GlossaryEntry, float | None, str]
        ] = []
        old_cursor = 0
        for new_start, new_end, _, _, entry in surface_matches:
            normalized_surface = _normalize_merge_text_with_offsets(entry.surface)[0]
            surface_start = normalized_old.find(normalized_surface, old_cursor)
            if surface_start >= 0:
                surface_end = surface_start + len(normalized_surface)
                accepted_spans.append(
                    (
                        old_starts[surface_start],
                        old_ends[surface_end - 1],
                        new_start,
                        new_end,
                        entry,
                        None,
                        "surface",
                    )
                )
                old_cursor = surface_end
                continue
            match = _best_reading_span(
                normalized_old,
                old_cursor,
                entry,
                old_text,
                old_starts,
                old_ends,
                first_text,
                first_start,
            )
            if match is None or match[2] < SEGMENT_MERGE_MIN_READING_SIMILARITY:
                continue
            normalized_start_old, normalized_end_old, similarity = match
            old_raw_start = old_starts[normalized_start_old]
            old_raw_end = old_ends[normalized_end_old - 1]
            accepted_spans.append(
                (
                    old_raw_start,
                    old_raw_end,
                    new_start,
                    new_end,
                    entry,
                    similarity,
                    "reading",
                )
            )
            old_cursor = normalized_end_old

        if not accepted_spans:
            merged_parts.append(old_text)
            if _normalize_merge_text_with_offsets(old_text)[0] != _normalize_merge_text_with_offsets(new_text)[0]:
                best_surface = surface_matches[0][4].surface if surface_matches else None
                best_similarity = None
                if surface_matches and normalized_old:
                    candidate_span = _best_reading_span(
                        normalized_old,
                        0,
                        surface_matches[0][4],
                        old_text,
                        old_starts,
                        old_ends,
                        first_text,
                        first_start,
                    )
                    best_similarity = candidate_span[2] if candidate_span else None
                reason = (
                    "ヒント語に読みがない"
                    if best_surface and not surface_matches[0][4].readings
                    else "元区間が読みから遠い"
                    if best_surface and best_similarity is not None
                    else "ヒント表記と読みが対応しない"
                )
                edits.append(
                    MergedEdit(
                        first_start,
                        first_end,
                        second_start,
                        second_end,
                        old_text,
                        new_text,
                        best_surface,
                        best_similarity,
                        None,
                        False,
                        reason,
                    )
                )
            continue

        merged_text_parts: list[str] = []
        old_raw_cursor = new_raw_cursor = 0
        old_residual_parts: list[str] = []
        new_residual_parts: list[str] = []
        for old_start, old_end, new_start, new_end, entry, similarity, match_basis in accepted_spans:
            old_residual_parts.append(old_text[old_raw_cursor:old_start])
            new_residual_parts.append(new_text[new_raw_cursor:new_start])
            merged_text_parts.append(old_text[old_raw_cursor:old_start])
            merged_text_parts.append(new_text[new_start:new_end])
            edits.append(
                MergedEdit(
                    first_start + old_start,
                    first_start + old_end,
                    second_start + new_start,
                    second_start + new_end,
                    old_text[old_start:old_end],
                    new_text[new_start:new_end],
                    entry.surface,
                    similarity,
                    match_basis,
                    True,
                    None,
                )
            )
            old_raw_cursor = old_end
            new_raw_cursor = new_end
        old_residual_parts.append(old_text[old_raw_cursor:])
        new_residual_parts.append(new_text[new_raw_cursor:])
        merged_text_parts.append(old_text[old_raw_cursor:])
        merged_parts.append("".join(merged_text_parts))
        old_residual = "".join(old_residual_parts)
        new_residual = "".join(new_residual_parts)
        if _normalize_merge_text_with_offsets(old_residual)[0] != _normalize_merge_text_with_offsets(new_residual)[0]:
            edits.append(
                MergedEdit(
                    first_start,
                    first_end,
                    second_start,
                    second_end,
                    old_residual,
                    new_residual,
                    None,
                    None,
                    None,
                    False,
                    "ヒント語の読みと対応する差分以外",
                )
            )
    return MergedTranscription("".join(merged_parts), tuple(edits))


def transcribe_with_hints(
    transcriber: Transcriber,
    audio: np.ndarray,
    glossary: list[GlossaryEntry],
    mode: str,
    hint_format: str,
    screen_glossary: list[GlossaryEntry] | None = None,
    two_pass_policy: str = "always",
    selection_index: GlossaryIndex | None = None,
):
    """用語のヒントの渡し方（none、static、two-pass）に従って1区間を認識する。

    two-passでは、ヒント無しの1回目の結果に近い語を用語集から選び、選べた場合だけヒント付きで認識し直す。
    アプリの認識と評価（`voiceime.asr.run`）で同じ選び方を使うため、ここに1つだけ置く。
    """
    if mode == "none":
        return transcriber.transcribe(audio, None)
    if mode == "static":
        return transcriber.transcribe(audio, asr_hints(glossary, hint_format))
    return transcribe_two_pass(
        transcriber,
        audio,
        glossary,
        hint_format,
        screen_glossary,
        two_pass_policy=two_pass_policy,
        selection_index=selection_index,
    )[1]


def _select_two_pass_hints(
    selection_text: str,
    first_pass_text: str,
    glossary: list[GlossaryEntry],
    hint_format: str,
    screen_glossary: list[GlossaryEntry] | None,
    two_pass_policy: str,
    selection_index: GlossaryIndex | None,
) -> tuple[list[Term] | None, list[GlossaryEntry]]:
    """two-passの2回目認識に使うヒント一覧と、対応する用語エントリを返す。"""
    index = selection_index
    if index is None and any(entry.aliases for entry in glossary):
        index = GlossaryIndex(glossary)
    normalized_selection, alias_entries = (
        index.replace_aliases(selection_text) if index is not None else (selection_text, [])
    )
    selected_from_speech = select_glossary(
        normalized_selection,
        glossary,
        selection_index=index,
    )
    if not alias_entries and not selected_from_speech:
        return None, []
    all_candidates = [*alias_entries, *(screen_glossary or []), *selected_from_speech]
    hints = asr_hints(all_candidates, hint_format)
    if not hints:
        return None, []
    entries_by_surface: dict[str, GlossaryEntry] = {}
    for entry in all_candidates:
        entries_by_surface.setdefault(entry.surface, entry)
    hinted_entries = [
        entries_by_surface[term.surface]
        for term in hints
        if term.surface in entries_by_surface
    ]
    if two_pass_policy == "reading-near" and max(
        (score_entry_readings(entry, first_pass_text) for entry in hinted_entries),
        default=0.0,
    ) < DEFAULT_MIN_SCORE:
        return None, []
    return hints, hinted_entries


def transcribe_two_pass(
    transcriber: Transcriber,
    audio: np.ndarray,
    glossary: list[GlossaryEntry],
    hint_format: str,
    screen_glossary: list[GlossaryEntry] | None = None,
    two_pass_policy: str = "always",
    selection_index: GlossaryIndex | None = None,
    aux_text: str | None = None,
    first_pass: Transcription | None = None,
    *,
    timings: dict[str, float] | None = None,
    speculative_second_pass: tuple[list[Term], Transcription, float] | None = None,
) -> TwoPassResult:
    """two-passの結果を返す。1回目で語を選べなければ、画面語だけでは再認識しない。

    画面OCRには発話と無関係な語も含まれる。
    画面語だけで全区間を再認識すると遅延が増えるため、1回目の選択語が必要。
    学習データ作りでは1回目の結果も使うため、最初の認識結果は捨てずに返す。
    `aux_text`が与えられた場合は「1回目＋改行＋補助仮説」で用語を選び、
    同じ選択用文字列と補助仮説を返り値へ添える。
    """
    if two_pass_policy not in TWO_PASS_POLICIES:
        raise ValueError(f"two_pass_policyが不正: {two_pass_policy}")
    if aux_text is not None and not isinstance(aux_text, str):
        raise TypeError("補助ASRの結果aux_textは文字列ではない")
    if first_pass is None:
        with _measure(timings, "asr_first_pass"):
            first_pass = transcriber.transcribe(audio, None)
    if not isinstance(first_pass.text, str):
        raise TypeError("ASRの結果textは文字列ではない")
    with _measure(timings, "selection_text_merge"):
        selection_text = _merge_selection_text(first_pass.text, aux_text)
    with _measure(timings, "asr_glossary_selection"):
        hints, hinted_entries = _select_two_pass_hints(
            selection_text,
            first_pass.text,
            glossary,
            hint_format,
            screen_glossary,
            two_pass_policy,
            selection_index,
        )
        if not hints:
            return TwoPassResult(
                first_pass,
                first_pass,
                aux_text=aux_text,
                selection_text=selection_text,
            )

    if speculative_second_pass is not None and speculative_second_pass[0] == hints:
        second_pass = speculative_second_pass[1]
        if timings is not None:
            timings["asr_second_pass"] = timings.get("asr_second_pass", 0.0) + speculative_second_pass[2]
    else:
        with _measure(timings, "asr_second_pass"):
            second_pass = transcriber.transcribe(audio, hints)
    if two_pass_policy == "segment-merge":
        with _measure(timings, "asr_segment_merge"):
            merged = merge_two_pass_text(
                first_pass.text, second_pass.text, hinted_entries
            )
            return TwoPassResult(
                first_pass,
                replace(second_pass, text=merged.text),
                aux_text=aux_text,
                selection_text=selection_text,
            )
    if two_pass_policy == "no-farther":
        with _measure(timings, "asr_second_pass_check"):
            first_score = max(
                (score_entry_in_text(entry, first_pass.text) for entry in hinted_entries),
                default=0.0,
            )
            second_score = max(
                (score_entry_in_text(entry, second_pass.text) for entry in hinted_entries),
                default=0.0,
            )
        if second_score < first_score:
            return TwoPassResult(
                first_pass,
                first_pass,
                aux_text=aux_text,
                selection_text=selection_text,
            )
    return TwoPassResult(
        first_pass,
        second_pass,
        aux_text=aux_text,
        selection_text=selection_text,
    )


def asr_hints(glossary: list[GlossaryEntry], hint_format: str) -> list[Term] | None:
    """用語のsurfaceと最初のreadingを最大16語・240文字までASRへ渡す。"""
    hints: list[Term] = []
    for entry in glossary:
        if any(term.surface == entry.surface for term in hints) or len(hints) >= ASR_GLOSSARY_MAX_TERMS:
            continue
        reading = entry.readings[0] if entry.readings else ""
        if hint_format == "surface-reading" and not reading:
            continue
        candidate = [*hints, Term(entry.surface, reading)]
        if hint_format == "surface-reading":
            joined_length = len("\n".join(f"{term.surface}={term.reading}" for term in candidate))
        else:
            joined_length = len("、".join(term.surface for term in candidate))
        if joined_length <= ASR_GLOSSARY_MAX_CHARS:
            hints.append(candidate[-1])
    return hints or None

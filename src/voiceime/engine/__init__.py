"""区間認識、整形、履歴保存をJSON Linesプロトコルへ接続する。"""

from __future__ import annotations

import json
import logging
import math
import os
import re
import sys
import threading
import time
import unicodedata
from collections import deque
from contextlib import contextmanager, redirect_stdout
from dataclasses import dataclass, field, replace
from datetime import datetime
from difflib import SequenceMatcher
from pathlib import Path
from typing import Callable, Iterable, Iterator, TextIO

import numpy as np
from rapidfuzz.distance import Levenshtein

from voiceime.asr.base import Term, Transcriber, Transcription, load_audio
from voiceime.engine.corrections import (
    CORRECTIONS_AUDIO_DIR_NAME,
    CORRECTIONS_FILE_NAME,
    USER_GLOSSARY_FILE_NAME,
    append_private_jsonl,
    build_correction_record,
    concatenate_wavs,
    correction_audio_name,
    parse_glossary_additions,
    prepare_private_dir,
    suggest_glossary_additions,
)
from voiceime.formatter.glossary import (
    DEFAULT_MAX_ENTRIES,
    DEFAULT_MIN_SCORE,
    ExactTermIndex,
    GlossaryIndex,
    GlossaryEntry,
    extract_screen_dynamic_glossary,
    find_short_reading_matches,
    normalize_kana,
    score_entry_in_text,
    score_entry_readings,
    select_glossary,
    select_glossary_with_priority,
    select_screen_glossary,
    to_katakana,
)
from voiceime.formatter.output_check import is_valid_output
from voiceime.formatter.prompt import FormatterInput
from voiceime.formatter.restore import restore_recognized_terms
from voiceime.formatter.rules import format_with_rules

logger = logging.getLogger(__name__)

# ASRの初期プロンプトが長くなりすぎないように、語数と合計文字数を制限する。
ASR_GLOSSARY_MAX_TERMS = 16
ASR_GLOSSARY_MAX_CHARS = 240
# startで受け取る画面文字列を、プロトコルの最大4,000字に切り詰める。
SCREEN_TEXT_MAX_CHARS = 4000
# startで受け取る文脈の文（カーソルより前の文など）の上限。超えた分はカーソルに近い末尾を残す。
CONTEXT_TEXT_MAX_CHARS = 4000
# 文脈（context_textと同じアプリの直前の発話）から優先する語の上限。画面の語より後ろに足すので、候補の一覧を押し流さない数にする。
CONTEXT_GLOSSARY_MAX_TERMS = 8
# 整形モデルへ渡す文脈の文（直前の発話とcontext_text）の上限字数。超えた分は末尾（話す位置に近い側）を残す。
# 整形の入力を長くしすぎず、整形の遅延を抑えるため。
FORMATTER_CONTEXT_MAX_CHARS = 300
# 前回のモデル使用からこの秒数以上たった復帰時または録音開始時に、モデルのメモリを読み戻す。macOS は使っていない間に
# モデルのメモリを圧縮・スワップへ追い出し、読み戻しに数秒かかる（20時間置いた後の1回目で全段が約10倍遅くなった）。
PREWARM_IDLE_S = 60.0
# two-passの再認識結果の選び方。既定のalwaysは従来の出力を保つ。
TWO_PASS_POLICIES = ("always", "reading-near", "no-farther", "segment-merge")
# 区間の元文字列と候補語の読みを比べる正規化Levenshtein類似度の下限。
# valで0.60〜0.80を整形まで通して比べ、CERが最も低い0.80を選んだ（`docs/results.csv`の`2026-11-22-segment-merge`）。
SEGMENT_MERGE_MIN_READING_SIMILARITY = 0.80


def _idle_clock() -> float:
    """macOSではスリープ中の時間も含め、前回モデルを使ってからの経過を測る。"""
    if sys.platform == "darwin":
        return time.clock_gettime(time.CLOCK_MONOTONIC_RAW)
    return time.monotonic()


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


@dataclass
class _Session:
    """1回の録音の区間、認識結果、終了状態を保持する。"""

    session_id: str
    app_name: str | None
    glossary: list[GlossaryEntry]
    screen_text: str = ""
    screen_glossary: list[GlossaryEntry] = field(default_factory=list)
    dynamic_screen_glossary: list[GlossaryEntry] = field(default_factory=list)
    # context_textと同じアプリの直前の発話から選んだ語（screen_glossaryと重ならない）。履歴のcontext_termsにも使う。
    context_glossary: list[GlossaryEntry] = field(default_factory=list)
    # 整形モデルへ渡す文脈の文（FormatterInput.context）。startの時点で決め、先読み整形と確定時の整形で同じ値を使う。
    formatter_context: str | None = None
    seen_seq: set[int] = field(default_factory=set)
    texts: dict[int, str] = field(default_factory=dict)
    selection_texts: dict[int, str] = field(default_factory=dict)
    # 整形へ複数のASR結果を渡す形式（formatter_input="d"）で使う、区間ごとの1回目と補助ASRの文。
    first_texts: dict[int, str] = field(default_factory=dict)
    aux_texts: dict[int, str] = field(default_factory=dict)
    segment_timing_totals: dict[str, float] = field(default_factory=dict)
    # finishを受けた後に最後の区間が完了した場合だけ、その計測値を保持する。
    last_segment_timings: dict[str, float] = field(default_factory=dict)
    pending: int = 0
    finish_at: float | None = None
    asr_done_at: float | None = None
    mode: str | None = None
    cancelled: bool = False
    finalizing: bool = False
    # 区間番号ごとの最新推測世代。発話再開後に古い推測が完了しても捨てるために使う。
    speculation_generations: dict[int, int] = field(default_factory=dict)
    # 完了済みで未消費の推測結果。確定区間と音声サンプル列が完全一致したときだけ再利用する。
    speculations: dict[int, _SpeculationResult] = field(default_factory=dict)
    # セッション中に1件以上speculate要求を受けたか。未使用時はtimingsへ余計なキーを出さない。
    speculation_requested: bool = False
    # 確定区間で推測結果を再利用したか、および前倒しできた見込み秒数。
    speculation_reused: bool = False
    speculation_saved_s: float = 0.0
    # 先読みASRに続けて実行した先読み整形の結果。確定時の入力が完全一致したときだけ再利用する。
    speculative_format: _SpeculativeFormatResult | None = None
    # このセッションの開始時に走った読み戻し（prewarm）の段ごとの秒数。走らなかった回は空のまま。
    prewarm_timings: dict[str, float] = field(default_factory=dict)
    # 区間番号ごとに受け取った一時WAVのパス。直前の発話の訂正で音声を保存するために覚えておく。
    wav_paths: dict[int, Path] = field(default_factory=dict)

    @property
    def priority_glossary(self) -> list[GlossaryEntry]:
        """ASRのヒントと整形の候補で優先する登録済みの語を、画面の語、文脈の語の順で返す。"""
        return [*self.screen_glossary, *self.context_glossary]


@dataclass(frozen=True)
class _LastUtterance:
    """resultを送った最後の発話の認識の詳細。直前の出力の訂正（Quick Fix）で記録に書くために保持する。"""

    session_id: str
    raw_text: str
    first_pass_text: str
    # 補助ASRを使わない構成、または全区間で補助ASRが失敗した場合はNone。
    aux_text: str | None
    # 整形に渡した候補語の表記（`select_glossary_with_priority`が返した順）。整形しなかった場合は空。
    candidates: tuple[str, ...]
    text: str
    format_ok: bool
    app_name: str | None
    screen_text: str
    # 区間WAVのパス（seqの順）。
    wav_paths: tuple[Path, ...]


@dataclass(frozen=True)
class _SegmentJob:
    """ASR workerへ渡す確定区間と、それを所有するセッション。"""

    session: _Session
    seq: int
    wav_path: Path
    received_at: float = field(default_factory=time.perf_counter)


@dataclass(frozen=True)
class _SpeculateJob:
    """開いている区間の認識を先に始めるための推測要求。"""

    session: _Session
    seq: int
    wav_path: Path
    generation: int


@dataclass
class _SpeculationResult:
    """推測認識の出力と、再利用時の完全一致照合に使う音声サンプル列を保持する。"""

    audio: np.ndarray
    transcription: Transcription
    selection_text: str | None
    first_text: str | None
    aux_text: str | None
    timings: dict[str, float]
    started_at: float
    finished_at: float


@dataclass
class _SpeculativeFormatResult:
    """先読み整形の結果と、確定時に完全一致を確かめるための入力キーを保持する。"""

    ordered_seqs: tuple[int, ...]
    raw_text: str
    glossary_selection_text: str
    formatter_input: FormatterInput | None
    screen_glossary: tuple[GlossaryEntry, ...]
    glossary_index: GlossaryIndex
    formatted_text: str
    format_ok: bool
    selected_candidates: tuple[GlossaryEntry, ...]
    timings: dict[str, float]
    started_at: float
    finished_at: float


@dataclass(frozen=True)
class _PrewarmJob:
    """休止後にモデルを読み戻す要求。復帰通知からの要求には録音セッションがない。"""

    session: _Session | None


@dataclass(frozen=True)
class _FinalizeJob:
    """区間の無いセッションをworker側で整形・出力する要求。"""

    session: _Session


class _JobQueue:
    """通常ジョブを推測ジョブより常に優先して取り出すスレッド安全なジョブキュー。

    MacのGPU競合を避けるため単一workerへジョブを供給し、推測ジョブは同一の(session_id, seq)に
    つき待機中の最新1件だけを保持して古い推測を捨てる。
    """

    def __init__(self) -> None:
        self._condition = threading.Condition()
        self._normal: deque[_SegmentJob | _FinalizeJob | None] = deque()
        self._speculations: dict[tuple[str, int], _SpeculateJob] = {}
        # 読み戻しは通常・推測のどちらも無いときだけ取り出す。待機中は最新1件だけを持つ。
        self._prewarm: _PrewarmJob | None = None
        self._unfinished = 0

    def put(self, job: _SegmentJob | _FinalizeJob | None) -> None:
        """確定区間・finish・終了番兵を通常キューへ積む。"""
        with self._condition:
            self._normal.append(job)
            self._unfinished += 1
            self._condition.notify()

    def put_speculation(self, job: _SpeculateJob) -> None:
        """推測ジョブを積む。同じ区間の待機中推測があれば置き換えて捨てる。"""
        key = (job.session.session_id, job.seq)
        with self._condition:
            existed = key in self._speculations
            if existed:
                del self._speculations[key]
            else:
                self._unfinished += 1
            self._speculations[key] = job
            self._condition.notify()

    def put_prewarm(self, job: _PrewarmJob) -> None:
        """読み戻しジョブを積む。待機中の読み戻しがあれば置き換える。"""
        with self._condition:
            if self._prewarm is None:
                self._unfinished += 1
            self._prewarm = job
            self._condition.notify()

    def has_waiting(self) -> bool:
        """読み戻し以外に取り出し待ちのジョブがあるかを返す（読み戻しを途中で打ち切る判断に使う）。"""
        with self._condition:
            return bool(self._normal or self._speculations)

    def drop_speculation(self, session_id: str, seq: int | None = None) -> None:
        """不要になった待機中の推測ジョブを取り除き、未完了カウントを減らす。"""
        with self._condition:
            removed = 0
            if seq is not None:
                if self._speculations.pop((session_id, seq), None) is not None:
                    removed = 1
            else:
                keys = [key for key in self._speculations if key[0] == session_id]
                for key in keys:
                    del self._speculations[key]
                removed = len(keys)
            if removed:
                self._unfinished -= removed
                if self._unfinished < 0:
                    raise ValueError("未完了ジョブ数が負になった")
                if self._unfinished == 0:
                    self._condition.notify_all()

    def get(self) -> _SegmentJob | _FinalizeJob | _SpeculateJob | _PrewarmJob | None:
        """次のジョブを取り出す。通常、推測、読み戻しの順に優先する。"""
        with self._condition:
            while not self._normal and not self._speculations and self._prewarm is None:
                self._condition.wait()
            if self._normal:
                return self._normal.popleft()
            if self._speculations:
                first_key = next(iter(self._speculations))
                return self._speculations.pop(first_key)
            job, self._prewarm = self._prewarm, None
            return job

    def task_done(self) -> None:
        """取り出したジョブ1件の完了を通知する。"""
        with self._condition:
            self._unfinished -= 1
            if self._unfinished < 0:
                raise ValueError("task_doneの呼び出し回数が投入数を超えた")
            if self._unfinished == 0:
                self._condition.notify_all()

    def join(self) -> None:
        """投入済みおよび実行中の全ジョブが完了するまで待機する。"""
        with self._condition:
            while self._unfinished > 0:
                self._condition.wait()


def _audio_samples_match(expected: np.ndarray, actual: np.ndarray) -> bool:
    """推測時と確定時で認識器へ渡す音声サンプル列が完全に一致するかを返す。

    末尾の無音余白（trailingSilenceMs）や発話再開の差で出力が変わらないよう、
    dtype・shape・全要素の一致（NaNは不一致）を再利用の必須条件とする。
    """
    return (
        expected.shape == actual.shape
        and expected.dtype == actual.dtype
        and bool(np.array_equal(expected, actual))
    )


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


# 整形LLMへ渡す入力の形式。"text"は採否後の1文だけ（第2弾までのモデル）、
# "d"は1回目・採否後・補助ASRの3つ（補助ASRの仮説も入力にして学習したモデル）。
FORMATTER_INPUTS = ("text", "d")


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


def _speculative_format_mismatch(
    spec_format: _SpeculativeFormatResult | None,
    *,
    ordered_seqs: tuple[int, ...],
    raw_text: str,
    glossary_selection_text: str | None,
    formatter_input: FormatterInput | None,
    screen_glossary: tuple[GlossaryEntry, ...],
    glossary_index: GlossaryIndex,
) -> str:
    """先読み整形を再利用できなかったとき、確定時の入力のうち最初に違った項目の名前を返す。

    再利用の判定（`_finalize_session`）と同じ項目を同じ順に比べる。先読み整形が無かった場合は`none`。
    """
    if spec_format is None:
        return "none"
    checks = (
        ("ordered_seqs", spec_format.ordered_seqs == ordered_seqs),
        ("raw_text", spec_format.raw_text == raw_text),
        ("glossary_selection_text", spec_format.glossary_selection_text == glossary_selection_text),
        ("formatter_input", spec_format.formatter_input == formatter_input),
        ("screen_glossary", spec_format.screen_glossary == screen_glossary),
        ("glossary_index", spec_format.glossary_index is glossary_index),
    )
    return next((name for name, same in checks if not same), "unknown")


class RecognitionEngine:
    """ASRと整形器を直列workerで動かし、セッションごとの結果をJSON Linesで返す。"""

    def __init__(
        self,
        transcriber: Transcriber,
        glossary: list[GlossaryEntry],
        formatter_kind: str,
        formatter: object | None,
        history_path: str | Path,
        asr_name: str,
        formatter_name: str,
        asr_accepts_glossary: bool,
        asr_hint_mode: str = "two-pass",
        asr_hint_format: str = "surface",
        audio_loader: Callable[[Path], np.ndarray] = load_audio,
        two_pass_policy: str = "always",
        aux_transcriber: Transcriber | None = None,
        formatter_input: str = "text",
        formatter_max_glossary: int = DEFAULT_MAX_ENTRIES,
        glossary_min_score: float = DEFAULT_MIN_SCORE,
        fuzzy_alt_readings: bool = False,
        enable_speculation: bool = True,
        enable_prewarm: bool = True,
        parallel_formatter_prewarm: bool = False,
        clock: Callable[[], float] = _idle_clock,
        glossary_files: Iterable[str | Path] = (),
        glossary_loader: Callable[[], tuple[list[GlossaryEntry], list[Path]]] | None = None,
        user_data_dir: str | Path | None = None,
        utterance_audio_dir: str | Path | None = None,
        context_utterances: int = 3,
        context_minutes: float = 10.0,
        formatter_context: int = 0,
        exact_terms: Iterable[GlossaryEntry] = (),
    ) -> None:
        """既存のASR・formatterと入出力先を受け取る。

        履歴はセッション処理の前に本人だけが読める権限で準備する。
        `glossary_min_score`と`fuzzy_alt_readings`は用語選択の規則で、整形の一覧とASRのヒントの両方に効く。
        `glossary_files`は読み込んでいる辞書ファイルの一覧、`glossary_loader`は起動時と同じ方法で辞書を読み直し
        辞書とファイルの一覧を返す関数、`user_data_dir`は訂正の記録・音声・本人用の辞書の保存先（`data/user/`）、
        `utterance_audio_dir`は結果を返した発話の音声の保存先（`None`なら保存しない）。
        訂正の保存先が無い場合は訂正を保存せず、読み直す関数が無い場合は辞書を読み直さない。
        `context_utterances`と`context_minutes`は、同じアプリの直前の発話を文脈に使う件数と経過分数の上限（件数0で使わない）。
        `formatter_context`は、整形モデルへ文脈として渡す直前の発話の件数（0で渡さない）。経過分数の上限は共有する。
        `exact_terms`は、読みか表記が認識文と完全に一致したときだけ整形の候補に足す大きな用語集。ASRのヒントには使わない。
        """
        if formatter_kind not in {"rules", "none", "model"}:
            raise ValueError(f"formatter_kindが不正: {formatter_kind}")
        if formatter_kind == "model" and formatter is None:
            raise ValueError("formatter_kind=modelにはformatterが必要")
        if asr_hint_mode not in {"none", "static", "two-pass"}:
            raise ValueError(f"asr_hint_modeが不正: {asr_hint_mode}")
        if asr_hint_format not in {"surface", "surface-reading"}:
            raise ValueError(f"asr_hint_formatが不正: {asr_hint_format}")
        if two_pass_policy not in TWO_PASS_POLICIES:
            raise ValueError(f"two_pass_policyが不正: {two_pass_policy}")
        self.transcriber = transcriber
        self.glossary = glossary
        self.glossary_index = GlossaryIndex(
            glossary, fuzzy_alt_readings=fuzzy_alt_readings, min_score=glossary_min_score
        )
        self._exact_terms = list(exact_terms)
        self._exact_term_index = ExactTermIndex(self._exact_terms, glossary)
        self.formatter_kind = formatter_kind
        self.formatter = formatter
        self.history_path = Path(history_path)
        self.asr_name = asr_name
        self.formatter_name = formatter_name
        self.asr_accepts_glossary = asr_accepts_glossary
        self.asr_hint_mode = asr_hint_mode
        self.asr_hint_format = asr_hint_format
        self.two_pass_policy = two_pass_policy
        self.audio_loader = audio_loader
        self.aux_transcriber = aux_transcriber
        if formatter_input not in FORMATTER_INPUTS:
            raise ValueError(f"formatter_inputは{FORMATTER_INPUTS}のいずれか: {formatter_input}")
        if formatter_input == "d" and aux_transcriber is None:
            raise ValueError("formatter_input='d'には補助ASR（aux_transcriber）が必要です")
        self.formatter_input = formatter_input
        if formatter_max_glossary < 1:
            raise ValueError(f"formatter_max_glossaryは1以上: {formatter_max_glossary}")
        # 整形LLMへ渡す用語一覧の上限件数。
        self.formatter_max_glossary = formatter_max_glossary
        # 発話後の短い無音で届く推測認識を有効にするか。
        self.enable_speculation = enable_speculation
        # しばらく使わなかった後の録音開始で、モデルのメモリを先に読み戻すか。
        self.enable_prewarm = enable_prewarm
        # 整形モデルの読み戻しをASRの読み戻しと並行に走らせるか。ASRもMLXを使う構成では、
        # MLXを2つのスレッドから同時に使わないようFalseにする。
        self.parallel_formatter_prewarm = parallel_formatter_prewarm
        # 並行の読み戻しを走らせているスレッド。整形モデルを使う前に完了を待つ。
        self._formatter_prewarm_thread: threading.Thread | None = None
        # 読み戻しを走らせた回数。毎回少し違う無音を作るために使う。
        self._prewarm_count = 0
        self._clock = clock
        # 最後にモデルを使った時刻（clockの値）。起動時のwarm-upとジョブの完了で更新する。
        self._last_model_use = clock()
        self._sessions: dict[str, _Session] = {}
        self._state_lock = threading.RLock()
        self._output_lock = threading.Lock()
        self._history_lock = threading.Lock()
        self._jobs = _JobQueue()
        self._worker: threading.Thread | None = None
        self._closing = False
        self._transcriber_closed = False
        self._output: TextIO | None = None
        # 直前の出力の訂正に使う設定と状態。直前の発話はresultを送るたびに置き換える。
        self.glossary_files = [Path(path) for path in glossary_files]
        self.glossary_loader = glossary_loader
        self.user_data_dir = Path(user_data_dir) if user_data_dir is not None else None
        self.utterance_audio_dir = (
            Path(utterance_audio_dir) if utterance_audio_dir is not None else None
        )
        self._last_utterance: _LastUtterance | None = None
        if context_utterances < 0:
            raise ValueError(f"context_utterancesは0以上: {context_utterances}")
        if context_minutes < 0:
            raise ValueError(f"context_minutesは0以上: {context_minutes}")
        if formatter_context < 0:
            raise ValueError(f"formatter_contextは0以上: {formatter_context}")
        # 次の発話の文脈に使う直前の発話の件数と、使える経過時間（分）の上限。
        self.context_utterances = context_utterances
        self.context_minutes = context_minutes
        # 整形モデルへ文脈として渡す直前の発話の件数。候補選びの件数（context_utterances）とは独立に決める。
        self.formatter_context = formatter_context
        # アプリ名ごとの直近の発話（結果を返した時刻のclockの値と整形後の文）。メモリだけに置き、保存しない。
        self._recent_utterances: dict[str, deque[tuple[float, str]]] = {}
        # 訂正の記録・音声・辞書への書き込みと辞書の読み直しを1件ずつ行うためのロック。
        self._corrections_lock = threading.Lock()
        self._prepare_history()

    def _prepare_history(self) -> None:
        """履歴ファイルを作成し、既存ファイルも本人だけが読める0600へ揃える。"""
        self.history_path.parent.mkdir(parents=True, exist_ok=True)
        descriptor = os.open(
            self.history_path,
            os.O_WRONLY | os.O_CREAT | os.O_APPEND,
            0o600,
        )
        try:
            os.fchmod(descriptor, 0o600)
        finally:
            os.close(descriptor)

    def warm_up(self) -> None:
        """readyを出す前にASRと、選択された整形器の初回推論を実行する。"""
        audio = np.zeros(16000, dtype=np.float32)
        with redirect_stdout(sys.stderr):
            self.transcriber.transcribe(audio, None)
            if self.aux_transcriber is not None:
                try:
                    self.aux_transcriber.transcribe(audio, None)
                except Exception:
                    logger.warning(
                        "補助ASRのwarm-upに失敗したため補助なしで続けます",
                        exc_info=True,
                    )
            if self.formatter_kind == "rules":
                format_with_rules("音声入力", self.glossary)
            elif self.formatter_kind == "model":
                self.formatter.format("音声入力", [])
        self._last_model_use = self._clock()

    def serve(self, source: Iterable[str], output: TextIO) -> None:
        """warm-up後にreadyを返し、入力を処理してworkerの結果をすべて出力する。"""
        self._output = output
        try:
            self.warm_up()
            self._write_event({
                "type": "ready", "asr": self.asr_name, "formatter": self.formatter_name,
                "supports_prewarm": self.enable_prewarm,
            })
            self._worker = threading.Thread(target=self._work, name="voiceime-asr", daemon=True)
            self._worker.start()
            for line in source:
                if self.handle_line(line):
                    break
        finally:
            self.close()

    def handle_line(self, line: str) -> bool:
        """JSON Linesの1件を検証して処理し、shutdownならTrueを返す。"""
        try:
            message = json.loads(line)
        except json.JSONDecodeError as error:
            self._write_event({"type": "error", "message": f"JSONを読めない: {error.msg}"})
            return False
        if not isinstance(message, dict):
            self._write_event({"type": "error", "message": "要求はJSON objectで指定する"})
            return False

        message_type = message.get("type")
        if message_type == "start":
            self._start_session(message)
        elif message_type == "prewarm":
            self._request_prewarm()
        elif message_type == "segment":
            self._enqueue_segment(message)
        elif message_type == "speculate":
            self._enqueue_speculation(message)
        elif message_type == "finish":
            self._finish_session(message)
        elif message_type == "cancel":
            self._cancel_session(message)
        elif message_type in {"correction_draft", "correction_commit"}:
            self._handle_correction(message)
        elif message_type == "shutdown":
            return True
        else:
            self._write_event({"type": "error", "message": f"未知の要求type: {message_type!r}"})
        return False

    def close(self) -> None:
        """未完了セッションを破棄し、finish済みの要求を完了してworkerを閉じる。"""
        with self._state_lock:
            self._closing = True
            for session_id, session in list(self._sessions.items()):
                if session.finish_at is None:
                    session.cancelled = True
                    session.speculations.clear()
                    session.speculative_format = None
                    self._jobs.drop_speculation(session_id)
                    del self._sessions[session_id]
        if self._worker is not None:
            self._jobs.join()
            self._jobs.put(None)
            self._worker.join()
            self._worker = None
        self._wait_formatter_prewarm()
        if not self._transcriber_closed:
            self._transcriber_closed = True
            for label, target in (("ASR", self.transcriber), ("補助ASR", self.aux_transcriber)):
                close_transcriber = getattr(target, "close", None)
                if callable(close_transcriber):
                    try:
                        with redirect_stdout(sys.stderr):
                            close_transcriber()
                    except Exception:
                        logger.exception("%s workerを終了できませんでした", label)

    def _start_session(self, message: dict) -> None:
        """新しい録音セッションを登録し、同じIDの古い処理があれば無効化する。"""
        session_id = message.get("session_id")
        app = message.get("app")
        if not isinstance(session_id, str) or not session_id:
            self._write_event({"type": "error", "message": "startにはsession_idが必要"})
            return
        app_name = app.get("name") if isinstance(app, dict) and isinstance(app.get("name"), str) else None
        screen_text = message.get("screen_text")
        if not isinstance(screen_text, str):
            screen_text = ""
        screen_text = screen_text[:SCREEN_TEXT_MAX_CHARS]
        screen_glossary = select_screen_glossary(screen_text, self.glossary)
        dynamic_screen_glossary = extract_screen_dynamic_glossary(screen_text, self.glossary)
        context_text = message.get("context_text")
        if not isinstance(context_text, str):
            context_text = ""
        context_text = context_text[-CONTEXT_TEXT_MAX_CHARS:]
        with self._state_lock:
            context_glossary = self._select_context_glossary(
                context_text,
                self._recent_texts_for(app_name, self.context_utterances),
                screen_glossary,
            )
            formatter_context = self._build_formatter_context(
                context_text, self._recent_texts_for(app_name, self.formatter_context)
            )
            previous = self._sessions.get(session_id)
            if previous is not None:
                previous.cancelled = True
                previous.speculations.clear()
                previous.speculative_format = None
                self._jobs.drop_speculation(session_id)
            session = self._sessions[session_id] = _Session(
                session_id,
                app_name,
                self.glossary,
                screen_text=screen_text,
                screen_glossary=screen_glossary,
                dynamic_screen_glossary=dynamic_screen_glossary,
                context_glossary=context_glossary,
                formatter_context=formatter_context,
            )
            self._request_prewarm(session)

    def _recent_texts_for(self, app_name: str | None, limit: int) -> list[str]:
        """同じアプリへ返した直近の発話の文を、新しい順に、`limit`件と経過時間の範囲内だけ返す。"""
        if app_name is None or limit == 0:
            return []
        now = self._clock()
        recent = list(self._recent_utterances.get(app_name, ()))[-limit:]
        return [
            text
            for returned_at, text in reversed(recent)
            if now - returned_at <= self.context_minutes * 60.0
        ]

    def _build_formatter_context(self, context_text: str, recent_texts: list[str]) -> str | None:
        """整形モデルへ渡す文脈の文を、直前の発話（古い順）、context_textの順に改行でつないで作る。

        整形へ複数のASR結果を渡す形式で`formatter_context`が1以上のときだけ作り、末尾の上限字数に切る。
        文脈が空なら`None`を返し、従来と同じプロンプトにする。
        """
        if self.formatter_context == 0 or self.formatter_input != "d":
            return None
        parts = [text for text in (*reversed(recent_texts), context_text) if text]
        context = "\n".join(parts)[-FORMATTER_CONTEXT_MAX_CHARS:]
        return context or None

    def _select_context_glossary(
        self,
        context_text: str,
        recent_texts: list[str],
        screen_glossary: list[GlossaryEntry],
    ) -> list[GlossaryEntry]:
        """文脈の文に現れた登録済みの語を、画面の語と重ならないよう上限まで選ぶ。

        `context_text`を先に、続けて直前の発話を新しい順に見て、新しい文脈の語ほど前に置く。
        語の見つけ方は画面の文字と同じ`select_screen_glossary`の規則に揃える。
        """
        selected: list[GlossaryEntry] = []
        for text in (context_text, *recent_texts):
            if not text:
                continue
            for entry in select_screen_glossary(text, self.glossary):
                if entry in screen_glossary or entry in selected:
                    continue
                selected.append(entry)
                if len(selected) >= CONTEXT_GLOSSARY_MAX_TERMS:
                    return selected
        return selected

    def _remember_utterance_text(self, app_name: str | None, text: str) -> None:
        """結果を返した発話の文を、次の発話の文脈に使うためアプリごとにメモリへ覚える。"""
        # 候補選びと整形の文脈の両方に使うため、どちらか大きい方の件数まで覚える。
        max_utterances = max(self.context_utterances, self.formatter_context)
        if app_name is None or max_utterances == 0 or not text:
            return
        recent = self._recent_utterances.setdefault(app_name, deque(maxlen=max_utterances))
        recent.append((self._clock(), text))

    def _replace_remembered_text(self, app_name: str | None, old_text: str, new_text: str) -> None:
        """Quick Fixで直した発話の文を、覚えている直前の発話の中で直した後の文に差し替える。

        誤った出力が次の発話の文脈に残ると、整形が同じ誤りを繰り返す（訂正74件の評価で、DeiTやBun通が
        次の言い直しにも出た）。直した後の文なら正しい用語の手がかりになる。
        """
        with self._state_lock:
            recent = self._recent_utterances.get(app_name) if app_name is not None else None
            if not recent:
                return
            for index in range(len(recent) - 1, -1, -1):
                returned_at, text = recent[index]
                if text == old_text:
                    recent[index] = (returned_at, new_text)
                    return

    def _request_prewarm(self, session: _Session | None = None) -> None:
        """最後のモデル使用から間が空いていれば、次の音声入力に備えて読み戻しを一つだけ積む。"""
        with self._state_lock:
            if not self.enable_prewarm or self._closing or (session is None and self._sessions):
                return
            now = self._clock()
            if now - self._last_model_use >= PREWARM_IDLE_S:
                # 復帰通知と録音開始が続いても、同じ読み戻しを重ねない。
                self._last_model_use = now
                self._jobs.put_prewarm(_PrewarmJob(session))

    def _enqueue_segment(self, message: dict) -> None:
        """区間をセッションへ登録し、ASR workerへ順次送る。"""
        session_id = message.get("session_id")
        session = self._session_for_message(session_id)
        if session is None:
            return
        seq = message.get("seq")
        wav_path = message.get("wav_path")
        if (
            isinstance(seq, bool)
            or not isinstance(seq, int)
            or seq < 0
            or not isinstance(wav_path, str)
            or not wav_path.strip()
        ):
            self._write_session_error(session, "segmentには0以上のseqとwav_pathが必要")
            return
        with self._state_lock:
            if session.cancelled or self._sessions.get(session_id) is not session:
                return
            if session.finish_at is not None:
                self._write_session_error(session, "finish後にsegmentを受け取った")
                return
            if seq in session.seen_seq:
                self._write_session_error(session, f"seqが重複している: {seq}")
                return
            session.seen_seq.add(seq)
            session.wav_paths[seq] = Path(wav_path)
            session.pending += 1
            session.asr_done_at = None
            # 同じ区間の未開始推測は不要なので取り除き、確定区間を優先して処理する。
            self._jobs.drop_speculation(session_id, seq)
            self._jobs.put(_SegmentJob(session, seq, Path(wav_path), received_at=time.perf_counter()))

    def _enqueue_speculation(self, message: dict) -> None:
        """開いている区間の推測認識要求を最新の1件だけ登録する。

        推測は遅延短縮のための補助処理であり、無効化時や完了・確定済みの区間に対する遅着要求は
        エラーを返さず静かに捨てる。
        """
        if not self.enable_speculation:
            return
        session_id = message.get("session_id")
        if not isinstance(session_id, str) or not session_id:
            return
        seq = message.get("seq")
        wav_path = message.get("wav_path")
        if (
            isinstance(seq, bool)
            or not isinstance(seq, int)
            or seq < 0
            or not isinstance(wav_path, str)
            or not wav_path.strip()
        ):
            logger.warning("不正なspeculate要求を無視しました: session=%s seq=%r", session_id, seq)
            return
        with self._state_lock:
            session = self._sessions.get(session_id)
            if (
                session is None
                or session.cancelled
                or session.finish_at is not None
                or seq in session.seen_seq
            ):
                return
            session.speculation_requested = True
            generation = session.speculation_generations.get(seq, 0) + 1
            session.speculation_generations[seq] = generation
            # 発話再開後の新しい推測が届いたら、同じ区間の古い完了済み推測と先読み整形は即座に捨てる。
            session.speculations.pop(seq, None)
            session.speculative_format = None
            self._jobs.put_speculation(_SpeculateJob(session, seq, Path(wav_path), generation))

    def _finish_session(self, message: dict) -> None:
        """終了時刻とmodeを保存し、全区間が終わった時点で結果作成を予約する。"""
        session_id = message.get("session_id")
        session = self._session_for_message(session_id)
        if session is None:
            return
        mode = message.get("mode")
        if not isinstance(mode, str) or mode not in {"formatted", "raw"}:
            self._write_session_error(session, "finishのmodeはformattedまたはraw")
            return
        should_finalize = False
        with self._state_lock:
            if session.cancelled or self._sessions.get(session_id) is not session:
                return
            if session.finish_at is not None:
                self._write_session_error(session, "finishを複数回受け取った")
                return
            if session.seen_seq != set(range(len(session.seen_seq))):
                self._write_session_error(session, "seqは0から始まる連番で指定する")
                return
            session.finish_at = time.perf_counter()
            session.mode = mode
            # 未開始の推測ジョブは確定済み要求より後に実行する意味がないため破棄する。
            # 既に走行中の推測は完了後に直後の確定segmentで再利用できるよう世代を維持する。
            self._jobs.drop_speculation(session_id)
            if session.pending == 0:
                session.finalizing = True
                should_finalize = True
        if should_finalize:
            self._jobs.put(_FinalizeJob(session))

    def _cancel_session(self, message: dict) -> None:
        """指定セッションを無効化し、進行中のASR結果や整形結果を破棄する。"""
        session_id = message.get("session_id")
        session = self._session_for_message(session_id)
        if session is None:
            return
        with self._state_lock:
            session.cancelled = True
            session.speculations.clear()
            session.speculative_format = None
            self._jobs.drop_speculation(session_id)
            if self._sessions.get(session_id) is session:
                del self._sessions[session_id]

    def _handle_correction(self, message: dict) -> None:
        """直前の出力の訂正の命令（correction_draft、correction_commit）を処理し、応答かerrorを返す。

        要求の不備や保存中の例外ではエンジンを止めず、`request_id`を付けたerrorを返す。
        """
        request_id = message.get("request_id")
        session_id = message.get("session_id")
        try:
            if not isinstance(request_id, str) or not request_id:
                raise ValueError("訂正の要求にはrequest_idが必要")
            last = self._last_utterance_for(session_id)
            corrected_text = message.get("corrected_text")
            if not isinstance(corrected_text, str) or not corrected_text.strip():
                raise ValueError("直した文（corrected_text）が空")
            if message["type"] == "correction_draft":
                with self._state_lock:
                    known_surfaces = [entry.surface for entry in self.glossary]
                event = {
                    "type": "correction_draft",
                    "request_id": request_id,
                    "session_id": last.session_id,
                    "suggestions": suggest_glossary_additions(last.text, corrected_text, known_surfaces),
                }
            else:
                additions = parse_glossary_additions(message.get("glossary_additions", []))
                # 置き換えの結果はアプリが任意で付ける。形が違えば記録しない。
                replacement = message.get("replacement")
                event = self._commit_correction(
                    request_id, last, corrected_text, additions,
                    replacement if isinstance(replacement, dict) else None,
                )
                self._replace_remembered_text(last.app_name, last.text, corrected_text)
        except Exception as error:
            if not isinstance(error, ValueError):
                logger.exception("訂正の命令を処理できませんでした")
            event = {"type": "error", "message": str(error)}
            if isinstance(request_id, str):
                event["request_id"] = request_id
            if isinstance(session_id, str):
                event["session_id"] = session_id
        self._write_event(event)

    def _last_utterance_for(self, session_id: object) -> _LastUtterance:
        """訂正の対象が直前の発話であることを確かめて返す。違う場合は理由を書いたValueErrorを出す。"""
        with self._state_lock:
            last = self._last_utterance
        if last is None:
            raise ValueError("訂正できる直前の発話が無い")
        if session_id != last.session_id:
            raise ValueError(f"session_idが直前の発話（{last.session_id}）と違う: {session_id!r}")
        return last

    def _commit_correction(
        self,
        request_id: str,
        last: _LastUtterance,
        corrected_text: str,
        additions: list[dict],
        replacement: dict | None = None,
    ) -> dict:
        """訂正の記録・音声・辞書への追記を保存し、辞書に足した語があれば読み直して応答を返す。

        音声は保存できなければnullにして記録は残す。記録は最後に書き、記録があれば辞書にも足してあるようにする。
        """
        if self.user_data_dir is None:
            raise ValueError("訂正の保存先が設定されていない")
        timestamp = datetime.now().astimezone()
        record_path = self.user_data_dir / CORRECTIONS_FILE_NAME
        with self._corrections_lock:
            prepare_private_dir(self.user_data_dir)
            audio_path: Path | None = self.user_data_dir / CORRECTIONS_AUDIO_DIR_NAME / correction_audio_name(
                timestamp, last.session_id
            )
            try:
                prepare_private_dir(audio_path.parent)
                concatenate_wavs(last.wav_paths, audio_path)
            except (OSError, ValueError, EOFError):
                logger.warning("訂正の音声を保存できませんでした: session=%s", last.session_id, exc_info=True)
                audio_path = None
            if additions:
                append_private_jsonl(self.user_data_dir / USER_GLOSSARY_FILE_NAME, additions)
            with self._state_lock:
                glossary_files = list(self.glossary_files)
            append_private_jsonl(
                record_path,
                [
                    build_correction_record(
                        timestamp=timestamp,
                        session_id=last.session_id,
                        audio_path=(
                            audio_path.relative_to(self.user_data_dir).as_posix() if audio_path else None
                        ),
                        asr_primary=last.raw_text,
                        asr_primary_first_pass=last.first_pass_text,
                        asr_aux=last.aux_text,
                        candidates=last.candidates,
                        screen_text=last.screen_text,
                        model_output=last.text,
                        user_corrected=corrected_text,
                        format_ok=last.format_ok,
                        added_to_glossary=additions,
                        app_name=last.app_name,
                        formatter=self.formatter_name,
                        glossary_files=glossary_files,
                        replacement=replacement,
                    )
                ],
            )
            reloaded = bool(additions) and self._reload_glossary([item["surface"] for item in additions])
        return {
            "type": "correction_saved",
            "request_id": request_id,
            "session_id": last.session_id,
            "record_path": str(record_path),
            "audio_path": str(audio_path) if audio_path else None,
            "glossary_added": additions,
            "glossary_reloaded": reloaded,
        }

    def _reload_glossary(self, added_surfaces: list[str]) -> bool:
        """起動時と同じ方法で辞書を読み直し、辞書から作る状態をまとめて差し替える。失敗したら古い辞書のまま続ける。

        索引の作成はロックの外で行い、差し替えだけをロックの下で行う。処理中の発話は開始時の辞書のまま終わる。
        """
        if self.glossary_loader is None:
            logger.warning("辞書を読み直す設定が無いため、追加した語は次の起動から使います")
            return False
        try:
            glossary, glossary_files = self.glossary_loader()
            # 選び方の規則（あいまい照合、しきい値）は起動時の索引から引き継ぐ。
            glossary_index = GlossaryIndex(
                glossary,
                fuzzy_alt_readings=self.glossary_index.fuzzy_alt_readings,
                min_score=self.glossary_index.min_score,
            )
            exact_term_index = ExactTermIndex(self._exact_terms, glossary)
        except Exception:
            logger.exception("辞書を読み直せないため、古い辞書のまま続けます")
            return False
        missing = set(added_surfaces) - {entry.surface for entry in glossary}
        if missing:
            logger.warning(
                "読み直した辞書に追加した語がありません（辞書ファイルの一覧か除外の設定を確認）: %s",
                sorted(missing),
            )
        with self._state_lock:
            self.glossary = glossary
            self.glossary_index = glossary_index
            self._exact_term_index = exact_term_index
            self.glossary_files = [Path(path) for path in glossary_files]
        return True

    def _session_for_message(self, session_id: object) -> _Session | None:
        """session_idを確認し、現在処理中のセッションを返す。"""
        if not isinstance(session_id, str) or not session_id:
            self._write_event({"type": "error", "message": "要求にsession_idが必要"})
            return None
        with self._state_lock:
            session = self._sessions.get(session_id)
        if session is None:
            self._write_event(
                {"type": "error", "session_id": session_id, "message": "startされていないsession_id"}
            )
        return session

    def _work(self) -> None:
        """通常区間を優先して認識し、空き時間に推測認識を進め、完了結果を排他して出力する。"""
        while True:
            job = self._jobs.get()
            try:
                if job is None:
                    return
                if isinstance(job, _FinalizeJob):
                    self._finalize_session(job.session)
                    continue
                if isinstance(job, _SpeculateJob):
                    self._transcribe_speculation(job)
                    continue
                if isinstance(job, _PrewarmJob):
                    self._prewarm(job)
                    continue
                self._transcribe_segment(job)
            finally:
                if job is not None:
                    with self._state_lock:
                        self._last_model_use = self._clock()
                self._jobs.task_done()

    def _prewarm(self, job: _PrewarmJob) -> None:
        """二つのASRを同時に読み戻し、整形器も読み戻す。

        並行にできる構成では、ASRの読み戻し中に音声が届いても整形器の読み戻しを進めておく。
        できない構成では、ASRの後に音声の処理が待っていなければ整形器を読み戻す。
        """
        session = job.session
        if not self._can_prewarm(session):
            return
        timings = session.prewarm_timings if session is not None else {}
        started_at = time.perf_counter()
        # 無音を使う。補助ASRと整形器は通常の認識と同じスレッド上で直列に動かす。直前と同じ音声では主ASRが
        # 前回のEncoderの結果を使い回し、モデルを動かさないので、聞こえない大きさの1標本の位置を毎回ずらす。
        audio = np.zeros(16000, dtype=np.float32)
        audio[self._prewarm_count % len(audio)] = 1e-4
        self._prewarm_count += 1
        parallel = self.parallel_formatter_prewarm and self.formatter_kind == "model"
        if parallel:
            self._wait_formatter_prewarm()
            self._formatter_prewarm_thread = threading.Thread(
                target=self._prewarm_formatter, args=(timings,), name="voiceime-formatter-prewarm", daemon=True
            )
            self._formatter_prewarm_thread.start()
        with redirect_stdout(sys.stderr):
            try:
                with _measure(timings, "asr_preload"):
                    for target in (self.transcriber, self.aux_transcriber):
                        preload = getattr(target, "preload", None)
                        if callable(preload):
                            preload()
            except Exception:
                logger.warning("ASRの重みの先読みに失敗しました", exc_info=True)
            try:
                if self.aux_transcriber is None:
                    with _measure(timings, "asr_first_pass"):
                        self.transcriber.transcribe(audio, None)
                else:
                    self._run_with_aux(
                        lambda: self.transcriber.transcribe(audio, None), audio, timings
                    )
            except Exception:
                logger.warning("主ASRの読み戻しに失敗しました", exc_info=True)

            if self.formatter_kind == "model" and not parallel and self._can_prewarm(session):
                self._prewarm_formatter(timings)
        if session is None:
            logger.info("復帰後のモデル読み戻しにかかった時間 %.3f秒", time.perf_counter() - started_at)

    def _prewarm_formatter(self, timings: dict[str, float]) -> None:
        """整形モデルの重みをファイルから読み直し、短い文を1回整形する。失敗しても音声の処理は続ける。"""
        try:
            with _measure(timings, "format_model"):
                reload_weights = getattr(self.formatter, "reload_weights", None)
                if callable(reload_weights):
                    reload_weights()
                self.formatter.format("音声入力", [])
        except Exception:
            logger.warning("整形モデルの読み戻しに失敗しました", exc_info=True)

    def _wait_formatter_prewarm(self) -> None:
        """並行に走る整形モデルの読み戻しが終わるまで待つ。整形モデルを2つのスレッドから同時に使わないため。"""
        if self._formatter_prewarm_thread is not None:
            self._formatter_prewarm_thread.join()
            self._formatter_prewarm_thread = None

    def _can_prewarm(self, session: _Session | None) -> bool:
        """次の読み戻しより音声の処理を優先し、既に終了・取消された録音では追加の推論を始めない。"""
        with self._state_lock:
            if self._closing or self._jobs.has_waiting():
                return False
            return session is None or (not session.cancelled and session.finish_at is None)

    def _transcribe_speculation(self, job: _SpeculateJob) -> None:
        """推測用WAVを先に認識し、確定前の最新世代であれば再利用候補として保存する。"""
        session = job.session
        with self._state_lock:
            if (
                session.cancelled
                or self._sessions.get(session.session_id) is not session
                or session.finish_at is not None
                or job.seq in session.seen_seq
                or session.speculation_generations.get(job.seq) != job.generation
            ):
                return
        started_at = time.perf_counter()
        try:
            timings: dict[str, float] = {}
            with _measure(timings, "audio_load"):
                audio = self.audio_loader(job.wav_path)
            with redirect_stdout(sys.stderr):
                transcription, selection_text, first_text, aux_text = self._transcribe_with_hints(
                    audio, session.glossary, session.priority_glossary, timings=timings
                )
            if not isinstance(transcription.text, str):
                raise TypeError("ASRの結果textは文字列ではない")
        except Exception:
            # 推測認識の失敗はセッションを止めず、確定区間の通常認識で処理させる。
            logger.warning(
                "推測認識に失敗したため結果を破棄します: session=%s seq=%d",
                session.session_id,
                job.seq,
                exc_info=True,
            )
            return
        finished_at = time.perf_counter()
        format_snapshot: (
            tuple[
                tuple[int, ...],
                str,
                str,
                FormatterInput | None,
                list[GlossaryEntry],
                tuple[GlossaryEntry, ...],
                GlossaryIndex,
            ]
            | None
        ) = None
        with self._state_lock:
            # 走行中に確定segmentが到着しても未実行なら（job.seq not in session.texts）、
            # 直後の_transcribe_segmentで再利用できるよう結果を保存する。
            if (
                session.cancelled
                or self._sessions.get(session.session_id) is not session
                or job.seq in session.texts
                or session.speculation_generations.get(job.seq) != job.generation
            ):
                return
            session.speculations[job.seq] = _SpeculationResult(
                audio=audio,
                transcription=transcription,
                selection_text=selection_text,
                first_text=first_text,
                aux_text=aux_text,
                timings=timings,
                started_at=started_at,
                finished_at=finished_at,
            )
            session.speculative_format = None
            aux_missing = self.aux_transcriber is not None and aux_text is None
            if (
                self.formatter_kind == "model"
                and not self._closing
                and session.finish_at is None
                and job.seq not in session.seen_seq
                and not self._jobs.has_waiting()
                and not aux_missing
                and all(seq in session.texts for seq in range(job.seq))
            ):
                texts = {seq: session.texts[seq] for seq in range(job.seq)}
                texts[job.seq] = transcription.text
                selection_texts = {
                    seq: session.selection_texts[seq]
                    for seq in range(job.seq)
                    if seq in session.selection_texts
                }
                if selection_text is not None:
                    selection_texts[job.seq] = selection_text
                first_texts = {
                    seq: session.first_texts[seq]
                    for seq in range(job.seq)
                    if seq in session.first_texts
                }
                if first_text is not None:
                    first_texts[job.seq] = first_text
                aux_texts = {
                    seq: session.aux_texts[seq]
                    for seq in range(job.seq)
                    if seq in session.aux_texts
                }
                if aux_text is not None:
                    aux_texts[job.seq] = aux_text
                ordered_seqs, raw_text, glossary_selection_text, formatter_input = (
                    self._assemble_format_inputs(
                        texts, selection_texts, first_texts, aux_texts, session.formatter_context
                    )
                )
                if any(char.isalnum() for char in raw_text):
                    format_snapshot = (
                        tuple(ordered_seqs),
                        raw_text,
                        glossary_selection_text,
                        formatter_input,
                        session.glossary,
                        (*session.priority_glossary, *session.dynamic_screen_glossary),
                        self.glossary_index,
                    )
        if format_snapshot is not None:
            self._speculate_format(job, *format_snapshot)

    def _speculate_format(
        self,
        job: _SpeculateJob,
        ordered_seqs: tuple[int, ...],
        raw_text: str,
        glossary_selection_text: str,
        formatter_input: FormatterInput | None,
        glossary: list[GlossaryEntry],
        screen_glossary: tuple[GlossaryEntry, ...],
        glossary_index: GlossaryIndex,
    ) -> None:
        """先読みASRの結果に対して整形モデルを先に走らせ、確定時の入力が一致すれば再利用できるよう保存する。"""
        session = job.session
        format_timings: dict[str, float] = {}
        selected_candidates: list[GlossaryEntry] = []
        started_at = time.perf_counter()
        formatted_text, format_ok = self._format_text(
            raw_text,
            glossary,
            "formatted",
            list(screen_glossary),
            selection_text=glossary_selection_text,
            formatter_input=formatter_input,
            timings=format_timings,
            selected_out=selected_candidates,
        )
        finished_at = time.perf_counter()
        with self._state_lock:
            if (
                session.cancelled
                or self._sessions.get(session.session_id) is not session
                or session.finalizing
                or session.speculation_generations.get(job.seq) != job.generation
                or self.glossary_index is not glossary_index
            ):
                return
            session.speculative_format = _SpeculativeFormatResult(
                ordered_seqs=ordered_seqs,
                raw_text=raw_text,
                glossary_selection_text=glossary_selection_text,
                formatter_input=formatter_input,
                screen_glossary=screen_glossary,
                glossary_index=glossary_index,
                formatted_text=formatted_text,
                format_ok=format_ok,
                selected_candidates=tuple(selected_candidates),
                timings=format_timings,
                started_at=started_at,
                finished_at=finished_at,
            )

    def _transcribe_segment(self, job: _SegmentJob) -> None:
        """WAV区間を読み取って認識し、seqに対応するpartialと結果を記録する。"""
        session = job.session
        with self._state_lock:
            if session.cancelled or self._sessions.get(session.session_id) is not session:
                session.pending -= 1
                return
            speculation = session.speculations.pop(job.seq, None)
        reused_speculation = False
        speculation_saved_s = 0.0
        try:
            timings: dict[str, float] = {}
            with _measure(timings, "audio_load"):
                audio = self.audio_loader(job.wav_path)
            # 補助ASRが推測時だけ失敗した結果は再利用しない（確定時に補助ASRをやり直し、推測の有無で文が変わらないようにする）。
            aux_missing = self.aux_transcriber is not None and speculation is not None and speculation.aux_text is None
            if speculation is not None and not aux_missing and _audio_samples_match(speculation.audio, audio):
                # 認識器へ渡す音声配列が推測時と完全一致したため、同じ認識をやり直さず再利用する。
                transcription = speculation.transcription
                selection_text = speculation.selection_text
                first_text = speculation.first_text
                aux_text = speculation.aux_text
                for stage, elapsed in speculation.timings.items():
                    if stage != "audio_load":
                        timings[stage] = timings.get(stage, 0.0) + elapsed
                reused_speculation = True
                # 推測開始から確定区間到着（または推測完了）までの前倒し秒数を見込み節約時間とする。
                speculation_saved_s = max(
                    0.0, min(speculation.finished_at, job.received_at) - speculation.started_at
                )
            else:
                with redirect_stdout(sys.stderr):
                    transcription, selection_text, first_text, aux_text = self._transcribe_with_hints(
                        audio, session.glossary, session.priority_glossary, timings=timings
                    )
                if not isinstance(transcription.text, str):
                    raise TypeError("ASRの結果textは文字列ではない")
        except Exception as error:
            logger.exception("区間認識に失敗しました: session=%s seq=%d", session.session_id, job.seq)
            with self._state_lock:
                session.pending -= 1
                if not session.cancelled and self._sessions.get(session.session_id) is session:
                    session.cancelled = True
                    session.speculations.clear()
                    session.speculative_format = None
                    self._jobs.drop_speculation(session.session_id)
                    del self._sessions[session.session_id]
                    self._write_event(
                        {"type": "error", "session_id": session.session_id, "message": str(error)}
                    )
            return

        should_finalize = False
        with self._state_lock:
            session.pending -= 1
            if session.cancelled or self._sessions.get(session.session_id) is not session:
                return
            session.texts[job.seq] = transcription.text
            if selection_text is not None:
                session.selection_texts[job.seq] = selection_text
            if first_text is not None:
                session.first_texts[job.seq] = first_text
            if aux_text is not None:
                session.aux_texts[job.seq] = aux_text
            if reused_speculation:
                session.speculation_reused = True
                session.speculation_saved_s += speculation_saved_s
            if session.pending == 0:
                session.asr_done_at = time.perf_counter()
                if session.finish_at is not None:
                    session.last_segment_timings = timings
            for stage, elapsed in timings.items():
                session.segment_timing_totals[stage] = (
                    session.segment_timing_totals.get(stage, 0.0) + elapsed
                )
            self._write_event(
                {"type": "partial", "session_id": session.session_id, "seq": job.seq, "text": transcription.text}
            )
            if session.finish_at is not None and session.pending == 0 and not session.finalizing:
                session.finalizing = True
                should_finalize = True
        if should_finalize:
            self._finalize_session(session)

    def _finalize_session(self, session: _Session) -> None:
        """seq順に結合して整形・検査し、resultの出力後に音声と履歴を保存する。"""
        with self._state_lock:
            if session.cancelled or self._sessions.get(session.session_id) is not session:
                return
            if session.finish_at is None or session.pending:
                return
            finish_at = session.finish_at
            finalize_timings: dict[str, float] = {}
            with _measure(finalize_timings, "segment_join"):
                ordered_seqs, raw_text, glossary_selection_text, formatter_input = (
                    self._assemble_format_inputs(
                        session.texts,
                        session.selection_texts,
                        session.first_texts,
                        session.aux_texts,
                        session.formatter_context,
                    )
                )
            asr_done_at = session.asr_done_at or time.perf_counter()
            screen_glossary = (*session.priority_glossary, *session.dynamic_screen_glossary)
            spec_format = session.speculative_format
            session.speculative_format = None
            glossary_index = self.glossary_index

        # 整形に渡した候補語。整形を呼ばなかった場合は空のまま、直前の発話の記録に使う。
        selected_candidates: list[GlossaryEntry] = []
        speculation_format_reused = False
        speculation_format_saved_s = 0.0
        # 先読み整形を使えなかった理由（入力のどれが違ったか）。整形の先読みの当たり率を上げる手がかりとして履歴に残す。
        speculation_format_miss: str | None = None
        # 整形モデルへ実際に渡した文脈の文。整形モデルを呼ばなかった場合と文脈が無い場合はNoneのまま、履歴に残す。
        formatter_context_used: str | None = None
        if session.mode == "raw" or self.formatter_kind == "none":
            formatted_text, format_ok = raw_text, True
            format_latency = 0.0
        elif not any(char.isalnum() for char in raw_text):
            # ASRが文字を返さなかった（無音や雑音だけの）ときは整形を呼ばない。
            # 空の入力を渡すと、整形モデルが学習データにあった文を作って返すため。
            formatted_text, format_ok = "", True
            format_latency = 0.0
        elif (
            self.formatter_kind == "model"
            and spec_format is not None
            and spec_format.ordered_seqs == tuple(ordered_seqs)
            and spec_format.raw_text == raw_text
            and spec_format.glossary_selection_text == glossary_selection_text
            and spec_format.formatter_input == formatter_input
            and spec_format.screen_glossary == screen_glossary
            and spec_format.glossary_index is glossary_index
        ):
            formatted_text = spec_format.formatted_text
            format_ok = spec_format.format_ok
            selected_candidates.extend(spec_format.selected_candidates)
            for stage, elapsed in spec_format.timings.items():
                finalize_timings[stage] = finalize_timings.get(stage, 0.0) + elapsed
            format_latency = 0.0
            speculation_format_reused = True
            if formatter_input is not None:
                formatter_context_used = formatter_input.context
            # 先読み整形の開始からfinish到着（または整形完了）までの前倒し秒数を見込み節約時間とする。
            speculation_format_saved_s = max(
                0.0, min(spec_format.finished_at, finish_at) - spec_format.started_at
            )
        else:
            if self.formatter_kind == "model" and session.speculation_requested:
                speculation_format_miss = _speculative_format_mismatch(
                    spec_format,
                    ordered_seqs=tuple(ordered_seqs),
                    raw_text=raw_text,
                    glossary_selection_text=glossary_selection_text,
                    formatter_input=formatter_input,
                    screen_glossary=screen_glossary,
                    glossary_index=glossary_index,
                )
            if self.formatter_kind == "model" and formatter_input is not None:
                formatter_context_used = formatter_input.context
            format_started = time.perf_counter()
            formatted_text, format_ok = self._format_text(
                raw_text,
                session.glossary,
                session.mode or "formatted",
                list(screen_glossary),
                selection_text=glossary_selection_text,
                formatter_input=formatter_input,
                timings=finalize_timings,
                selected_out=selected_candidates,
            )
            format_latency = time.perf_counter() - format_started
        asr_latency = max(0.0, asr_done_at - finish_at)
        timestamp = datetime.now().astimezone()

        with self._state_lock:
            if session.cancelled or self._sessions.get(session.session_id) is not session:
                return
            timings_payload: dict[str, float | bool] = {
                f"{prefix}.{stage}": elapsed
                for prefix, stages in (
                    ("last_segment", session.last_segment_timings),
                    ("all_segments", session.segment_timing_totals),
                    ("finalize", finalize_timings),
                )
                for stage, elapsed in stages.items()
            }
            for stage, elapsed in dict(session.prewarm_timings).items():
                timings_payload[f"prewarm.{stage}"] = elapsed
            if session.speculation_requested:
                timings_payload["finalize.speculation_reused"] = session.speculation_reused
                timings_payload["finalize.speculation_saved_s"] = session.speculation_saved_s
                timings_payload["finalize.speculation_format_reused"] = speculation_format_reused
                timings_payload["finalize.speculation_format_saved_s"] = speculation_format_saved_s
            event = {
                "type": "result",
                "session_id": session.session_id,
                "raw_text": raw_text,
                "text": formatted_text,
                "format_ok": format_ok,
                "asr_latency_s": asr_latency,
                "format_latency_s": format_latency,
                "total_latency_s": max(0.0, time.perf_counter() - finish_at),
                "timings": timings_payload,
            }
            last_utterance = _LastUtterance(
                session_id=session.session_id,
                raw_text=raw_text,
                # 1回目の文が無い区間（再認識しなかった区間）は、最終の文が1回目の文と同じ。
                first_pass_text="".join(
                    session.first_texts.get(seq, session.texts[seq]) for seq in ordered_seqs
                ),
                aux_text=(
                    "".join(session.aux_texts.get(seq, "") for seq in ordered_seqs)
                    if session.aux_texts
                    else None
                ),
                candidates=tuple(entry.surface for entry in selected_candidates),
                text=formatted_text,
                format_ok=format_ok,
                app_name=session.app_name,
                screen_text=session.screen_text,
                wav_paths=tuple(session.wav_paths[seq] for seq in sorted(session.wav_paths)),
            )
            self._last_utterance = last_utterance
            self._remember_utterance_text(session.app_name, formatted_text)
            self._write_event(event)
            del self._sessions[session.session_id]

        audio_path = self._save_utterance_audio(timestamp, last_utterance)
        try:
            self._append_history(
                {
                    "raw_text": raw_text,
                    "text": formatted_text,
                    "format_ok": format_ok,
                    "asr_latency_s": event["asr_latency_s"],
                    "format_latency_s": event["format_latency_s"],
                    "total_latency_s": event["total_latency_s"],
                    "timings": event["timings"],
                    "app_name": session.app_name,
                    "timestamp": timestamp.isoformat(timespec="seconds"),
                    "session_id": session.session_id,
                    "audio_path": audio_path,
                    "asr_primary_first_pass": last_utterance.first_pass_text,
                    "asr_aux": last_utterance.aux_text,
                    "candidates": list(last_utterance.candidates),
                    "context_terms": [entry.surface for entry in session.context_glossary],
                    "speculation_format_miss": speculation_format_miss,
                    "formatter_context": formatter_context_used,
                }
            )
        except OSError:
            # resultを送った後なので、履歴の書き込み失敗はstderrへ記録して次の発話を続ける。
            logger.exception("履歴を書けません: %s", self.history_path)

    def _save_utterance_audio(self, timestamp: datetime, utterance: _LastUtterance) -> str | None:
        """音声保存でresultの返却を遅らせないため、送信後に区間WAVを結合して履歴用の相対パスを返す。"""
        if self.utterance_audio_dir is None:
            return None
        audio_file = self.utterance_audio_dir / correction_audio_name(timestamp, utterance.session_id)
        try:
            prepare_private_dir(audio_file.parent)
            concatenate_wavs(utterance.wav_paths, audio_file)
            user_data_dir = self.user_data_dir or Path("data/user")
            return Path(os.path.relpath(audio_file, user_data_dir)).as_posix()
        except Exception:
            logger.warning("発話の音声を保存できませんでした: session=%s", utterance.session_id, exc_info=True)
            return None

    def _assemble_format_inputs(
        self,
        texts: dict[int, str],
        selection_texts: dict[int, str],
        first_texts: dict[int, str],
        aux_texts: dict[int, str],
        formatter_context: str | None = None,
    ) -> tuple[list[int], str, str, FormatterInput | None]:
        """区間ごとの認識結果から、seq順の結合文・用語選択用テキスト・整形入力を組み立てる。

        整形へ複数のASR結果を渡す形式のときだけ、学習時と同じ3つの欄（1回目、区間ごとの採否後、
        補助ASR）を作る。補助ASRが失敗した区間は空として扱う。`formatter_context`は文脈の欄に入れる。
        """
        ordered_seqs = sorted(texts)
        raw_text = "".join(texts[seq] for seq in ordered_seqs)
        glossary_selection_text = (
            "\n".join(selection_texts.get(seq, texts[seq]) for seq in ordered_seqs)
            if selection_texts
            else raw_text
        )
        if self.formatter_input != "d" or not first_texts:
            formatter_input = None
        else:
            aux_text = "".join(aux_texts.get(seq, "") for seq in ordered_seqs)
            formatter_input = FormatterInput(
                first_pass="".join(first_texts.get(seq, texts[seq]) for seq in ordered_seqs),
                combined_text=raw_text,
                qwen_hypothesis=aux_text or None,
                context=formatter_context,
            )
        return ordered_seqs, raw_text, glossary_selection_text, formatter_input

    def _format_text(
        self,
        raw_text: str,
        glossary: list[GlossaryEntry],
        mode: str,
        screen_glossary: list[GlossaryEntry] | None = None,
        selection_text: str | None = None,
        formatter_input: FormatterInput | None = None,
        *,
        timings: dict[str, float],
        selected_out: list[GlossaryEntry] | None = None,
    ) -> tuple[str, bool]:
        """raw modeまたは無効な整形結果を原文へ戻し、有効な文にだけ確定置換を行う。

        `selected_out`を渡すと、整形モデルへ渡した候補語をその順で書き足す（直前の発話の記録に使う）。
        """
        if mode == "raw" or self.formatter_kind == "none":
            return raw_text, True
        try:
            alias_entries: dict[str, GlossaryEntry] = {}

            def replace_aliases(text: str) -> str:
                """整形に渡す文を置換し、一致した用語を一覧の先頭に置けるよう集める。"""
                replaced, matches = self.glossary_index.replace_aliases(text)
                for entry in matches:
                    alias_entries.setdefault(entry.surface, entry)
                return replaced

            with _measure(timings, "format_input_prepare"):
                format_text = replace_aliases(raw_text)
            with redirect_stdout(sys.stderr):
                if self.formatter_kind == "rules":
                    with _measure(timings, "format_rules"):
                        candidate = format_with_rules(format_text, glossary)
                else:
                    asr_texts = [format_text]
                    with _measure(timings, "format_input_prepare"):
                        if formatter_input is not None:
                            fields = {}
                            for name in ("first_pass", "combined_text", "qwen_hypothesis", "second_pass"):
                                text = getattr(formatter_input, name)
                                if text is not None:
                                    fields[name] = format_text if text == raw_text else replace_aliases(text)
                            formatter_input = replace(formatter_input, **fields)
                            asr_texts = list(fields.values())
                        selection_text = (
                            format_text if selection_text is None or selection_text == raw_text
                            else replace_aliases(selection_text)
                        )
                    with _measure(timings, "format_glossary_selection"):
                        selected = select_glossary_with_priority(
                            selection_text,
                            glossary,
                            screen_glossary or [],
                            self.formatter_max_glossary,
                            selection_index=self.glossary_index,
                            alias_entries=[
                                *alias_entries.values(),
                                *self._exact_term_index.select(selection_text),
                            ],
                        )
                    if selected_out is not None:
                        selected_out.extend(selected)
                    with _measure(timings, "format_model"):
                        self._wait_formatter_prewarm()
                        result = self.formatter.format(
                            format_text if formatter_input is None else formatter_input, selected
                        )
                    if getattr(result, "finish_reason", None) == "repetition":
                        logger.warning(
                            "整形出力の生成を繰り返しで打ち切り、認識結果を使います"
                        )
                        return raw_text, False
                    candidate = result.text if hasattr(result, "text") else result
                    candidate = restore_recognized_terms(candidate, selected, asr_texts)
            with _measure(timings, "format_confirmed_replacements"):
                candidate = apply_confirmed_replacements(candidate, glossary)
            with _measure(timings, "format_output_check"):
                valid = isinstance(candidate, str) and is_valid_output(format_text, candidate)
            if not valid:
                logger.warning("整形出力を検査で拒否し、認識結果を使います")
                return raw_text, False
            return candidate, True
        except Exception:
            logger.exception("整形に失敗し、認識結果を使います")
            return raw_text, False

    def _run_with_aux(
        self,
        primary_fn: Callable[[], Transcription],
        audio: np.ndarray,
        timings: dict[str, float],
        speculative_hint_fn: Callable[[Transcription], list[Term] | None] | None = None,
        speculative_second_out: list[tuple[list[Term], Transcription, float]] | None = None,
    ) -> tuple[Transcription, str | None]:
        """主ASRと補助ASRをスレッドで同時実行し、補助ASRの失敗時は警告のみ出して続行する。

        `speculative_hint_fn`が渡された場合、主ASRの1回目完了後に補助ASRの完了を待たず
        同じ子スレッド内でヒント付き2回目認識を先行実行する。
        """
        assert self.aux_transcriber is not None
        primary_box: dict[str, object] = {}
        primary_done = threading.Event()

        def run_primary() -> None:
            """主ASRの1回目と、可能なら先行2回目認識を子スレッド内で実行する。"""
            try:
                with _measure(timings, "asr_first_pass"):
                    first = primary_fn()
                primary_box["result"] = first
            except BaseException as error:
                primary_box["error"] = error
                return
            finally:
                primary_done.set()

            if speculative_hint_fn is None:
                return
            try:
                spec_hints = speculative_hint_fn(first)
                if spec_hints:
                    started = time.perf_counter()
                    second = self.transcriber.transcribe(audio, spec_hints)
                    primary_box["spec_second"] = (spec_hints, second, time.perf_counter() - started)
            except Exception:
                logger.warning("先行2回目ASRに失敗したため通常処理へ戻します", exc_info=True)

        def draft_provider() -> str | None:
            """主ASRが完了していれば書き起こし文を返し、未完了ならNoneを返す。"""
            if not primary_done.is_set():
                return None
            result = primary_box.get("result")
            text = getattr(result, "text", None)
            return text if isinstance(text, str) else ""

        parallel_started = time.perf_counter()
        thread = threading.Thread(target=run_primary, name="voiceime-primary-asr")
        thread.start()
        aux_text: str | None = None
        try:
            # speech.cppの主ASRは別プロセスI/O待ちのため子スレッドで動かし、
            # MLXの補助ASRは整形器と同じworkerスレッド上で実行する。
            transcribe_with_draft = getattr(self.aux_transcriber, "transcribe_with_draft", None)
            with _measure(timings, "asr_aux"):
                if callable(transcribe_with_draft):
                    aux_result = transcribe_with_draft(audio, None, draft_provider=draft_provider)
                else:
                    aux_result = self.aux_transcriber.transcribe(audio, None)
            if not isinstance(aux_result.text, str):
                raise TypeError("補助ASRの結果textは文字列ではない")
            aux_text = aux_result.text
        except Exception:
            logger.warning(
                "補助ASRの認識に失敗したため補助なしで続けます",
                exc_info=True,
            )
        finally:
            thread.join()
            timings["asr_parallel"] = time.perf_counter() - parallel_started

        if "error" in primary_box:
            raise primary_box["error"]  # type: ignore[misc]
        spec_second = primary_box.get("spec_second")
        if speculative_second_out is not None and spec_second is not None:
            speculative_second_out.append(spec_second)  # type: ignore[arg-type]
        return primary_box["result"], aux_text  # type: ignore[return-value]

    def _transcribe_with_hints(
        self,
        audio: np.ndarray,
        glossary: list[GlossaryEntry],
        screen_glossary: list[GlossaryEntry] | None = None,
        *,
        timings: dict[str, float],
    ) -> tuple[Transcription, str | None, str | None, str | None]:
        """none、static、two-passの選択に従い、区間を0回または1回だけ追加認識する。

        返り値は、最終の認識結果、用語選択に使う合併文字列、ヒント無しの1回目の文、補助ASRの文。
        後ろの3つは、該当する処理をしなかった場合はNone。
        """
        mode = self.asr_hint_mode if self.asr_accepts_glossary else "none"
        hints = None
        if mode == "static":
            with _measure(timings, "asr_glossary_selection"):
                hints = asr_hints(glossary, self.asr_hint_format)
        spec_second_box: list[tuple[list[Term], Transcription, float]] = []
        if self.aux_transcriber is None:
            with _measure(timings, "asr_first_pass"):
                first_pass = self.transcriber.transcribe(audio, hints)
            aux_text = None
        else:
            spec_hint_fn = (
                (
                    lambda first: _select_two_pass_hints(
                        first.text,
                        first.text,
                        glossary,
                        self.asr_hint_format,
                        screen_glossary,
                        self.two_pass_policy,
                        self.glossary_index,
                    )[0]
                )
                if mode == "two-pass"
                else None
            )
            first_pass, aux_text = self._run_with_aux(
                lambda: self.transcriber.transcribe(audio, hints),
                audio,
                timings,
                speculative_hint_fn=spec_hint_fn,
                speculative_second_out=spec_second_box,
            )
        if mode != "two-pass":
            if self.aux_transcriber is not None and not isinstance(first_pass.text, str):
                raise TypeError("ASRの結果textは文字列ではない")
            selection_text = None
            if aux_text and aux_text.strip():
                with _measure(timings, "selection_text_merge"):
                    selection_text = _merge_selection_text(first_pass.text, aux_text)
            return first_pass, selection_text, None, aux_text
        result = transcribe_two_pass(
            self.transcriber,
            audio,
            glossary,
            self.asr_hint_format,
            screen_glossary,
            two_pass_policy=self.two_pass_policy,
            selection_index=self.glossary_index,
            aux_text=aux_text,
            first_pass=first_pass,
            timings=timings,
            speculative_second_pass=spec_second_box[0] if spec_second_box else None,
        )
        selection_text = None
        if aux_text and aux_text.strip():
            selection_text = result.selection_text
        else:
            with _measure(timings, "formatter_selection_text"):
                if self.glossary_index.replace_aliases(first_pass.text)[1]:
                    # 補助仮説がなくても、1回目だけに現れた別名を整形の用語選択へ引き継ぐ。
                    selection_text = _merge_selection_text(first_pass.text, result.final.text)
        return result.final, selection_text, first_pass.text, aux_text

    def _asr_hints(self, glossary: list[GlossaryEntry]) -> list[Term] | None:
        """用語のsurfaceと最初のreadingを最大16語・240文字までASRへ渡す。"""
        return asr_hints(glossary, self.asr_hint_format)

    def _append_history(self, row: dict) -> None:
        """JSONL履歴を0600のまま追記する。"""
        with self._history_lock:
            append_private_jsonl(self.history_path, [row])

    def _write_session_error(self, session: _Session, message: str) -> None:
        """壊れた要求の対象セッションを破棄してerrorを返す。

        既にキューへ入った区間も、破棄済みセッションとしてworkerに無視させる。
        """
        with self._state_lock:
            session.cancelled = True
            session.speculations.clear()
            session.speculative_format = None
            self._jobs.drop_speculation(session.session_id)
            if self._sessions.get(session.session_id) is session:
                del self._sessions[session.session_id]
            self._write_event({"type": "error", "session_id": session.session_id, "message": message})

    def _write_event(self, event: dict) -> None:
        """標準出力へ1行のJSONイベントだけを書き、複数スレッドの出力を直列化する。"""
        if self._output is None:
            raise RuntimeError("出力先が設定されていない")
        encoded = json.dumps(event, ensure_ascii=False, separators=(",", ":"))
        with self._output_lock:
            self._output.write(encoded + "\n")
            self._output.flush()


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


def apply_confirmed_replacements(text: str, glossary: list[GlossaryEntry]) -> str:
    """replace_fromに明示された表記だけを、最長一致かつ曖昧な別名を除いて置換する。"""
    targets: dict[str, set[str]] = {}
    for entry in glossary:
        for alias in entry.replace_from:
            if alias:
                targets.setdefault(alias, set()).add(entry.surface)
    replacements = {alias: next(iter(surfaces)) for alias, surfaces in targets.items() if len(surfaces) == 1}
    if not replacements:
        return text
    pattern = re.compile("|".join(re.escape(alias) for alias in sorted(replacements, key=len, reverse=True)))
    return pattern.sub(lambda match: replacements[match.group(0)], text)

"""エンジンの録音セッションとジョブの型、およびジョブを優先順に取り出すキュー。

状態の更新と実行は`voiceime.engine.RecognitionEngine`が行い、ここにはデータの形と取り出し順だけを置く。
"""

from __future__ import annotations

import threading
import time
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from voiceime.asr.base import Transcription
from voiceime.formatter.glossary import GlossaryEntry, GlossaryIndex
from voiceime.formatter.prompt import FormatterInput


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

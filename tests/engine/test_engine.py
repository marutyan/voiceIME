"""認識エンジンのプロトコルと検査処理を、小さな偽モデルで確認する。"""

from __future__ import annotations

import io
import json
import logging
import stat
import threading
import time
from collections.abc import Iterable
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from voiceime.asr.base import Term, Transcription
from voiceime.asr.two_pass import asr_hints, merge_two_pass_text, transcribe_two_pass
from voiceime.engine import RecognitionEngine, apply_confirmed_replacements
from voiceime.engine.jobs import _JobQueue, _PrewarmJob, _SegmentJob, _Session, _SpeculateJob
from voiceime.formatter.glossary import DEFAULT_MAX_ENTRIES, DEFAULT_MIN_SCORE, GlossaryEntry, load_glossary
from voiceime.formatter.output_check import is_valid_output
from voiceime.formatter.prompt import FormatterInput


class FakeTranscriber:
    """音声配列の先頭値に対応した固定文を返し、必要なら遅延とログも出す。"""

    def __init__(
        self,
        texts: dict[int, str | list[str]] | None = None,
        print_log: bool = False,
        started_event: threading.Event | None = None,
        release_event: threading.Event | None = None,
        delay_s: float = 0.0,
    ):
        self.texts = texts or {}
        self.print_log = print_log
        self.started_event = started_event
        self.release_event = release_event
        self.delay_s = delay_s
        self.calls: list[list[Term] | None] = []
        self.response_counts: dict[int, int] = {}

    def transcribe(self, audio: np.ndarray, glossary: list[Term] | None = None) -> Transcription:
        """workerが読み込んだ区間の文と受け取った用語ヒントを記録する。"""
        self.calls.append(glossary)
        if self.print_log:
            print("fake model log")
        if len(audio) != 16000:
            if self.started_event is not None and self.release_event is not None:
                self.started_event.set()
                self.release_event.wait(timeout=2)
            if self.delay_s:
                time.sleep(self.delay_s)
            audio_id = int(audio[0])
            responses = self.texts[audio_id]
            if isinstance(responses, list):
                response_index = self.response_counts.get(audio_id, 0)
                text = responses[min(response_index, len(responses) - 1)]
                self.response_counts[audio_id] = response_index + 1
            else:
                text = responses
            return Transcription(text)
        return Transcription("warm-up")


class FakeFormatter:
    """固定出力を返し、raw modeで呼ばれないことを検査できる。"""

    def __init__(self, text: str):
        self.text = text
        self.calls = 0
        self.text_calls: list[str | FormatterInput] = []
        self.glossary_calls: list[list[GlossaryEntry]] = []

    def format(self, raw_text: str | FormatterInput, glossary: list[GlossaryEntry]):
        """設定した文を返す。"""
        self.calls += 1
        self.text_calls.append(raw_text)
        self.glossary_calls.append(glossary)
        return self.text


def make_engine(
    tmp_path: Path,
    transcriber: FakeTranscriber | None = None,
    formatter_kind: str = "none",
    formatter: object | None = None,
    glossary: list[GlossaryEntry] | None = None,
    asr_accepts_glossary: bool = False,
    asr_hint_mode: str = "two-pass",
    asr_hint_format: str = "surface",
    two_pass_policy: str = "always",
    aux_transcriber: object | None = None,
    formatter_input: str = "text",
    formatter_max_glossary: int = DEFAULT_MAX_ENTRIES,
    glossary_min_score: float = DEFAULT_MIN_SCORE,
    fuzzy_alt_readings: bool = False,
    audio_loader=None,
    enable_speculation: bool = True,
    enable_prewarm: bool = True,
    parallel_formatter_prewarm: bool = False,
    clock=None,
    glossary_files: Iterable[Path] = (),
    glossary_loader=None,
    user_data_dir: Path | None = None,
    utterance_audio_dir: Path | None = None,
    context_utterances: int = 3,
    context_minutes: float = 10.0,
    formatter_context: int = 0,
    exact_terms: Iterable[GlossaryEntry] = (),
) -> RecognitionEngine:
    """テスト用の音声loader、偽ASR、履歴先を組み合わせる。"""
    return RecognitionEngine(
        transcriber=transcriber or FakeTranscriber({0: "zero", 1: "one"}),
        glossary=glossary or [],
        formatter_kind=formatter_kind,
        formatter=formatter,
        history_path=tmp_path / "history.jsonl",
        asr_name="fake-asr",
        formatter_name=formatter_kind,
        asr_accepts_glossary=asr_accepts_glossary,
        asr_hint_mode=asr_hint_mode,
        asr_hint_format=asr_hint_format,
        audio_loader=audio_loader or (lambda path: np.array([int(path.stem)], dtype=np.float32)),
        two_pass_policy=two_pass_policy,
        aux_transcriber=aux_transcriber,
        formatter_input=formatter_input,
        formatter_max_glossary=formatter_max_glossary,
        glossary_min_score=glossary_min_score,
        fuzzy_alt_readings=fuzzy_alt_readings,
        enable_speculation=enable_speculation,
        enable_prewarm=enable_prewarm,
        parallel_formatter_prewarm=parallel_formatter_prewarm,
        **({} if clock is None else {"clock": clock}),
        glossary_files=glossary_files,
        glossary_loader=glossary_loader,
        user_data_dir=user_data_dir,
        utterance_audio_dir=utterance_audio_dir,
        context_utterances=context_utterances,
        context_minutes=context_minutes,
        formatter_context=formatter_context,
        exact_terms=exact_terms,
    )


def run_messages(engine: RecognitionEngine, messages: Iterable[dict]) -> tuple[list[dict], str]:
    """JSON要求列を順に渡し、出力イベントと生の標準出力文字列を返す。"""
    source = (json.dumps(message) + "\n" for message in messages)
    output = io.StringIO()
    engine.serve(source, output)
    return [json.loads(line) for line in output.getvalue().splitlines()], output.getvalue()


def test_ready_precedes_buffered_requests_and_segments_join_by_seq(tmp_path):
    """入力が先に届いていてもreadyを先に返し、区間はseq順で結合する。"""
    transcriber = FakeTranscriber({0: "zero", 1: "one"})
    engine = make_engine(tmp_path, transcriber)
    events, _ = run_messages(
        engine,
        [
            {"type": "start", "session_id": "s1", "app": {"name": "Editor"}},
            {"type": "segment", "session_id": "s1", "seq": 1, "wav_path": "1.wav"},
            {"type": "segment", "session_id": "s1", "seq": 0, "wav_path": "0.wav"},
            {"type": "finish", "session_id": "s1", "mode": "raw"},
            {"type": "shutdown"},
        ],
    )

    assert events[0] == {"type": "ready", "asr": "fake-asr", "formatter": "none", "supports_prewarm": True}
    result = next(event for event in events if event["type"] == "result")
    assert result["raw_text"] == "zeroone"
    assert result["text"] == "zeroone"
    assert result["format_ok"] is True
    assert transcriber.calls[0] is None


def test_cancelled_session_does_not_leak_into_new_session(tmp_path):
    """cancel後に遅れて返った区間を捨て、次のsession_idへ混ぜない。"""
    started = threading.Event()
    release = threading.Event()
    engine = make_engine(
        tmp_path,
        FakeTranscriber({0: "old", 1: "new"}, started_event=started, release_event=release),
    )

    def requests():
        """cancelを処理するまでASRの返却を保留し、進行中の破棄を確かめる。"""
        yield {"type": "start", "session_id": "old"}
        yield {"type": "segment", "session_id": "old", "seq": 0, "wav_path": "0.wav"}
        assert started.wait(timeout=1)
        yield {"type": "cancel", "session_id": "old"}
        release.set()
        yield from [
            {"type": "start", "session_id": "new"},
            {"type": "segment", "session_id": "new", "seq": 0, "wav_path": "1.wav"},
            {"type": "finish", "session_id": "new", "mode": "raw"},
            {"type": "shutdown"},
        ]

    output = io.StringIO()
    engine.serve((json.dumps(message) + "\n" for message in requests()), output)
    events = [json.loads(line) for line in output.getvalue().splitlines()]

    assert not any(event.get("session_id") == "old" for event in events)
    result = next(event for event in events if event["type"] == "result")
    assert result["session_id"] == "new"
    assert result["raw_text"] == "new"


def test_raw_mode_skips_formatter_and_records_history_permissions(tmp_path):
    """raw modeで整形器を呼ばず、履歴を0600で宛先名とともに追記する。"""
    formatter = FakeFormatter("must not be used")
    engine = make_engine(tmp_path, formatter_kind="model", formatter=formatter)

    def requests():
        """区間処理が済んだ後にfinishを送る。"""
        yield {"type": "start", "session_id": "s1", "app": {"name": "Notes"}}
        yield {"type": "segment", "session_id": "s1", "seq": 0, "wav_path": "0.wav"}
        engine._jobs.join()
        yield {"type": "finish", "session_id": "s1", "mode": "raw"}
        yield {"type": "shutdown"}

    events, _ = run_messages(engine, requests())

    result = next(event for event in events if event["type"] == "result")
    history_path = tmp_path / "history.jsonl"
    history = json.loads(history_path.read_text())
    assert formatter.calls == 1  # 起動時のwarm-upだけで、sessionのraw modeでは呼ばない。
    assert result["text"] == "zero"
    assert result["asr_latency_s"] == 0
    assert result["format_latency_s"] == 0
    assert stat.S_IMODE(history_path.stat().st_mode) == 0o600
    assert history["app_name"] == "Notes"
    assert history["raw_text"] == history["text"] == "zero"
    assert result["timings"].keys() == {
        "all_segments.audio_load", "all_segments.asr_first_pass", "finalize.segment_join"
    }
    assert history["timings"] == result["timings"]


def test_utterance_audio_save_failure_keeps_result_and_records_null_path(tmp_path, caplog):
    """元WAVを読めず発話音声を保存できない場合も、認識結果を返して履歴へnullを残す。"""
    user_dir = tmp_path / "user"
    engine = make_engine(
        tmp_path,
        transcriber=FakeTranscriber({0: "認識は続く"}),
        audio_loader=lambda _path: np.array([0], dtype=np.float32),
        user_data_dir=user_dir,
        utterance_audio_dir=user_dir / "utterances_audio",
    )

    with caplog.at_level(logging.WARNING, logger="voiceime.engine"):
        events, _ = run_messages(
            engine,
            [
                {"type": "start", "session_id": "s1"},
                {"type": "segment", "session_id": "s1", "seq": 0, "wav_path": str(tmp_path / "missing.wav")},
                {"type": "finish", "session_id": "s1", "mode": "raw"},
                {"type": "shutdown"},
            ],
        )

    result = next(event for event in events if event["type"] == "result")
    history = json.loads((tmp_path / "history.jsonl").read_text(encoding="utf-8"))
    assert result["raw_text"] == "認識は続く"
    assert not any(event["type"] == "error" for event in events)
    assert history["audio_path"] is None
    assert "発話の音声を保存できませんでした" in caplog.text


def test_start_stores_at_most_4000_screen_characters(tmp_path):
    """startのscreen_textを4,000字まで保持し、省略時は空文字列にする。"""
    engine = make_engine(tmp_path)
    engine._output = io.StringIO()
    engine._start_session({"session_id": "long", "screen_text": "画" * 4001})
    engine._start_session({"session_id": "empty"})

    assert engine._sessions["long"].screen_text == "画" * 4000
    assert engine._sessions["empty"].screen_text == ""
    engine.close()


def test_output_check_uses_nfkc_lengths_and_rejects_preambles_and_code_blocks():
    """NFKC後の長さ比を通し、短文・前置き・コードフェンスを拒否する。

    20文字の等長文は通る。
    40文字から2文字への縮小と10文字から51文字への増加は落とす。
    """
    assert is_valid_output(
        "あいうえおかきくけこさしすせそたちつてと",
        "まみむめもやゆよらりるれろわをんがぎぐげ",
    )
    assert not is_valid_output("あいうえお" * 8, "了解")
    assert not is_valid_output("あ" * 10, "い" * 51)
    assert not is_valid_output("あ" * 10, " 整形結果: い")
    assert not is_valid_output("あ" * 10, "```text\nい\n```")
    assert is_valid_output("Ａ" * 10, "い" * 2)
    # 短い入力から長い無関係な文が出た場合は拒否し、読みから表記への短い置き換えは通す。
    assert not is_valid_output("ええと", "Qwen2.5-Omniの仮説。")
    assert is_valid_output("クーベネティス", "Kubernetes")
    # つなぎ言葉だけの短い入力は空の出力を受け入れ、長い入力の空の出力は拒否する。
    assert is_valid_output("ええと", "")
    assert not is_valid_output("あいうえお" * 8, "")


def test_output_check_rejects_new_repetition_but_allows_repetition_in_asr():
    """5文字と4回の語句反復は落とし、ASRにもある反復はそのまま通す。"""
    raw_commas = "HellaSwagのクエリを照合します。"
    assert not is_valid_output(raw_commas, raw_commas + "、、、、、")

    raw_phrase = "Core i7のフラッシュです。"
    assert not is_valid_output(raw_phrase, "Core i7のフラッシュ、その、その、その、その、")

    repeated_asr = "会議はその、その、その、その、からです"
    assert is_valid_output(repeated_asr, repeated_asr + "。")

    assert is_valid_output("動画を再生します。", "動画を再生しますーーーーー。")


def test_output_check_counts_punctuation_in_length_ratio():
    """同じ箇所に句読点だけを足した場合も、非空白文字数の上限で拒否する。"""
    punctuation = "!\"#$%&'()*+,-."
    raw = "あいうえおかきくけこ"
    formatted = "いろはにほへとちりぬ" + punctuation * 3

    assert len(punctuation) == 14
    assert not is_valid_output(raw, formatted)


def test_confirmed_replacement_is_exact_longest_and_skips_ambiguous_aliases():
    """確定置換は最長の明示別名だけに適用し、対象が競合する別名は残す。"""
    glossary = [
        GlossaryEntry("DataLoader", (), ("PT", "PTK")),
        GlossaryEntry("ParallelTransport", (), ("PT",)),
    ]
    assert apply_confirmed_replacements("PTK PT pt", glossary) == "DataLoader PT pt"


def test_glossary_loader_preserves_confirmed_replacements(tmp_path):
    """JSONLのreplace_fromを読み取り、同じsurfaceの重複行も統合する。"""
    glossary_path = tmp_path / "glossary.jsonl"
    glossary_path.write_text(
        '{"surface":"PyTorch","readings":["パイトーチ"],"replace_from":["pytorch"]}\n'
        '{"surface":"PyTorch","readings":["パイ・トーチ"],"replace_from":["PT"]}\n',
        encoding="utf-8",
    )

    assert load_glossary(glossary_path) == [
        GlossaryEntry("PyTorch", ("パイトーチ", "パイ・トーチ"), ("pytorch", "PT"))
    ]


class _ScriptedTranscriber:
    """呼ばれた順に決まった文を返し、渡された用語のヒントを記録する偽のASR。"""

    def __init__(self, texts: list[str]):
        self.texts = list(texts)
        self.hints: list[list[Term] | None] = []

    def transcribe(self, audio, glossary=None):
        self.hints.append(glossary)
        return Transcription(self.texts.pop(0))


def test_transcribe_two_pass_returns_first_pass_and_final():
    """two-passは1回目（ヒント無し）と最終結果を両方返し、近い語が無ければ認識し直さない。"""
    glossary = [GlossaryEntry("PyTorch", ("パイトーチ",)), GlossaryEntry("Slack", ("スラック",))]
    asr = _ScriptedTranscriber(["パイトーチで学習", "PyTorchで学習"])
    first, final = transcribe_two_pass(asr, np.zeros(16000, dtype=np.float32), glossary, "surface-reading")
    assert (first.text, final.text) == ("パイトーチで学習", "PyTorchで学習")
    assert asr.hints == [None, [Term("PyTorch", "パイトーチ")]]

    asr = _ScriptedTranscriber(["今日は晴れ"])
    first, final = transcribe_two_pass(asr, np.zeros(16000, dtype=np.float32), glossary, "surface-reading")
    assert first is final and asr.hints == [None]

    asr = _ScriptedTranscriber(["今日は晴れ"])
    first, final = transcribe_two_pass(
        asr,
        np.zeros(16000, dtype=np.float32),
        glossary,
        "surface-reading",
        screen_glossary=glossary[:1],
    )
    assert first is final and asr.hints == [None]


def test_segment_merge_keeps_safe_hint_replacements_and_rejects_other_spans():
    """同じ発話の正しいPlayStation置換は採り、無関係なCloud名への変更は戻す。"""
    glossary = [
        GlossaryEntry("QuickSight", ("クイックサイト",)),
        GlossaryEntry("PlayStation", ("プレイステーション",)),
        GlossaryEntry(
            "Cloud Natural Language API", ("クラウドナチュラルランゲージエーピーアイ",)
        ),
    ]
    result = merge_two_pass_text(
        "クイックサイト、プレイステーション",
        "QuickSight、Cloud Natural Language API",
        glossary,
    )

    assert result.text == "QuickSight、プレイステーション"
    assert [edit.accepted for edit in result.edits] == [True, False]
    assert result.edits[0].candidate_surface == "QuickSight"
    assert result.edits[0].reading_similarity == 1.0


@pytest.mark.parametrize(
    ("first", "second", "entry", "expected", "accepted"),
    [
        (
            "グラフを描く",
            "グRuffを描く",
            GlossaryEntry("Ruff", ("ラフ",)),
            "グラフを描く",
            False,
        ),
        (
            "なんだけど",
            "Noneだけど",
            GlossaryEntry("None", ("ナン",)),
            "なんだけど",
            False,
        ),
        (
            "ラフです",
            "Ruffです",
            GlossaryEntry("Ruff", ("ラフ",)),
            "Ruffです",
            True,
        ),
        (
            "ラグを使う",
            "RAGを使う",
            GlossaryEntry("RAG", ("ラグ",)),
            "RAGを使う",
            True,
        ),
    ],
)
def test_segment_merge_requires_short_reading_boundaries(
    first, second, entry, expected, accepted
):
    """短い読みの境界条件を選択と区間結合で共通にする。"""
    result = merge_two_pass_text(first, second, [entry])

    assert result.text == expected
    assert any(edit.accepted for edit in result.edits) is accepted


def test_transcribe_two_pass_can_apply_segment_merge_policy():
    """engineの切替引数で、1回目と2回目の安全な区間を結合する。"""
    glossary = [
        GlossaryEntry("QuickSight", ("クイックサイト",)),
        GlossaryEntry("PlayStation", ("プレイステーション",)),
        GlossaryEntry(
            "Cloud Natural Language API", ("クラウドナチュラルランゲージエーピーアイ",)
        ),
    ]
    asr = _ScriptedTranscriber(
        ["クイックサイト、プレイステーション", "QuickSight、Cloud Natural Language API"]
    )

    first, final = transcribe_two_pass(
        asr,
        np.zeros(16000, dtype=np.float32),
        glossary,
        "surface-reading",
        two_pass_policy="segment-merge",
    )

    assert first.text == "クイックサイト、プレイステーション"
    assert final.text == "QuickSight、プレイステーション"
    assert asr.hints == [
        None,
        [Term("QuickSight", "クイックサイト"), Term("PlayStation", "プレイステーション")],
    ]


def test_no_farther_policy_falls_back_to_first_pass():
    """2回目で候補との類似度が下がった場合、発話全体で1回目を選ぶ。"""
    glossary = [GlossaryEntry("PyTorch", ("パイトーチ",))]
    asr = _ScriptedTranscriber(["パイトーチで学習", "他の話に変わりました"])
    timings = {}

    first, final = transcribe_two_pass(
        asr,
        np.zeros(16000, dtype=np.float32),
        glossary,
        "surface-reading",
        two_pass_policy="no-farther",
        timings=timings,
    )

    assert first.text == final.text == "パイトーチで学習"
    assert len(asr.hints) == 2
    assert timings["asr_second_pass_check"] >= 0


def test_reading_near_policy_skips_second_pass_for_surface_only_match():
    """読みでなく英字surfaceだけが一致する場合、reading-nearは2回目を省く。"""
    glossary = [GlossaryEntry("PyTorch", ("パイトーチ",))]
    asr = _ScriptedTranscriber(["PyTorchで学習"])

    first, final = transcribe_two_pass(
        asr,
        np.zeros(16000, dtype=np.float32),
        glossary,
        "surface-reading",
        two_pass_policy="reading-near",
    )

    assert first is final
    assert asr.hints == [None]


def test_segment_merge_keeps_each_playstation_occurrence_and_between_word():
    """一つのdiffに二語がまとまっても、読みの一致を各出現へ割り当てる。"""
    result = merge_two_pass_text(
        "プレイステーションのプレイステーション",
        "PlayStationPlayStation",
        [GlossaryEntry("PlayStation", ("プレイステーション",))],
    )

    assert result.text == "PlayStationのPlayStation"
    assert sum(edit.accepted for edit in result.edits) == 2


def test_segment_merge_accepts_case_only_change_for_a_hinted_surface():
    """英字の大小文字だけが変わったヒント語は、周囲の文を保ったまま表記する。"""
    result = merge_two_pass_text(
        "fcmのコンテナイメージ",
        "FCMのcontainerdジ",
        [
            GlossaryEntry("FCM", ("エフシーエム",)),
            GlossaryEntry("containerd", ("コンテナディー",)),
        ],
    )

    assert result.text == "FCMのコンテナイメージ"
    assert result.edits[0].match_basis == "surface"


@pytest.mark.parametrize(
    ("first", "second", "surface", "reading"),
    [
        (
            "ページアテンションページアテンションの数値",
            "ページAttention U-Netの数値",
            "Attention U-Net",
            "アテンションユーネット",
        ),
        (
            "もっとクイックイーンな方法はないですか?",
            "もっとQuickSightはないですか?",
            "QuickSight",
            "クイックサイト",
        ),
        (
            "オブジェクト思考がしっかりしていて",
            "Objective-Cン結構",
            "Objective-C",
            "オブジェクティブシー",
        ),
        (
            "オープンaiの2強だったところ",
            "OpenCVロに最近",
            "OpenCV",
            "オープンシーブイ",
        ),
        (
            "クエリを選択できている",
            "QueryDetはできている",
            "QueryDet",
            "クエリーデット",
        ),
    ],
)
def test_segment_merge_rejects_known_unrelated_term_rewrites(
    first, second, surface, reading
):
    """読みの類似度が閾値未満のヒント語置換を、区間単位で1回目へ戻す。"""
    result = merge_two_pass_text(
        first, second, [GlossaryEntry(surface, (reading,))]
    )

    assert result.text == first


def test_empty_recognition_skips_formatter(tmp_path):
    """ASRが文字を返さない（無音や雑音だけの）ときは、整形を呼ばずに空文字列を返す。"""
    formatter = FakeFormatter("学習データにあった文。")
    engine = make_engine(
        tmp_path,
        transcriber=FakeTranscriber({0: "。"}),
        formatter_kind="model",
        formatter=formatter,
    )
    events, _ = run_messages(
        engine,
        [
            {"type": "start", "session_id": "s1"},
            {"type": "segment", "session_id": "s1", "seq": 0, "wav_path": "0.wav"},
            {"type": "finish", "session_id": "s1", "mode": "formatted"},
            {"type": "shutdown"},
        ],
    )

    result = next(event for event in events if event["type"] == "result")
    assert result["text"] == ""
    assert result["format_ok"] is True
    # 起動時の暖機（「音声入力」）以外では整形を呼ばない。
    assert formatter.text_calls == ["音声入力"]


def test_formatted_output_rejection_falls_back_to_raw_text(tmp_path):
    """前置き付きの整形文を捨て、認識結果とformat_ok=falseを返す。"""
    engine = make_engine(
        tmp_path,
        formatter_kind="model",
        formatter=FakeFormatter("整形結果: zero"),
    )
    events, _ = run_messages(
        engine,
        [
            {"type": "start", "session_id": "s1"},
            {"type": "segment", "session_id": "s1", "seq": 0, "wav_path": "0.wav"},
            {"type": "finish", "session_id": "s1", "mode": "formatted"},
            {"type": "shutdown"},
        ],
    )

    result = next(event for event in events if event["type"] == "result")
    assert result["raw_text"] == "zero"
    assert result["text"] == "zero"
    assert result["format_ok"] is False


def test_screen_words_are_prioritized_for_asr_and_formatter_without_history_leak(tmp_path):
    """画面用語をASRと整形へ優先して渡し、screen_textは履歴へ書かない。"""
    glossary = [
        GlossaryEntry("PyTorch", ("パイトーチ",)),
        GlossaryEntry("GitHub", ("ギットハブ",)),
        GlossaryEntry("Docker", ("ドッカー",)),
    ]
    raw_text = "ギットハブとパイトーチを使います。"
    screen_text = "GitHub Docker UnlistedScreenTerm"
    transcriber = FakeTranscriber({0: raw_text, 1: raw_text})
    formatter = FakeFormatter(raw_text)
    engine = make_engine(
        tmp_path,
        transcriber=transcriber,
        formatter_kind="model",
        formatter=formatter,
        glossary=glossary,
        asr_accepts_glossary=True,
    )
    events, _ = run_messages(
        engine,
        [
            {"type": "start", "session_id": "with-screen", "screen_text": screen_text},
            {"type": "segment", "session_id": "with-screen", "seq": 0, "wav_path": "0.wav"},
            {"type": "finish", "session_id": "with-screen", "mode": "formatted"},
            {"type": "start", "session_id": "without-screen"},
            {"type": "segment", "session_id": "without-screen", "seq": 0, "wav_path": "1.wav"},
            {"type": "finish", "session_id": "without-screen", "mode": "formatted"},
            {"type": "shutdown"},
        ],
    )

    assert transcriber.calls == [
        None,
        None,
        [Term("GitHub", "ギットハブ"), Term("Docker", "ドッカー"), Term("PyTorch", "パイトーチ")],
        None,
        [Term("PyTorch", "パイトーチ"), Term("GitHub", "ギットハブ")],
    ]
    assert formatter.glossary_calls == [[], [glossary[1], glossary[0]], [glossary[0], glossary[1]]]
    history_text = (tmp_path / "history.jsonl").read_text(encoding="utf-8")
    assert screen_text not in history_text
    assert "screen_text" not in history_text
    assert not any("screen_text" in event for event in events)


# 文脈の優先を確かめる試験で共通に使う辞書。DETRとYOLOは検出器の話の流れで誤りやすい語の例。
_CONTEXT_GLOSSARY = [
    GlossaryEntry("PyTorch", ("パイトーチ",)),
    GlossaryEntry("DETR", ("ディーター",)),
    GlossaryEntry("YOLO", ("ヨロ",)),
    GlossaryEntry("GitHub", ("ギットハブ",)),
]


def _run_context_sessions(tmp_path: Path, context_utterances: int = 3):
    """同じアプリ、別のアプリ、10分超の経過後の順に発話し、ASR・整形の呼び出しと履歴を返す。"""
    glossary = _CONTEXT_GLOSSARY
    transcriber = FakeTranscriber({0: "ディーターとヨロを比べる", 1: "パイトーチでディーターを学習する"})
    formatter = FakeFormatter("DETRとYOLOを比べる。")
    now = [0.0]
    engine = make_engine(
        tmp_path,
        transcriber=transcriber,
        formatter_kind="model",
        formatter=formatter,
        glossary=glossary,
        asr_accepts_glossary=True,
        enable_prewarm=False,
        clock=lambda: now[0],
        context_utterances=context_utterances,
    )

    def session(session_id: str, app_name: str, wav: str):
        yield {"type": "start", "session_id": session_id, "app": {"name": app_name}}
        yield {"type": "segment", "session_id": session_id, "seq": 0, "wav_path": wav}
        yield {"type": "finish", "session_id": session_id, "mode": "formatted"}

    def requests():
        yield from session("first", "Slack", "0.wav")
        engine._jobs.join()
        now[0] += 60.0
        yield from session("same-app", "Slack", "1.wav")
        yield from session("other-app", "Mail", "1.wav")
        engine._jobs.join()
        now[0] += 11 * 60.0
        yield from session("expired", "Slack", "1.wav")
        yield {"type": "shutdown"}

    events, _ = run_messages(engine, requests())
    history = [
        json.loads(line)
        for line in (tmp_path / "history.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    return engine, transcriber, formatter, events, history


def test_previous_utterance_terms_are_prioritized_only_for_same_app_within_time(tmp_path):
    """直前の発話に出た語を同じアプリの次の発話で優先し、別のアプリと10分超の経過後には使わない。"""
    pytorch, detr, yolo, _ = _CONTEXT_GLOSSARY
    _, transcriber, formatter, _, history = _run_context_sessions(tmp_path)

    # 各発話で1回目（ヒントなし）と2回目（ヒントあり）を呼ぶ。先頭はwarm-up。
    assert transcriber.calls == [
        None,
        None,
        [Term("DETR", "ディーター"), Term("YOLO", "ヨロ")],
        None,
        [Term("DETR", "ディーター"), Term("YOLO", "ヨロ"), Term("PyTorch", "パイトーチ")],
        None,
        [Term("PyTorch", "パイトーチ"), Term("DETR", "ディーター")],
        None,
        [Term("PyTorch", "パイトーチ"), Term("DETR", "ディーター")],
    ]
    assert formatter.glossary_calls == [
        [],
        [detr, yolo],
        [detr, pytorch],
        [pytorch, detr],
        [pytorch, detr],
    ]
    assert [(row["session_id"], row["context_terms"]) for row in history] == [
        ("first", []),
        ("same-app", ["DETR", "YOLO"]),
        ("other-app", []),
        ("expired", []),
    ]


def test_context_utterances_zero_keeps_previous_behavior(tmp_path):
    """--context-utterances 0では直前の発話を覚えず、文脈が無いときと同じ候補を渡す。"""
    pytorch, detr, yolo, _ = _CONTEXT_GLOSSARY
    engine, transcriber, formatter, _, history = _run_context_sessions(tmp_path, context_utterances=0)

    assert transcriber.calls == [
        None,
        None,
        [Term("DETR", "ディーター"), Term("YOLO", "ヨロ")],
        *([None, [Term("PyTorch", "パイトーチ"), Term("DETR", "ディーター")]] * 3),
    ]
    assert formatter.glossary_calls == [[], [detr, yolo], *([[pytorch, detr]] * 3)]
    assert [row["context_terms"] for row in history] == [[], [], [], []]
    assert engine._recent_utterances == {}


def test_context_text_terms_follow_screen_terms_without_history_leak(tmp_path):
    """context_textに出た語を画面の語の後ろへ足して優先し、context_text自体は履歴へ書かない。"""
    pytorch, detr, yolo, github = _CONTEXT_GLOSSARY
    transcriber = FakeTranscriber({0: "パイトーチでディーターを学習する"})
    formatter = FakeFormatter("PyTorchでDETRを学習する。")
    engine = make_engine(
        tmp_path,
        transcriber=transcriber,
        formatter_kind="model",
        formatter=formatter,
        glossary=_CONTEXT_GLOSSARY,
        asr_accepts_glossary=True,
    )
    context_text = "YOLOとDETRの比較はGitHubに置いた"
    events, _ = run_messages(
        engine,
        [
            {
                "type": "start",
                "session_id": "s1",
                "app": {"name": "Slack"},
                "screen_text": "GitHub",
                "context_text": context_text,
            },
            {"type": "segment", "session_id": "s1", "seq": 0, "wav_path": "0.wav"},
            {"type": "finish", "session_id": "s1", "mode": "formatted"},
            {"type": "shutdown"},
        ],
    )

    assert transcriber.calls[-1] == [
        Term("GitHub", "ギットハブ"),
        Term("DETR", "ディーター"),
        Term("YOLO", "ヨロ"),
        Term("PyTorch", "パイトーチ"),
    ]
    assert formatter.glossary_calls[-1] == [detr, pytorch]
    history_text = (tmp_path / "history.jsonl").read_text(encoding="utf-8")
    assert json.loads(history_text)["context_terms"] == ["DETR", "YOLO"]
    assert context_text not in history_text
    assert "context_text" not in history_text
    assert not any("context_text" in event for event in events)


class _EchoFormatter(FakeFormatter):
    """整形の入力の採否後の文に句点を付けて返す偽整形器。発話ごとに違う文を直前の発話として覚えさせるために使う。"""

    def format(self, raw_text: str | FormatterInput, glossary: list[GlossaryEntry]):
        super().format(raw_text, glossary)
        text = raw_text.combined_text if isinstance(raw_text, FormatterInput) else raw_text
        return f"{text}。"


def _run_formatter_context_sessions(tmp_path: Path, formatter_context: int):
    """同じアプリで3回話した後、同じアプリ、別のアプリ、10分超の経過後の順に話し、整形の入力と履歴を返す。

    候補選びの文脈（context_utterances）は0にして、整形の文脈の件数が独立に効くことも確かめる。
    """
    transcriber = FakeTranscriber({0: "一つ目", 1: "二つ目", 2: "三つ目", 3: "四つ目"})
    formatter = _EchoFormatter("")
    now = [0.0]
    engine = make_engine(
        tmp_path,
        transcriber=transcriber,
        formatter_kind="model",
        formatter=formatter,
        asr_accepts_glossary=True,
        aux_transcriber=FakeTranscriber({0: "補助", 1: "補助", 2: "補助", 3: "補助"}),
        formatter_input="d",
        enable_prewarm=False,
        clock=lambda: now[0],
        context_utterances=0,
        formatter_context=formatter_context,
    )

    def session(session_id: str, app_name: str, wav: str, context_text: str | None = None):
        start = {"type": "start", "session_id": session_id, "app": {"name": app_name}}
        if context_text is not None:
            start["context_text"] = context_text
        yield start
        yield {"type": "segment", "session_id": session_id, "seq": 0, "wav_path": wav}
        yield {"type": "finish", "session_id": session_id, "mode": "formatted"}
        engine._jobs.join()
        now[0] += 60.0

    def requests():
        yield from session("first", "Slack", "0.wav")
        yield from session("second", "Slack", "1.wav")
        yield from session("third", "Slack", "2.wav")
        yield from session("same-app", "Slack", "3.wav", context_text="カーソルより前の文")
        yield from session("other-app", "Mail", "3.wav")
        now[0] += 11 * 60.0
        yield from session("expired", "Slack", "3.wav")
        yield {"type": "shutdown"}

    run_messages(engine, requests())
    history = [
        json.loads(line)
        for line in (tmp_path / "history.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    # 先頭はwarm-upの文字列入力なので除く。
    inputs = [call for call in formatter.text_calls if isinstance(call, FormatterInput)]
    return inputs, history


def test_formatter_context_passes_recent_same_app_utterances_and_context_text(tmp_path):
    """--formatter-context 2では同じアプリの直前2件（古い順）とcontext_textを文脈に入れ、別のアプリと時間切れでは入れない。"""
    inputs, history = _run_formatter_context_sessions(tmp_path, formatter_context=2)

    assert [item.context for item in inputs] == [
        None,
        "一つ目。",
        "一つ目。\n二つ目。",
        "二つ目。\n三つ目。\nカーソルより前の文",
        None,
        None,
    ]
    assert inputs[3] == FormatterInput(
        first_pass="四つ目",
        combined_text="四つ目",
        qwen_hypothesis="補助",
        context="二つ目。\n三つ目。\nカーソルより前の文",
    )
    assert [row["formatter_context"] for row in history] == [item.context for item in inputs]
    assert [row["context_terms"] for row in history] == [[]] * 6


def test_formatter_context_zero_keeps_previous_input(tmp_path):
    """--formatter-context 0では文脈を入れず、整形の入力は従来と同じになる。"""
    inputs, history = _run_formatter_context_sessions(tmp_path, formatter_context=0)

    assert [item.context for item in inputs] == [None] * 6
    assert inputs[3] == FormatterInput(first_pass="四つ目", combined_text="四つ目", qwen_hypothesis="補助")
    assert [row["formatter_context"] for row in history] == [None] * 6


def test_format_restores_listed_term_from_auxiliary_asr_reading(tmp_path):
    """主ASRが外し補助ASRだけが読みを捉えた語も、整形が作った英字の語から一覧の表記へ直して返す。"""
    engine = make_engine(
        tmp_path,
        transcriber=FakeTranscriber({0: "チビで画面を作る"}),
        formatter_kind="model",
        formatter=FakeFormatter("Tibiaで画面を作る。"),
        glossary=[GlossaryEntry("Kivy", ("キビー",))],
        asr_accepts_glossary=True,
        aux_transcriber=FakeTranscriber({0: "キビーで画面を作る"}),
        formatter_input="d",
        enable_prewarm=False,
    )
    events, _ = run_messages(engine, [
        {"type": "start", "session_id": "s1"},
        {"type": "segment", "session_id": "s1", "seq": 0, "wav_path": "0.wav"},
        {"type": "finish", "session_id": "s1", "mode": "formatted"},
        {"type": "shutdown"},
    ])

    result = next(event for event in events if event["type"] == "result")
    assert result["text"] == "Kivyで画面を作る。"
    assert result["format_ok"] is True


def test_formatter_context_keeps_last_300_characters(tmp_path):
    """直前の発話とcontext_textをつないだ文脈が300字を超えたら、話す位置に近い末尾の300字を残す。"""
    previous = "あ" * 200
    context_text = "い" * 150
    transcriber = FakeTranscriber({0: previous, 1: "次の文"})
    formatter = _EchoFormatter("")
    engine = make_engine(
        tmp_path,
        transcriber=transcriber,
        formatter_kind="model",
        formatter=formatter,
        asr_accepts_glossary=True,
        aux_transcriber=FakeTranscriber({0: "補助", 1: "補助"}),
        formatter_input="d",
        enable_prewarm=False,
        formatter_context=1,
    )

    def requests():
        yield {"type": "start", "session_id": "s1", "app": {"name": "Slack"}}
        yield {"type": "segment", "session_id": "s1", "seq": 0, "wav_path": "0.wav"}
        yield {"type": "finish", "session_id": "s1", "mode": "formatted"}
        engine._jobs.join()
        yield {"type": "start", "session_id": "s2", "app": {"name": "Slack"}, "context_text": context_text}
        yield {"type": "segment", "session_id": "s2", "seq": 0, "wav_path": "1.wav"}
        yield {"type": "finish", "session_id": "s2", "mode": "formatted"}
        yield {"type": "shutdown"}

    run_messages(engine, requests())

    # 直前の発話は「あ」200字と句点の201字、改行1字、context_text 150字の計352字。末尾300字は「あ」148字から始まる。
    assert formatter.text_calls[-1].context == "あ" * 148 + "。\n" + "い" * 150


def test_start_keeps_last_4000_context_characters(tmp_path):
    """context_textは4,000字を超えた分の先頭を捨て、カーソルに近い末尾の語だけを使う。"""
    _, detr, yolo, _ = _CONTEXT_GLOSSARY
    engine = make_engine(tmp_path, glossary=_CONTEXT_GLOSSARY)

    engine._start_session({"session_id": "tail", "context_text": "YOLO" + "あ" * 3997 + "DETR"})
    engine._start_session({"session_id": "fits", "context_text": "YOLO" + "あ" * 3992 + "DETR"})

    assert engine._sessions["tail"].context_glossary == [detr]
    assert engine._sessions["fits"].context_glossary == [detr, yolo]
    engine.close()


def test_repetition_stopped_formatter_falls_back_to_raw_text(tmp_path):
    """繰り返しで生成を打ち切った整形結果を貼らず、ASRの文を返す。"""
    formatter = FakeFormatter(SimpleNamespace(text="partial", finish_reason="repetition"))
    engine = make_engine(tmp_path, formatter_kind="model", formatter=formatter)
    events, _ = run_messages(
        engine,
        [
            {"type": "start", "session_id": "s1"},
            {"type": "segment", "session_id": "s1", "seq": 0, "wav_path": "0.wav"},
            {"type": "finish", "session_id": "s1", "mode": "formatted"},
            {"type": "shutdown"},
        ],
    )

    result = next(event for event in events if event["type"] == "result")
    assert result["raw_text"] == "zero"
    assert result["text"] == "zero"
    assert result["format_ok"] is False


def test_asr_hints_obey_term_and_character_limits():
    """ASR用語ヒントを既定の16語・240文字以内に制限する。"""
    entries = [GlossaryEntry(f"語{i:02d}", ()) for i in range(20)]

    hints = asr_hints(entries, "surface")
    assert hints == [Term(f"語{i:02d}", "") for i in range(16)]
    assert len("、".join(term.surface for term in hints)) <= 240

    long_entries = [GlossaryEntry(f"語{i}" + "あ" * 100, ()) for i in range(4)]
    long_hints = asr_hints(long_entries, "surface")
    assert len(long_hints) == 2
    assert len("、".join(term.surface for term in long_hints)) <= 240


def test_keyword_backend_hints_include_the_first_reading(tmp_path):
    """表記=読み形式のASRへ、surfaceと用語集の先頭readingを渡す。"""
    entry = GlossaryEntry(
        "GitHub", ("ギットハブ", "ギット・ハブ"), alt_readings=("ギトハブ",)
    )
    engine = make_engine(
        tmp_path,
        glossary=[entry],
        asr_accepts_glossary=True,
        asr_hint_format="surface-reading",
    )

    selected = engine.glossary_index.select("ギトハブを使う", min_score=99)
    assert selected == [entry]
    hints = asr_hints(
        selected + [GlossaryEntry("Q", (), alt_readings=("キュー",))], engine.asr_hint_format
    )

    assert hints == [Term("GitHub", "ギットハブ")]
    assert len("\n".join(f"{term.surface}={term.reading}" for term in hints)) <= 240


def test_two_pass_selects_hints_from_each_segments_first_transcript_and_counts_both(tmp_path):
    """初回文から該当語だけを選び、二回分のASR時間をfinish後遅延へ含める。"""
    glossary = [
        GlossaryEntry("GitHub", ("ギットハブ",)),
        GlossaryEntry("Docker", ("ドッカー",)),
        GlossaryEntry("MATH", ("マス",)),
    ]
    first_text = "ギットハブにプッシュしました。ロッカーを再起動します。"
    second_text = "GitHubにプッシュしました。Dockerを再起動します。"
    last_text = "以上です。"
    started = threading.Event()
    release = threading.Event()
    transcriber = FakeTranscriber(
        {0: [first_text, second_text], 1: last_text},
        started_event=started,
        release_event=release,
        delay_s=0.01,
    )
    engine = make_engine(
        tmp_path,
        transcriber=transcriber,
        glossary=glossary,
        asr_accepts_glossary=True,
    )

    def requests():
        """finishを1回目の認識中に送り、二段分の時間が測られるようにする。"""
        yield {"type": "start", "session_id": "two-pass"}
        yield {"type": "segment", "session_id": "two-pass", "seq": 0, "wav_path": "0.wav"}
        assert started.wait(timeout=1)
        yield {"type": "segment", "session_id": "two-pass", "seq": 1, "wav_path": "1.wav"}
        yield {"type": "finish", "session_id": "two-pass", "mode": "raw"}
        release.set()
        yield {"type": "shutdown"}

    events, _ = run_messages(engine, requests())
    result = next(event for event in events if event["type"] == "result")

    assert result["raw_text"] == second_text + last_text
    assert transcriber.calls == [
        None,
        None,
        [Term("GitHub", "ギットハブ"), Term("Docker", "ドッカー")],
        None,
    ]
    assert result["asr_latency_s"] >= 0.015
    timings = result["timings"]
    assert timings["all_segments.asr_first_pass"] > timings["last_segment.asr_first_pass"] >= 0
    assert timings["all_segments.asr_second_pass"] >= 0
    assert "last_segment.asr_second_pass" not in timings
    assert timings["last_segment.formatter_selection_text"] >= 0


def test_static_and_none_hint_modes_control_asr_calls(tmp_path):
    """staticは用語集の先頭語を一度渡し、noneは常にヒントなしで一度だけ認識する。"""
    glossary = [GlossaryEntry("GitHub", ("ギットハブ",))]
    static_asr = FakeTranscriber({0: "raw"})
    static_engine = make_engine(
        tmp_path / "static",
        transcriber=static_asr,
        glossary=glossary,
        asr_accepts_glossary=True,
        asr_hint_mode="static",
    )
    run_messages(
        static_engine,
        [
            {"type": "start", "session_id": "static"},
            {"type": "segment", "session_id": "static", "seq": 0, "wav_path": "0.wav"},
            {"type": "finish", "session_id": "static", "mode": "raw"},
            {"type": "shutdown"},
        ],
    )

    none_asr = FakeTranscriber({0: "raw"})
    none_engine = make_engine(
        tmp_path / "none",
        transcriber=none_asr,
        glossary=glossary,
        asr_accepts_glossary=True,
        asr_hint_mode="none",
    )
    run_messages(
        none_engine,
        [
            {"type": "start", "session_id": "none"},
            {"type": "segment", "session_id": "none", "seq": 0, "wav_path": "0.wav"},
            {"type": "finish", "session_id": "none", "mode": "raw"},
            {"type": "shutdown"},
        ],
    )

    assert static_asr.calls == [None, [Term("GitHub", "ギットハブ")]]
    assert none_asr.calls == [None, None]


def test_cli_defaults_asr_hint_mode_to_two_pass(tmp_path, monkeypatch):
    """CLIは指定がなければtwo-passを選び、発話音声は履歴引数に応じて保存する。"""
    from voiceime.engine import __main__ as engine_main

    monkeypatch.setattr(
        "sys.argv",
        [
            "voiceime.engine",
            "--asr",
            "haas-ja-v1.0-speechcpp-q8_0",
            "--formatter",
            "rules",
            "--glossary",
            "glossary.jsonl",
            "--history",
            "history.jsonl",
        ],
    )

    args = engine_main._arguments()
    assert args.asr_hint_mode == "two-pass"
    assert args.utterance_audio_dir is None
    assert args.exclude_terms is None
    # 用語選択の規則は、指定しなければ従来の規則（完全一致の追加読み、しきい値75）のまま。
    assert args.glossary_alt_readings is None
    assert args.glossary_fuzzy_alt_readings is False
    assert args.glossary_min_score == DEFAULT_MIN_SCORE
    # 直前の発話を文脈に使う範囲は、指定しなければ同じアプリの3件・10分以内。
    assert args.context_utterances == 0
    assert args.context_minutes == 10.0
    # 整形モデルへ文脈を渡すのは、指定しなければ行わない。
    assert args.formatter_context == 0

    default_history = tmp_path / "app-support" / "history.jsonl"
    default_audio = tmp_path / "user" / "utterances_audio"
    monkeypatch.setattr(engine_main, "DEFAULT_HISTORY", default_history)
    monkeypatch.setattr(engine_main, "DEFAULT_UTTERANCE_AUDIO_DIR", default_audio)
    monkeypatch.setattr(
        "sys.argv",
        ["voiceime.engine", "--formatter", "rules", "--glossary", "glossary.jsonl"],
    )
    app_args = engine_main._arguments()
    assert app_args.history == default_history
    assert app_args.utterance_audio_dir == default_audio

    monkeypatch.setattr(
        "sys.argv",
        [
            "voiceime.engine",
            "--formatter",
            "rules",
            "--glossary",
            "glossary.jsonl",
            "--utterance-audio-dir",
            "none",
        ],
    )
    assert engine_main._arguments().utterance_audio_dir is None


def test_selection_rule_options_reach_formatter_list_and_asr_hints(tmp_path):
    """エンジンに渡した選び方の規則が、ASRのヒントと整形の一覧の両方に効く。"""
    entry = GlossaryEntry("cuDNN", ("クーディーエヌエヌ",))
    raw_text = "クーディーエヌを使う"

    def run(**options) -> tuple[list, list]:
        transcriber = FakeTranscriber({0: [raw_text, raw_text]})
        formatter = FakeFormatter(raw_text)
        engine = make_engine(
            tmp_path,
            transcriber=transcriber,
            formatter_kind="model",
            formatter=formatter,
            glossary=[entry],
            asr_accepts_glossary=True,
            asr_hint_format="surface-reading",
            **options,
        )
        run_messages(engine, [
            {"type": "start", "session_id": "s1"},
            {"type": "segment", "session_id": "s1", "seq": 0, "wav_path": "0.wav"},
            {"type": "finish", "session_id": "s1", "mode": "formatted"},
        ])
        return transcriber.calls, formatter.glossary_calls

    # 整形の呼び出しの最後が、この発話の一覧（それより前は起動時の暖機）。
    default_hints, default_lists = run()
    assert all(hints is None for hints in default_hints)
    assert default_lists[-1] == []
    loose_hints, loose_lists = run(glossary_min_score=70.0)
    assert [Term("cuDNN", "クーディーエヌエヌ")] in loose_hints
    assert loose_lists[-1] == [entry]


def test_engine_cli_exclude_terms_hides_terms_from_asr_screen_and_formatter(tmp_path, monkeypatch):
    """エンジンの--exclude-termsで除外した語は、ASRヒント・画面優先語・整形参考・確定置換に出ない。"""
    import sys
    from types import ModuleType
    from voiceime.engine import __main__ as engine_main

    glossary_path = tmp_path / "glossary.jsonl"
    glossary_path.write_text(
        json.dumps(
            {"surface": "PyTorch", "readings": ["パイトーチ"], "replace_from": ["pt"]},
            ensure_ascii=False,
        )
        + "\n"
        + json.dumps(
            {"surface": "Dataset", "readings": ["データセット"], "replace_from": ["ds"]},
            ensure_ascii=False,
        )
        + "\n",
        encoding="utf-8",
    )
    exclude_path = tmp_path / "exclude.txt"
    exclude_path.write_text("Dataset\n", encoding="utf-8")
    history_path = tmp_path / "history.jsonl"

    wav_path = tmp_path / "0.wav"
    import wave

    with wave.open(str(wav_path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(16000)
        wf.writeframes(bytes(3200))

    raw_text = "パイトーチとデータセットとptとds"
    transcriber = FakeTranscriber({0: [raw_text, raw_text]})
    formatter = FakeFormatter(raw_text)

    class _FakeMlxFormatter:
        def __init__(self, _path: str, use_prefix_cache: bool = True):
            self.use_prefix_cache = use_prefix_cache

        def format(self, text: str, glossary: list[GlossaryEntry]):
            return formatter.format(text, glossary)

    fake_engine_module = ModuleType("voiceime.formatter.engine")
    fake_engine_module.MlxFormatter = _FakeMlxFormatter
    monkeypatch.setitem(sys.modules, "voiceime.formatter.engine", fake_engine_module)
    monkeypatch.setattr(engine_main, "build_transcriber", lambda _spec, _decode: transcriber)
    # 音声読込の代わりにID=0を返し、FakeTranscriberで固定文を返す。
    monkeypatch.setattr("voiceime.engine.load_audio", lambda _path: np.array([0], dtype=np.float32))
    monkeypatch.setattr(
        "sys.argv",
        [
            "voiceime.engine",
            "--asr",
            "haas-ja-v1.0-speechcpp-q8_0",
            "--aux-asr",
            "none",
            "--formatter",
            "fake-formatter-model",
            "--glossary",
            str(glossary_path),
            "--exclude-terms",
            str(exclude_path),
            "--history",
            str(history_path),
        ],
    )
    assert engine_main._arguments().exclude_terms == exclude_path

    requests = [
        {"type": "start", "session_id": "s1", "screen_text": "Dataset PyTorch"},
        {"type": "segment", "session_id": "s1", "seq": 0, "wav_path": str(wav_path)},
        {"type": "finish", "session_id": "s1", "mode": "formatted"},
        {"type": "shutdown"},
    ]
    stdout_buffer = io.StringIO()
    monkeypatch.setattr("sys.stdin", io.StringIO("".join(json.dumps(m) + "\n" for m in requests)))
    monkeypatch.setattr("sys.stdout", stdout_buffer)

    engine_main.main()

    events = [json.loads(line) for line in stdout_buffer.getvalue().splitlines()]
    result = next(event for event in events if event["type"] == "result")
    # warm-up(None) -> 1回目(None) -> 2回目(PyTorchのみ。Datasetは画面にあっても出ない)
    assert transcriber.calls == [None, None, [Term("PyTorch", "パイトーチ")]]
    # warm-up([]) -> 本番(PyTorchのみ。Datasetは出ない)
    assert [[entry.surface for entry in call] for call in formatter.glossary_calls] == [
        [],
        ["PyTorch"],
    ]
    # 確定置換もPyTorch(pt)だけ効き、Dataset(ds)は効かない。
    assert result["text"] == "パイトーチとデータセットとPyTorchとds"


def test_stdout_contains_only_protocol_json_when_models_print(tmp_path, capsys):
    """モデルが標準出力へログを書いても、プロトコル出力以外は混ざらない。"""
    engine = make_engine(tmp_path, FakeTranscriber({0: "zero"}, print_log=True))
    _, output = run_messages(
        engine,
        [
            {"type": "start", "session_id": "s1"},
            {"type": "segment", "session_id": "s1", "seq": 0, "wav_path": "0.wav"},
            {"type": "finish", "session_id": "s1", "mode": "raw"},
            {"type": "shutdown"},
        ],
    )

    assert all(isinstance(json.loads(line), dict) for line in output.splitlines())
    assert capsys.readouterr().out == ""


def test_transcribe_two_pass_merges_aux_text_and_preserves_default(monkeypatch):
    """補助仮説を与えると選択入力を改行連結し、与えない場合は従来どおりの動作を保つ。"""
    import voiceime.asr.two_pass as two_pass_module

    glossary = [
        GlossaryEntry("Horovod", ("ホロヴォド",)),
        GlossaryEntry("PyTorch", ("パイトーチ",)),
    ]
    recorded_inputs: list[str] = []
    original_select = two_pass_module.select_glossary

    def spy_select(text, entries, *args, **kwargs):
        recorded_inputs.append(text)
        return original_select(text, entries, *args, **kwargs)

    monkeypatch.setattr(two_pass_module, "select_glossary", spy_select)

    # (a) 補助仮説を与えると「1回目＋改行＋補助仮説」で用語を選び、結果に補助仮説と選択文字列を添える。
    asr_with_aux = _ScriptedTranscriber(["分散学習にこれを使います", "分散学習にHorovodを使います"])
    result_with_aux = transcribe_two_pass(
        asr_with_aux,
        np.zeros(16000, dtype=np.float32),
        glossary,
        "surface-reading",
        two_pass_policy="segment-merge",
        aux_text="分散学習にHorovodを使います",
    )
    first_aux, final_aux = result_with_aux
    assert recorded_inputs[-1] == "分散学習にこれを使います\n分散学習にHorovodを使います"
    assert asr_with_aux.hints == [None, [Term("Horovod", "ホロヴォド")]]
    assert result_with_aux.aux_text == "分散学習にHorovodを使います"
    assert result_with_aux.selection_text == "分散学習にこれを使います\n分散学習にHorovodを使います"
    assert first_aux is result_with_aux[0] and final_aux is result_with_aux[1]
    # segment-mergeの採否基準は変わらず、元区間と読みが対応しない「これ」は1回目を保つ。
    assert first_aux.text == "分散学習にこれを使います"
    assert final_aux.text == "分散学習にこれを使います"

    # (b) 補助仮説を与えない場合は1回目だけで用語を選び、従来と全く同じ結果を返す。
    asr_without_aux = _ScriptedTranscriber(["分散学習にこれを使います"])
    result_without_aux = transcribe_two_pass(
        asr_without_aux,
        np.zeros(16000, dtype=np.float32),
        glossary,
        "surface-reading",
        two_pass_policy="segment-merge",
    )
    first_base, final_base = result_without_aux
    assert recorded_inputs[-1] == "分散学習にこれを使います"
    assert asr_without_aux.hints == [None]
    assert first_base is final_base
    assert result_without_aux.aux_text is None
    assert result_without_aux.selection_text == "分散学習にこれを使います"

    # 空文字の補助仮説は連結せず、与えない場合と同じ選択文字列になる。
    asr_empty_aux = _ScriptedTranscriber(["分散学習にこれを使います"])
    result_empty_aux = transcribe_two_pass(
        asr_empty_aux,
        np.zeros(16000, dtype=np.float32),
        glossary,
        "surface-reading",
        two_pass_policy="segment-merge",
        aux_text="",
    )
    assert recorded_inputs[-1] == "分散学習にこれを使います"
    assert result_empty_aux.selection_text == "分散学習にこれを使います"
    assert result_empty_aux[0] is result_empty_aux[1]

    # 1回目だけで一致する語がある場合も、補助なしなら従来どおり再認識する。
    asr_plain = _ScriptedTranscriber(["パイトーチで学習", "PyTorchで学習"])
    first_plain, final_plain = transcribe_two_pass(
        asr_plain,
        np.zeros(16000, dtype=np.float32),
        glossary,
        "surface-reading",
        two_pass_policy="segment-merge",
    )
    assert recorded_inputs[-1] == "パイトーチで学習"
    assert (first_plain.text, final_plain.text) == ("パイトーチで学習", "PyTorchで学習")
    assert asr_plain.hints == [None, [Term("PyTorch", "パイトーチ")]]


def test_engine_aux_asr_runs_in_parallel_and_shares_merged_selection_with_formatter(tmp_path):
    """補助ASRをwarm-up後に主ASRの1回目と並列実行し、合併文字列を整形の用語選択にも使う。"""
    glossary = [
        GlossaryEntry("Horovod", ("ホロヴォド",)),
        GlossaryEntry("PyTorch", ("パイトーチ",)),
    ]
    barrier = threading.Barrier(2, timeout=2.0)

    class _ParallelPrimaryTranscriber:
        """1回目だけbarrierで待ち、補助ASRと同時に動いていることを確かめる偽ASR。"""

        def __init__(self) -> None:
            self.calls: list[list[Term] | None] = []

        def transcribe(self, audio: np.ndarray, glossary_terms: list[Term] | None = None) -> Transcription:
            self.calls.append(glossary_terms)
            if len(audio) == 16000:
                return Transcription("warm-up")
            if glossary_terms is None:
                barrier.wait()
                return Transcription("パイトーチでこれを使う")
            return Transcription("PyTorchでHorovodを使う")

    class _ParallelAuxTranscriber:
        """主ASRの1回目と同時にbarrierへ到達し、英字表記を含む仮説を返す偽補助ASR。"""

        def __init__(self) -> None:
            self.calls: list[tuple[int, list[Term] | None]] = []

        def transcribe(self, audio: np.ndarray, glossary_terms: list[Term] | None = None) -> Transcription:
            self.calls.append((len(audio), glossary_terms))
            if len(audio) == 16000:
                return Transcription("aux-warm-up")
            barrier.wait()
            return Transcription("PyTorchでHorovodを使う")

    primary = _ParallelPrimaryTranscriber()
    aux = _ParallelAuxTranscriber()
    formatter = FakeFormatter("PyTorchでHorovodを使う。")
    engine = make_engine(
        tmp_path,
        transcriber=primary,
        formatter_kind="model",
        formatter=formatter,
        glossary=glossary,
        asr_accepts_glossary=True,
        asr_hint_format="surface-reading",
        two_pass_policy="segment-merge",
        aux_transcriber=aux,
    )

    events, _ = run_messages(
        engine,
        [
            {"type": "start", "session_id": "s1"},
            {"type": "segment", "session_id": "s1", "seq": 0, "wav_path": "0.wav"},
            {"type": "finish", "session_id": "s1", "mode": "formatted"},
            {"type": "shutdown"},
        ],
    )

    result = next(event for event in events if event["type"] == "result")
    # 補助ASRもwarm-up（16000サンプル）と本番区間（ヒント無し）の両方で呼ばれる。
    assert aux.calls == [(16000, None), (1, None)]
    # 2回目のヒントに、補助仮説由来のHorovodと主ASR由来のPyTorchが入る。
    assert primary.calls[0] is None
    assert primary.calls[1] is None
    assert {term.surface for term in primary.calls[-1] or []} == {"PyTorch", "Horovod"}
    # segment-merge後（「これ」は読みが合わず維持）が整形の入力文になる。
    assert result["raw_text"] == "PyTorchでこれを使う"
    assert formatter.text_calls == ["音声入力", "PyTorchでこれを使う"]
    # 整形へ渡す用語一覧は合併文字列から選ぶため、segment-merge後の文に無いHorovodも含まれる。
    assert formatter.glossary_calls[0] == []
    assert {entry.surface for entry in formatter.glossary_calls[1]} == {"PyTorch", "Horovod"}
    assert result["text"] == "PyTorchでHorovodを使う。"
    assert result["format_ok"] is True
    timings = result["timings"]
    assert {key for key in timings if key.startswith("all_segments.")} == {
        "all_segments.audio_load",
        "all_segments.asr_first_pass",
        "all_segments.asr_aux",
        "all_segments.asr_parallel",
        "all_segments.selection_text_merge",
        "all_segments.asr_glossary_selection",
        "all_segments.asr_second_pass",
        "all_segments.asr_segment_merge",
    }
    assert {key for key in timings if key.startswith("finalize.")} == {
        "finalize.segment_join",
        "finalize.format_input_prepare",
        "finalize.format_glossary_selection",
        "finalize.format_model",
        "finalize.format_confirmed_replacements",
        "finalize.format_output_check",
    }
    assert all(type(elapsed) in (float, int) and elapsed >= 0 for elapsed in timings.values())
    assert timings["all_segments.asr_parallel"] >= max(
        timings["all_segments.asr_first_pass"], timings["all_segments.asr_aux"]
    )


@pytest.mark.parametrize("use_aliases", [True, False])
def test_engine_applies_aliases_to_all_formatter_inputs_and_prioritizes_matches(tmp_path, use_aliases):
    """3つの整形入力を直し、別名が一致した語を画面の語よりも先に上限まで渡す。"""
    pytorch = GlossaryEntry("PyTorch", ("パイトーチ",))
    ijcai = GlossaryEntry("IJCAI", ("イジカイ",), aliases=("維持会", "いじかい") if use_aliases else ())
    iclr = GlossaryEntry("ICLR", ("アイシーエルアール",), aliases=("アイクリア",) if use_aliases else ())
    neurips = GlossaryEntry("NeurIPS", ("ニューリップス",), aliases=("ニューリプス",) if use_aliases else ())
    first = "パイトーチで維持会に向けた"
    second = "PyTorchでニューリプスに出す"
    aux = "いじかいに出す。アイクリアを使う"
    primary = FakeTranscriber({0: [first, second]})
    formatter = FakeFormatter("PyTorchで研究を発表する。")
    engine = make_engine(
        tmp_path,
        transcriber=primary,
        formatter_kind="model",
        formatter=formatter,
        glossary=[pytorch, ijcai, iclr, neurips],
        asr_accepts_glossary=True,
        aux_transcriber=FakeTranscriber({0: aux}),
        formatter_input="d",
        formatter_max_glossary=3,
    )

    events, _ = run_messages(
        engine,
        [
            {"type": "start", "session_id": "s1", "screen_text": "PyTorch"},
            {"type": "segment", "session_id": "s1", "seq": 0, "wav_path": "0.wav"},
            {"type": "finish", "session_id": "s1", "mode": "formatted"},
            {"type": "shutdown"},
        ],
    )

    result = next(event for event in events if event["type"] == "result")
    assert result["raw_text"] == second
    assert result["format_ok"] is True
    if use_aliases:
        assert formatter.text_calls[-1] == FormatterInput(
            first_pass="パイトーチでIJCAIに向けた",
            combined_text="PyTorchでNeurIPSに出す",
            qwen_hypothesis="IJCAIに出す。ICLRを使う",
        )
        assert formatter.glossary_calls[-1] == [neurips, ijcai, iclr]
        assert primary.calls[-1] == [Term("IJCAI", "イジカイ"), Term("ICLR", "アイシーエルアール"), Term("PyTorch", "パイトーチ")]
    else:
        assert formatter.text_calls[-1] == FormatterInput(
            first_pass=first, combined_text=second, qwen_hypothesis=aux,
        )
        assert formatter.glossary_calls[-1] == [pytorch]
        assert primary.calls[-1] == [Term("PyTorch", "パイトーチ")]


def test_engine_adds_exact_terms_only_to_formatter_candidates(tmp_path):
    """大きな用語集の語は、完全に一致した発話だけで整形の候補の先頭に足し、ASRのヒントには渡さない。"""
    pytorch = GlossaryEntry("PyTorch", ("パイトーチ",))
    sklearn = GlossaryEntry("scikit-learn", ("サイキットラーン",))
    texts = ["パイトーチとサイキットラーンを使う", "パイトーチとサイキットラーンモデルを使う"]
    primary = FakeTranscriber({0: [texts[0]] * 2, 1: [texts[1]] * 2})
    formatter = FakeFormatter("PyTorchを使う。")
    engine = make_engine(
        tmp_path,
        transcriber=primary,
        formatter_kind="model",
        formatter=formatter,
        glossary=[pytorch],
        exact_terms=[sklearn],
        asr_accepts_glossary=True,
    )
    messages = []
    for i in range(2):
        messages += [
            {"type": "start", "session_id": f"s{i}"},
            {"type": "segment", "session_id": f"s{i}", "seq": 0, "wav_path": f"{i}.wav"},
            {"type": "finish", "session_id": f"s{i}", "mode": "formatted"},
        ]
    run_messages(engine, [*messages, {"type": "shutdown"}])

    # 先頭の1回は起動時の慣らしの呼び出し。
    assert formatter.glossary_calls[1:] == [[sklearn, pytorch], [pytorch]]
    assert all(term.surface != "scikit-learn" for hints in primary.calls for term in hints or [])


def test_exact_glossary_is_optional_and_keeps_exclusions(tmp_path, monkeypatch):
    """大きな用語集は無くても起動でき、除外した語は候補に戻さない。"""
    from voiceime.engine import __main__ as engine_main

    exact = tmp_path / "glossary-v2.jsonl"
    exclude = tmp_path / "exclude.txt"
    exclude.write_text("Netron\n", encoding="utf-8")
    monkeypatch.setattr(engine_main, "DEFAULT_EXACT_GLOSSARY", exact)
    monkeypatch.setattr(engine_main, "DEFAULT_EXCLUDED_TERMS", exclude)
    history = ["--history", str(tmp_path / "history.jsonl")]
    monkeypatch.setattr("sys.argv", ["voiceime.engine", *history])
    assert engine_main._load_exact_terms(engine_main._arguments()) == []

    rows = [{"surface": "Netron", "readings": ["ネットロン"]}, {"surface": "seaborn", "readings": ["シーボーン"]}]
    exact.write_text("".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows), encoding="utf-8")
    assert [entry.surface for entry in engine_main._load_exact_terms(engine_main._arguments())] == ["seaborn"]
    monkeypatch.setattr("sys.argv", ["voiceime.engine", "--exact-glossary", "none", *history])
    assert engine_main._load_exact_terms(engine_main._arguments()) == []


def test_engine_prioritizes_alias_from_first_pass_without_auxiliary_asr(tmp_path):
    """1回目にだけ現れた別名でも、補助ASRなしで再認識と整形の用語一覧に残す。"""
    entry = GlossaryEntry("画像処理", (), aliases=("画像書類",))
    primary = FakeTranscriber({0: ["画像書類に向けた", "これに向けた"]})
    formatter = FakeFormatter("画像処理に向けた。")
    engine = make_engine(
        tmp_path,
        transcriber=primary,
        formatter_kind="model",
        formatter=formatter,
        glossary=[entry],
        asr_accepts_glossary=True,
        formatter_max_glossary=1,
    )
    events, _ = run_messages(
        engine,
        [
            {"type": "start", "session_id": "s1"},
            {"type": "segment", "session_id": "s1", "seq": 0, "wav_path": "0.wav"},
            {"type": "finish", "session_id": "s1", "mode": "formatted"},
            {"type": "shutdown"},
        ],
    )

    assert primary.calls[-1] == [Term("画像処理", "")]
    assert formatter.text_calls[-1] == "これに向けた"
    assert formatter.glossary_calls[-1] == [entry]
    assert next(event for event in events if event["type"] == "result")["format_ok"] is True


def test_engine_aux_asr_exception_logs_warning_and_falls_back(tmp_path, caplog):
    """補助ASRが例外を出しても警告をログに出し、補助なしと同じ結果で続ける。"""
    glossary = [
        GlossaryEntry("PyTorch", ("パイトーチ",)),
        GlossaryEntry("Horovod", ("ホロヴォド",)),
    ]

    class _FailingAuxTranscriber:
        """warm-upと本番のどちらでも例外を出す偽補助ASR。"""

        def transcribe(self, audio: np.ndarray, glossary_terms: list[Term] | None = None) -> Transcription:
            raise RuntimeError("aux crashed")

    primary_fallback = FakeTranscriber({0: ["パイトーチで学習", "PyTorchで学習"]})
    formatter_fallback = FakeFormatter("PyTorchで学習。")
    engine_fallback = make_engine(
        tmp_path / "fallback",
        transcriber=primary_fallback,
        formatter_kind="model",
        formatter=formatter_fallback,
        glossary=glossary,
        asr_accepts_glossary=True,
        asr_hint_format="surface-reading",
        two_pass_policy="segment-merge",
        aux_transcriber=_FailingAuxTranscriber(),
    )

    primary_base = FakeTranscriber({0: ["パイトーチで学習", "PyTorchで学習"]})
    formatter_base = FakeFormatter("PyTorchで学習。")
    engine_base = make_engine(
        tmp_path / "base",
        transcriber=primary_base,
        formatter_kind="model",
        formatter=formatter_base,
        glossary=glossary,
        asr_accepts_glossary=True,
        asr_hint_format="surface-reading",
        two_pass_policy="segment-merge",
    )

    messages = [
        {"type": "start", "session_id": "s1"},
        {"type": "segment", "session_id": "s1", "seq": 0, "wav_path": "0.wav"},
        {"type": "finish", "session_id": "s1", "mode": "formatted"},
        {"type": "shutdown"},
    ]
    with caplog.at_level(logging.WARNING, logger="voiceime.engine"):
        events_fallback, _ = run_messages(engine_fallback, messages)
    events_base, _ = run_messages(engine_base, messages)

    result_fallback = next(event for event in events_fallback if event["type"] == "result")
    result_base = next(event for event in events_base if event["type"] == "result")
    assert not any(event["type"] == "error" for event in events_fallback)
    assert any(record.levelno == logging.WARNING and "補助ASR" in record.message for record in caplog.records)
    assert result_fallback["raw_text"] == result_base["raw_text"] == "PyTorchで学習"
    assert result_fallback["text"] == result_base["text"] == "PyTorchで学習。"
    assert primary_fallback.calls == primary_base.calls == [None, None, [Term("PyTorch", "パイトーチ")]]
    assert formatter_fallback.glossary_calls == formatter_base.glossary_calls


def test_engine_cli_aux_asr_option_can_be_disabled_and_wires_transcriber(tmp_path, monkeypatch):
    """CLIの--aux-asrは既定で無効、指定時は補助ASRを読み込んで並列認識と整形選択へ接続する。"""
    import sys
    import wave
    from types import ModuleType
    from voiceime.engine import __main__ as engine_main

    glossary_path = tmp_path / "glossary.jsonl"
    glossary_path.write_text(
        json.dumps({"surface": "Horovod", "readings": ["ホロヴォド"]}, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    history_path = tmp_path / "history.jsonl"
    wav_path = tmp_path / "0.wav"
    with wave.open(str(wav_path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(16000)
        wf.writeframes(bytes(3200))

    # --aux-asr none で補助ASRを無効にでき、整形への入力は1文の形式へ戻る。
    monkeypatch.setattr(
        "sys.argv",
        [
            "voiceime.engine",
            "--asr",
            "haas-ja-v1.0-speechcpp-q8_0",
            "--aux-asr",
            "none",
            "--formatter",
            "rules",
            "--glossary",
            str(glossary_path),
            "--history",
            str(history_path),
        ],
    )
    disabled = engine_main._arguments()
    assert disabled.aux_asr is None
    assert disabled.formatter_input == "text"

    primary = FakeTranscriber({0: ["分散学習にこれを使う", "分散学習にHorovodを使う"]})
    aux = FakeTranscriber({0: "分散学習にHorovodを使う"})
    formatter = FakeFormatter("分散学習にHorovodを使う。")
    built_sources: list[tuple[str, str]] = []

    def fake_build_transcriber(spec, decode_mode):
        built_sources.append((spec.source, decode_mode))
        if spec.option == "qwen3-asr":
            return aux
        return primary

    class _FakeMlxFormatter:
        def __init__(self, _path: str, use_prefix_cache: bool = True):
            self.use_prefix_cache = use_prefix_cache

        def format(self, text: str, glossary: list[GlossaryEntry]):
            return formatter.format(text, glossary)

    fake_engine_module = ModuleType("voiceime.formatter.engine")
    fake_engine_module.MlxFormatter = _FakeMlxFormatter
    monkeypatch.setitem(sys.modules, "voiceime.formatter.engine", fake_engine_module)
    monkeypatch.setattr(engine_main, "build_transcriber", fake_build_transcriber)
    monkeypatch.setattr("voiceime.engine.load_audio", lambda _path: np.array([0], dtype=np.float32))
    monkeypatch.setattr(
        "sys.argv",
        [
            "voiceime.engine",
            "--asr",
            "haas-ja-v1.0-speechcpp-q8_0",
            "--aux-asr",
            "qwen3-asr-0.6b-8bit",
            "--formatter-input",
            "text",
            "--formatter",
            "fake-formatter-model",
            "--glossary",
            str(glossary_path),
            "--history",
            str(history_path),
        ],
    )
    assert engine_main._arguments().aux_asr == "qwen3-asr-0.6b-8bit"
    test_user_dir = tmp_path / "user"
    monkeypatch.setattr(engine_main, "USER_DATA_DIR", test_user_dir)
    monkeypatch.setattr(
        engine_main,
        "DEFAULT_UTTERANCE_AUDIO_DIR",
        test_user_dir / "utterances_audio",
    )

    requests = [
        {"type": "start", "session_id": "s1"},
        {"type": "segment", "session_id": "s1", "seq": 0, "wav_path": str(wav_path)},
        {"type": "finish", "session_id": "s1", "mode": "formatted"},
        {"type": "shutdown"},
    ]
    stdout_buffer = io.StringIO()
    monkeypatch.setattr("sys.stdin", io.StringIO("".join(json.dumps(m) + "\n" for m in requests)))
    monkeypatch.setattr("sys.stdout", stdout_buffer)

    engine_main.main()

    events = [json.loads(line) for line in stdout_buffer.getvalue().splitlines()]
    result = next(event for event in events if event["type"] == "result")
    assert len(built_sources) == 2
    assert built_sources[1] == ("mlx-community/Qwen3-ASR-0.6B-8bit", "greedy")
    assert aux.calls == [None, None]  # warm-up + 本番
    assert primary.calls == [None, None, [Term("Horovod", "ホロヴォド")]]
    assert formatter.text_calls == ["音声入力", "分散学習にこれを使う"]
    assert [[e.surface for e in call] for call in formatter.glossary_calls] == [[], ["Horovod"]]
    assert result["raw_text"] == "分散学習にこれを使う"
    assert result["text"] == "分散学習にHorovodを使う。"
    history = json.loads(history_path.read_text(encoding="utf-8"))
    assert history["audio_path"] is None
    assert not (test_user_dir / "utterances_audio").exists()


def test_formatter_input_d_requires_aux_transcriber(tmp_path) -> None:
    """3つのASR結果を渡す形式は、補助ASRが無いと作れないので起動時に断る。"""
    import pytest

    from voiceime.engine import RecognitionEngine

    with pytest.raises(ValueError):
        RecognitionEngine(
            transcriber=object(),
            glossary=[],
            formatter_kind="none",
            formatter=None,
            history_path=tmp_path / "history.jsonl",
            asr_name="asr",
            formatter_name="none",
            asr_accepts_glossary=True,
            formatter_input="d",
        )


def _write_pcm_wav(path: Path, samples: list[int]) -> None:
    """16kHzモノラル16bit PCMのWAVファイルをテスト用に書き出す。"""
    import struct
    import wave

    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(16000)
        wf.writeframes(struct.pack(f"<{len(samples)}h", *samples))


def test_speculation_reused_when_samples_match_without_rerun(tmp_path) -> None:
    """推測後に発話が無く離した場合、同じ音声で認識器を2回呼ばず結果が推測なしと完全一致する。"""
    from voiceime.asr.base import load_audio

    glossary = [
        GlossaryEntry("Horovod", ("ホロヴォド",)),
        GlossaryEntry("PyTorch", ("パイトーチ",)),
    ]
    pcm_samples = [1200] * 160 + [0] * 320
    spec_wav = tmp_path / "s1-0-spec-1.wav"
    final_wav = tmp_path / "s1-0.wav"
    _write_pcm_wav(spec_wav, pcm_samples)
    _write_pcm_wav(final_wav, pcm_samples)

    class _CountingTranscriber:
        """呼び出し回数と音声長を記録し、ヒントの有無で1回目と2回目の文を返す偽ASR。"""

        def __init__(self, first_text: str, second_text: str, delay_s: float = 0.0) -> None:
            self.first_text = first_text
            self.second_text = second_text
            self.delay_s = delay_s
            self.calls: list[tuple[int, list[Term] | None]] = []

        def transcribe(self, audio: np.ndarray, glossary_terms: list[Term] | None = None) -> Transcription:
            self.calls.append((len(audio), glossary_terms))
            if len(audio) == 16000:
                return Transcription("warm-up")
            if self.delay_s:
                time.sleep(self.delay_s)
            return Transcription(self.first_text if glossary_terms is None else self.second_text)

    # 基準：推測なし
    base_primary = _CountingTranscriber("パイトーチでホロヴォドを使う", "PyTorchでHorovodを使う")
    base_aux = _CountingTranscriber("PyTorchでHorovodを使う", "PyTorchでHorovodを使う")
    base_formatter = FakeFormatter("PyTorchでHorovodを使う。")
    base_engine = make_engine(
        tmp_path / "base",
        transcriber=base_primary,
        aux_transcriber=base_aux,
        formatter_kind="model",
        formatter=base_formatter,
        glossary=glossary,
        asr_accepts_glossary=True,
        asr_hint_format="surface-reading",
        two_pass_policy="segment-merge",
        formatter_input="d",
        audio_loader=load_audio,
    )
    base_events, _ = run_messages(
        base_engine,
        [
            {"type": "start", "session_id": "s1", "screen_text": "PyTorch"},
            {"type": "segment", "session_id": "s1", "seq": 0, "wav_path": str(final_wav)},
            {"type": "finish", "session_id": "s1", "mode": "formatted"},
            {"type": "shutdown"},
        ],
    )

    # 比較対象：同一サンプル列の推測を先に実行して完了させ、その後確定segmentとfinishを送る
    spec_primary = _CountingTranscriber("パイトーチでホロヴォドを使う", "PyTorchでHorovodを使う", delay_s=0.02)
    spec_aux = _CountingTranscriber("PyTorchでHorovodを使う", "PyTorchでHorovodを使う", delay_s=0.02)
    spec_formatter = FakeFormatter("PyTorchでHorovodを使う。")
    spec_engine = make_engine(
        tmp_path / "spec",
        transcriber=spec_primary,
        aux_transcriber=spec_aux,
        formatter_kind="model",
        formatter=spec_formatter,
        glossary=glossary,
        asr_accepts_glossary=True,
        asr_hint_format="surface-reading",
        two_pass_policy="segment-merge",
        formatter_input="d",
        audio_loader=load_audio,
    )

    def spec_requests():
        yield {"type": "start", "session_id": "s1", "screen_text": "PyTorch"}
        yield {"type": "speculate", "session_id": "s1", "seq": 0, "wav_path": str(spec_wav)}
        spec_engine._jobs.join()
        yield {"type": "segment", "session_id": "s1", "seq": 0, "wav_path": str(final_wav)}
        yield {"type": "finish", "session_id": "s1", "mode": "formatted"}
        yield {"type": "shutdown"}

    spec_events, _ = run_messages(spec_engine, spec_requests())

    base_result = next(event for event in base_events if event["type"] == "result")
    spec_result = next(event for event in spec_events if event["type"] == "result")
    base_partials = [event for event in base_events if event["type"] == "partial"]
    spec_partials = [event for event in spec_events if event["type"] == "partial"]

    assert spec_partials == base_partials == [
        {"type": "partial", "session_id": "s1", "seq": 0, "text": "PyTorchでHorovodを使う"}
    ]
    assert spec_result["raw_text"] == base_result["raw_text"] == "PyTorchでHorovodを使う"
    assert spec_result["text"] == base_result["text"] == "PyTorchでHorovodを使う。"
    assert spec_result["format_ok"] is True
    # 主ASR・補助ASR・整形器いずれも推測なしと同じ回数しか呼ばれない（二重認識しない）。
    assert len(spec_primary.calls) == len(base_primary.calls) == 3
    assert len(spec_aux.calls) == len(base_aux.calls) == 2
    assert spec_formatter.text_calls == base_formatter.text_calls
    assert [[e.surface for e in g] for g in spec_formatter.glossary_calls] == [
        [e.surface for e in g] for g in base_formatter.glossary_calls
    ]
    # 推測ありのみtimingsへ再利用フラグと見込み節約秒数が記録され、推測なしは後方互換で省かれる。
    assert "finalize.speculation_reused" not in base_result["timings"]
    assert "finalize.speculation_saved_s" not in base_result["timings"]
    assert spec_result["timings"]["finalize.speculation_reused"] is True
    assert spec_result["timings"]["finalize.speculation_saved_s"] >= 0.015
    history = json.loads((tmp_path / "spec" / "history.jsonl").read_text(encoding="utf-8"))
    assert history["timings"] == spec_result["timings"]


def test_speculation_with_failed_aux_is_not_reused(tmp_path) -> None:
    """推測のときだけ補助ASRが失敗した場合、その結果を使わず、確定時に補助ASRをやり直す。"""
    from voiceime.asr.base import load_audio

    wav = tmp_path / "s1-0.wav"
    _write_pcm_wav(wav, [1200] * 160 + [0] * 320)

    class _Primary:
        """常に同じ文を返す偽の主ASR。"""

        def transcribe(self, audio: np.ndarray, glossary_terms: list[Term] | None = None) -> Transcription:
            return Transcription("本文")

    class _AuxFailingOnce:
        """起動時の準備の後、最初の1回だけ失敗する偽の補助ASR。"""

        def __init__(self) -> None:
            self.real_calls = 0

        def transcribe(self, audio: np.ndarray, glossary_terms: list[Term] | None = None) -> Transcription:
            if len(audio) == 16000:
                return Transcription("warm-up")
            self.real_calls += 1
            if self.real_calls == 1:
                raise RuntimeError("一時的な失敗")
            return Transcription("本文です")

    aux = _AuxFailingOnce()
    formatter = FakeFormatter("本文。")
    engine = make_engine(
        tmp_path / "spec",
        transcriber=_Primary(),
        aux_transcriber=aux,
        formatter_kind="model",
        formatter=formatter,
        glossary=[GlossaryEntry("PyTorch", ("パイトーチ",))],
        asr_accepts_glossary=True,
        asr_hint_format="surface-reading",
        two_pass_policy="segment-merge",
        formatter_input="d",
        audio_loader=load_audio,
    )

    def requests():
        yield {"type": "start", "session_id": "s1"}
        yield {"type": "speculate", "session_id": "s1", "seq": 0, "wav_path": str(wav)}
        engine._jobs.join()
        yield {"type": "segment", "session_id": "s1", "seq": 0, "wav_path": str(wav)}
        yield {"type": "finish", "session_id": "s1", "mode": "formatted"}
        yield {"type": "shutdown"}

    events, _ = run_messages(engine, requests())
    result = next(event for event in events if event["type"] == "result")
    # 補助ASRは推測で1回失敗し、確定時にもう1回呼ばれて成功する。整形へは補助の文が渡る。
    assert aux.real_calls == 2
    assert result["timings"].get("finalize.speculation_reused") is not True
    assert formatter.text_calls[-1].qwen_hypothesis == "本文です"


def test_speculation_discarded_when_speech_resumes_and_output_matches_baseline(tmp_path) -> None:
    """発話再開や末尾1サンプルの違いで音声が変わった場合、推測結果を捨てて推測なしと同じ結果を返す。"""
    audio_map = {
        "spec.wav": np.array([1.0, 2.0], dtype=np.float32),
        "final_resumed.wav": np.array([1.0, 2.0, 3.0], dtype=np.float32),
        "spec_trim.wav": np.array([1.0, 2.0, 0.0], dtype=np.float32),
    }

    class _ArrayKeyTranscriber:
        """音声配列の長さに対応した文を返し、呼び出された音声配列の履歴を記録する偽ASR。"""

        def __init__(self, texts_by_len: dict[int, str]) -> None:
            self.texts_by_len = texts_by_len
            self.seen_lengths: list[int] = []

        def transcribe(self, audio: np.ndarray, glossary_terms: list[Term] | None = None) -> Transcription:
            self.seen_lengths.append(len(audio))
            if len(audio) == 16000:
                return Transcription("warm-up")
            return Transcription(self.texts_by_len[len(audio)])

    glossary = [
        GlossaryEntry("Alpha", ("アルファ",)),
        GlossaryEntry("Beta", ("ベータ",)),
    ]
    base_primary = _ArrayKeyTranscriber({3: "ベータを使う"})
    base_aux = _ArrayKeyTranscriber({3: "Betaを使う"})
    base_formatter = FakeFormatter("Betaを使う。")
    base_engine = make_engine(
        tmp_path / "base",
        transcriber=base_primary,
        aux_transcriber=base_aux,
        formatter_kind="model",
        formatter=base_formatter,
        glossary=glossary,
        asr_accepts_glossary=True,
        formatter_input="d",
        audio_loader=lambda path: audio_map[path.name],
    )
    base_events, _ = run_messages(
        base_engine,
        [
            {"type": "start", "session_id": "s1"},
            {"type": "segment", "session_id": "s1", "seq": 0, "wav_path": "final_resumed.wav"},
            {"type": "finish", "session_id": "s1", "mode": "formatted"},
            {"type": "shutdown"},
        ],
    )

    spec_primary = _ArrayKeyTranscriber({2: "アルファだけ", 3: "ベータを使う"})
    spec_aux = _ArrayKeyTranscriber({2: "Alphaだけ", 3: "Betaを使う"})
    spec_formatter = FakeFormatter("Betaを使う。")
    spec_engine = make_engine(
        tmp_path / "spec",
        transcriber=spec_primary,
        aux_transcriber=spec_aux,
        formatter_kind="model",
        formatter=spec_formatter,
        glossary=glossary,
        asr_accepts_glossary=True,
        formatter_input="d",
        audio_loader=lambda path: audio_map[path.name],
    )

    def resumed_requests():
        yield {"type": "start", "session_id": "s1"}
        yield {"type": "speculate", "session_id": "s1", "seq": 0, "wav_path": "spec.wav"}
        spec_engine._jobs.join()
        yield {"type": "segment", "session_id": "s1", "seq": 0, "wav_path": "final_resumed.wav"}
        yield {"type": "finish", "session_id": "s1", "mode": "formatted"}
        # 要素数が同じでも末尾1要素の値が違う場合は再利用しないことも確認する。
        yield {"type": "start", "session_id": "s2"}
        yield {"type": "speculate", "session_id": "s2", "seq": 0, "wav_path": "spec_trim.wav"}
        spec_engine._jobs.join()
        yield {"type": "segment", "session_id": "s2", "seq": 0, "wav_path": "final_resumed.wav"}
        yield {"type": "finish", "session_id": "s2", "mode": "raw"}
        yield {"type": "shutdown"}

    spec_events, _ = run_messages(spec_engine, resumed_requests())

    base_result = next(event for event in base_events if event["type"] == "result")
    spec_result_s1 = next(
        event for event in spec_events if event["type"] == "result" and event["session_id"] == "s1"
    )
    spec_result_s2 = next(
        event for event in spec_events if event["type"] == "result" and event["session_id"] == "s2"
    )

    # 捨てた推測（Alpha）は確定時の出力・整形入力・用語選択へ一切混ざらない。
    # 先読み整形は s1 推測(index 1)・s1 確定(index 2)・s2 推測(index 3) で呼ばれ、s1 確定入力が基準と一致する。
    assert spec_result_s1["raw_text"] == base_result["raw_text"] == "ベータを使う"
    assert spec_result_s1["text"] == base_result["text"] == "Betaを使う。"
    assert len(spec_formatter.text_calls) == 4
    assert spec_formatter.text_calls[2] == base_formatter.text_calls[1]
    assert [e.surface for e in spec_formatter.glossary_calls[2]] == [
        e.surface for e in base_formatter.glossary_calls[1]
    ] == ["Beta"]
    assert spec_result_s1["timings"]["finalize.speculation_reused"] is False
    assert spec_result_s1["timings"]["finalize.speculation_saved_s"] == 0.0
    assert spec_result_s1["timings"]["finalize.speculation_format_reused"] is False
    assert spec_result_s1["timings"]["finalize.speculation_format_saved_s"] == 0.0
    assert spec_result_s2["timings"]["finalize.speculation_reused"] is False
    assert spec_result_s2["timings"]["finalize.speculation_saved_s"] == 0.0
    assert spec_result_s2["timings"]["finalize.speculation_format_reused"] is False
    assert spec_result_s2["timings"]["finalize.speculation_format_saved_s"] == 0.0


def test_in_flight_speculation_is_awaited_and_reused_when_finish_arrives(tmp_path) -> None:
    """推測の認識が走行中にsegmentとfinishが来た場合、完了を待って再利用し再認識しない。"""
    started = threading.Event()
    release = threading.Event()
    audio_samples = np.array([0.0, 0.25, -0.25], dtype=np.float32)

    class _BlockingTranscriber:
        """本番の認識開始をstartedで通知し、releaseが立つまで走行中状態を維持する偽ASR。"""

        def __init__(self) -> None:
            self.run_count = 0

        def transcribe(self, audio: np.ndarray, glossary_terms: list[Term] | None = None) -> Transcription:
            if len(audio) == 16000:
                return Transcription("warm-up")
            self.run_count += 1
            started.set()
            assert release.wait(timeout=2.0)
            return Transcription("走行中から再利用")

    transcriber = _BlockingTranscriber()
    engine = make_engine(
        tmp_path,
        transcriber=transcriber,
        formatter_kind="none",
        audio_loader=lambda _path: audio_samples.copy(),
    )

    def requests():
        yield {"type": "start", "session_id": "s1"}
        yield {"type": "speculate", "session_id": "s1", "seq": 0, "wav_path": "spec.wav"}
        assert started.wait(timeout=2.0)
        # 推測認識が走行中に、確定segmentとfinishを続けて投入する。
        time.sleep(0.02)
        yield {"type": "segment", "session_id": "s1", "seq": 0, "wav_path": "final.wav"}
        yield {"type": "finish", "session_id": "s1", "mode": "raw"}
        time.sleep(0.02)
        release.set()
        yield {"type": "shutdown"}

    events, _ = run_messages(engine, requests())
    result = next(event for event in events if event["type"] == "result")

    assert transcriber.run_count == 1
    assert result["raw_text"] == "走行中から再利用"
    assert result["text"] == "走行中から再利用"
    assert result["timings"]["finalize.speculation_reused"] is True
    assert result["timings"]["finalize.speculation_saved_s"] >= 0.015


def test_normal_segment_has_priority_over_speculation_and_replaces_stale_speculation(tmp_path) -> None:
    """通常区間を推測より優先して処理し、同一区間の待機中の古い推測は新しい推測で上書き破棄する。"""
    seg0_started = threading.Event()
    seg0_release = threading.Event()
    order: list[int] = []
    audio_map = {
        "seg0.wav": np.array([0.0], dtype=np.float32),
        "seg1.wav": np.array([1.0], dtype=np.float32),
        "spec2_old.wav": np.array([20.0], dtype=np.float32),
        "spec2_new.wav": np.array([21.0], dtype=np.float32),
        "seg2.wav": np.array([21.0], dtype=np.float32),
    }
    texts = {0: "区間0", 1: "区間1", 20: "古い推測2", 21: "新しい区間2"}

    class _OrderedTranscriber:
        """認識された音声IDの順番を記録し、ID=0だけ外部イベントで進行を止める偽ASR。"""

        def transcribe(self, audio: np.ndarray, glossary_terms: list[Term] | None = None) -> Transcription:
            if len(audio) == 16000:
                return Transcription("warm-up")
            audio_id = int(audio[0])
            order.append(audio_id)
            if audio_id == 0:
                seg0_started.set()
                assert seg0_release.wait(timeout=2.0)
            return Transcription(texts[audio_id])

    engine = make_engine(
        tmp_path,
        transcriber=_OrderedTranscriber(),
        audio_loader=lambda path: audio_map[path.name],
    )

    def requests():
        yield {"type": "start", "session_id": "s1"}
        yield {"type": "segment", "session_id": "s1", "seq": 0, "wav_path": "seg0.wav"}
        assert seg0_started.wait(timeout=2.0)
        # seg0走行中に、seq=2の古い推測→新しい推測→通常区間seg1の順で投入する。
        yield {"type": "speculate", "session_id": "s1", "seq": 2, "wav_path": "spec2_old.wav"}
        yield {"type": "speculate", "session_id": "s1", "seq": 2, "wav_path": "spec2_new.wav"}
        yield {"type": "segment", "session_id": "s1", "seq": 1, "wav_path": "seg1.wav"}
        seg0_release.set()
        engine._jobs.join()
        # spec2_newが完了した後に、同じ音声の確定seg2とfinishを送る。
        yield {"type": "segment", "session_id": "s1", "seq": 2, "wav_path": "seg2.wav"}
        yield {"type": "finish", "session_id": "s1", "mode": "raw"}
        yield {"type": "shutdown"}

    events, _ = run_messages(engine, requests())
    result = next(event for event in events if event["type"] == "result")

    # 処理順：seg0 → 優先されたseg1 → 最新推測spec2_new のみ。古い推測20は実行されず、seg2も再認識されない。
    assert order == [0, 1, 21]
    assert result["raw_text"] == "区間0区間1新しい区間2"
    assert result["timings"]["finalize.speculation_reused"] is True


def test_speculation_error_does_not_fail_session_and_disable_flag_skips_speculation(
    tmp_path, monkeypatch
) -> None:
    """推測時の失敗はセッションへ波及せず、推測無効フラグではspeculateを無視する。"""
    from voiceime.engine import __main__ as engine_main

    glossary_path = tmp_path / "glossary.jsonl"
    glossary_path.write_text('{"surface": "PyTorch", "readings": ["パイトーチ"]}\n', encoding="utf-8")
    history_path = tmp_path / "history.jsonl"

    # CLI引数は既定で推測有効、--no-speculateで無効になる。
    monkeypatch.setattr(
        "sys.argv",
        ["voiceime.engine", "--glossary", str(glossary_path), "--history", str(history_path)],
    )
    assert engine_main._arguments().speculate is True
    monkeypatch.setattr(
        "sys.argv",
        ["voiceime.engine", "--no-speculate", "--glossary", str(glossary_path), "--history", str(history_path)],
    )
    assert engine_main._arguments().speculate is False

    # 1) 推測用の音声読み込みで例外が起きても、確定segmentで正常に結果が返る。
    def flaky_loader(path: Path) -> np.ndarray:
        if path.name == "broken_spec.wav":
            raise OSError("推測WAVを読めない")
        return np.array([0], dtype=np.float32)

    error_engine = make_engine(
        tmp_path / "err",
        transcriber=FakeTranscriber({0: "正常に認識"}),
        audio_loader=flaky_loader,
    )

    def error_requests():
        yield {"type": "start", "session_id": "s1"}
        yield {"type": "speculate", "session_id": "s1", "seq": 0, "wav_path": "broken_spec.wav"}
        error_engine._jobs.join()
        yield {"type": "segment", "session_id": "s1", "seq": 0, "wav_path": "0.wav"}
        yield {"type": "finish", "session_id": "s1", "mode": "raw"}
        yield {"type": "shutdown"}

    err_events, _ = run_messages(error_engine, error_requests())
    assert [event for event in err_events if event["type"] == "error"] == []
    err_result = next(event for event in err_events if event["type"] == "result")
    assert err_result["raw_text"] == "正常に認識"
    assert err_result["timings"]["finalize.speculation_reused"] is False

    # 2) enable_speculation=False では speculate を受けても認識を走らせず、timingsも従来どおり。
    disabled_transcriber = FakeTranscriber({0: "無効時は通常のみ"})
    disabled_engine = make_engine(
        tmp_path / "disabled",
        transcriber=disabled_transcriber,
        audio_loader=lambda _path: np.array([0], dtype=np.float32),
        enable_speculation=False,
    )
    disabled_events, _ = run_messages(
        disabled_engine,
        [
            {"type": "start", "session_id": "s1"},
            {"type": "speculate", "session_id": "s1", "seq": 0, "wav_path": "spec.wav"},
            {"type": "segment", "session_id": "s1", "seq": 0, "wav_path": "0.wav"},
            {"type": "finish", "session_id": "s1", "mode": "raw"},
            {"type": "shutdown"},
        ],
    )
    disabled_result = next(event for event in disabled_events if event["type"] == "result")
    assert disabled_result["raw_text"] == "無効時は通常のみ"
    assert len(disabled_transcriber.calls) == 2  # warm-up + 確定segmentのみ
    assert "finalize.speculation_reused" not in disabled_result["timings"]
    assert "finalize.speculation_saved_s" not in disabled_result["timings"]


def test_newer_speculation_invalidates_in_flight_older_speculation(tmp_path) -> None:
    """走行中の古い推測の間に同じ区間の新しい推測が届いた場合、古い結果を捨てて新しい推測を使う。"""
    old_started = threading.Event()
    old_release = threading.Event()
    seen_ids: list[int] = []
    audio_map = {
        "spec_old.wav": np.array([1.0], dtype=np.float32),
        "spec_new.wav": np.array([2.0], dtype=np.float32),
        "final.wav": np.array([2.0], dtype=np.float32),
    }

    class _TwoGenerationTranscriber:
        """ID=1の走行中に外部から新世代を投入できるようにし、呼び出し履歴を記録する偽ASR。"""

        def transcribe(self, audio: np.ndarray, glossary_terms: list[Term] | None = None) -> Transcription:
            if len(audio) == 16000:
                return Transcription("warm-up")
            audio_id = int(audio[0])
            seen_ids.append(audio_id)
            if audio_id == 1:
                old_started.set()
                assert old_release.wait(timeout=2.0)
                return Transcription("古い推測")
            return Transcription("新しい推測")

    engine = make_engine(
        tmp_path,
        transcriber=_TwoGenerationTranscriber(),
        audio_loader=lambda path: audio_map[path.name],
    )

    def requests():
        yield {"type": "start", "session_id": "s1"}
        yield {"type": "speculate", "session_id": "s1", "seq": 0, "wav_path": "spec_old.wav"}
        assert old_started.wait(timeout=2.0)
        # 古い推測が走行中に、発話再開後の新しい推測が届く。
        yield {"type": "speculate", "session_id": "s1", "seq": 0, "wav_path": "spec_new.wav"}
        old_release.set()
        engine._jobs.join()
        yield {"type": "segment", "session_id": "s1", "seq": 0, "wav_path": "final.wav"}
        yield {"type": "finish", "session_id": "s1", "mode": "raw"}
        yield {"type": "shutdown"}

    events, _ = run_messages(engine, requests())
    result = next(event for event in events if event["type"] == "result")

    assert seen_ids == [1, 2]
    assert result["raw_text"] == "新しい推測"
    assert result["timings"]["finalize.speculation_reused"] is True


@pytest.mark.parametrize("formatter_context", [0, 2])
def test_speculative_format_reused_without_rerun_and_preserves_candidates(
    tmp_path, formatter_context
) -> None:
    """先読みASRから先読み整形まで完了すれば、finish時に再整形せず同じ結果・候補語・計測値を返す。

    startで渡した文脈の語（context_text）と整形へ渡す文脈の文は先読みと確定で変わらないため、再利用を妨げない。
    """
    from voiceime.asr.base import load_audio

    glossary = [
        GlossaryEntry("Horovod", ("ホロヴォド",)),
        GlossaryEntry("PyTorch", ("パイトーチ",)),
    ]
    pcm_samples = [1200] * 160 + [0] * 320
    spec_wav = tmp_path / "s1-0-spec.wav"
    final_wav = tmp_path / "s1-0.wav"
    _write_pcm_wav(spec_wav, pcm_samples)
    _write_pcm_wav(final_wav, pcm_samples)

    class _TwoPassTranscriber:
        """ヒントの有無で1回目と2回目の認識文を返す偽ASR。"""

        def __init__(self, first_text: str, second_text: str) -> None:
            self.first_text = first_text
            self.second_text = second_text

        def transcribe(self, audio: np.ndarray, glossary_terms: list[Term] | None = None) -> Transcription:
            if len(audio) == 16000:
                return Transcription("warm-up")
            return Transcription(self.first_text if glossary_terms is None else self.second_text)

    class _DelayedFormatter(FakeFormatter):
        """本番整形だけ一定時間待つ偽整形器。"""

        def __init__(self, text: str, delay_s: float = 0.0) -> None:
            super().__init__(text)
            self.delay_s = delay_s

        def format(self, raw_text: str | FormatterInput, glossary: list[GlossaryEntry]):
            if self.delay_s and raw_text != "音声入力":
                time.sleep(self.delay_s)
            return super().format(raw_text, glossary)

    # 基準：先読みなし
    base_formatter = _DelayedFormatter("PyTorchでHorovodを使う。")
    base_engine = make_engine(
        tmp_path / "base",
        transcriber=_TwoPassTranscriber("パイトーチでホロヴォドを使う", "PyTorchでHorovodを使う"),
        aux_transcriber=_TwoPassTranscriber("PyTorchでHorovodを使う", "PyTorchでHorovodを使う"),
        formatter_kind="model",
        formatter=base_formatter,
        glossary=glossary,
        asr_accepts_glossary=True,
        asr_hint_format="surface-reading",
        two_pass_policy="segment-merge",
        formatter_input="d",
        audio_loader=load_audio,
        formatter_context=formatter_context,
    )
    base_events, _ = run_messages(
        base_engine,
        [
            {"type": "start", "session_id": "s1", "screen_text": "PyTorch", "context_text": "Horovod"},
            {"type": "segment", "session_id": "s1", "seq": 0, "wav_path": str(final_wav)},
            {"type": "finish", "session_id": "s1", "mode": "formatted"},
            {"type": "shutdown"},
        ],
    )

    # 比較対象：先読みASR + 先読み整形を完了させてから segment と finish を送る
    spec_formatter = _DelayedFormatter("PyTorchでHorovodを使う。", delay_s=0.02)
    spec_engine = make_engine(
        tmp_path / "spec",
        transcriber=_TwoPassTranscriber("パイトーチでホロヴォドを使う", "PyTorchでHorovodを使う"),
        aux_transcriber=_TwoPassTranscriber("PyTorchでHorovodを使う", "PyTorchでHorovodを使う"),
        formatter_kind="model",
        formatter=spec_formatter,
        glossary=glossary,
        asr_accepts_glossary=True,
        asr_hint_format="surface-reading",
        two_pass_policy="segment-merge",
        formatter_input="d",
        audio_loader=load_audio,
        formatter_context=formatter_context,
    )
    calls_before_finish: list[int] = []

    def requests():
        yield {"type": "start", "session_id": "s1", "screen_text": "PyTorch", "context_text": "Horovod"}
        yield {"type": "speculate", "session_id": "s1", "seq": 0, "wav_path": str(spec_wav)}
        spec_engine._jobs.join()
        calls_before_finish.append(spec_formatter.calls)
        yield {"type": "segment", "session_id": "s1", "seq": 0, "wav_path": str(final_wav)}
        yield {"type": "finish", "session_id": "s1", "mode": "formatted"}
        yield {"type": "shutdown"}

    spec_events, _ = run_messages(spec_engine, requests())

    base_result = next(event for event in base_events if event["type"] == "result")
    spec_result = next(event for event in spec_events if event["type"] == "result")

    # warm-up(1) + 先読み整形(1) の2回だけで、finish 時の追加呼び出しは無い。
    assert calls_before_finish == [2]
    assert spec_formatter.calls == 2
    assert spec_result["raw_text"] == base_result["raw_text"] == "PyTorchでHorovodを使う"
    assert spec_result["text"] == base_result["text"] == "PyTorchでHorovodを使う。"
    assert spec_result["format_ok"] is True
    assert spec_result["format_latency_s"] == 0.0
    assert base_engine._last_utterance is not None
    assert spec_engine._last_utterance is not None
    assert spec_engine._last_utterance.candidates == base_engine._last_utterance.candidates == (
        "PyTorch",
        "Horovod",
    )
    assert spec_result["timings"]["finalize.speculation_reused"] is True
    assert spec_result["timings"]["finalize.speculation_format_reused"] is True
    assert spec_result["timings"]["finalize.speculation_format_saved_s"] >= 0.015
    assert "finalize.format_model" in spec_result["timings"]
    assert "finalize.speculation_format_reused" not in base_result["timings"]
    assert "finalize.speculation_format_saved_s" not in base_result["timings"]
    # 文脈ありの場合は、先読み整形にも確定時と同じ文脈（アプリ名が無いのでcontext_textだけ）を渡している。
    expected_context = "Horovod" if formatter_context else None
    assert spec_formatter.text_calls[-1].context == expected_context
    assert base_formatter.text_calls[-1].context == expected_context
    spec_history = json.loads((tmp_path / "spec" / "history.jsonl").read_text(encoding="utf-8"))
    assert spec_history["formatter_context"] == expected_context


def test_speculative_format_discarded_when_speech_changes_and_reformatted(tmp_path) -> None:
    """発話が続いて音声またはテキストが変わった場合は先読み整形を破棄し、通常どおり再整形する。"""
    audio_map = {
        "spec.wav": np.array([1.0, 2.0], dtype=np.float32),
        "final.wav": np.array([1.0, 2.0, 3.0], dtype=np.float32),
        "spec_almost.wav": np.array([10.0], dtype=np.float32),
        "final_plus_one_char.wav": np.array([11.0], dtype=np.float32),
    }

    class _EchoFormatter:
        """入力文に句点を付けて返し、呼び出し履歴を記録する偽整形器。"""

        def __init__(self) -> None:
            self.calls = 0
            self.inputs: list[str | FormatterInput] = []

        def format(self, raw_text: str | FormatterInput, glossary: list[GlossaryEntry]):
            self.calls += 1
            self.inputs.append(raw_text)
            text = raw_text.combined_text if isinstance(raw_text, FormatterInput) else raw_text
            return f"{text}。"

    glossary = [
        GlossaryEntry("Alpha", ("アルファ",)),
        GlossaryEntry("Beta", ("ベータ",)),
    ]
    transcriber = FakeTranscriber(
        {
            1: "アルファを使う",
            10: "ベータを使う",
            11: "ベータを使うよ",
        }
    )

    class _MapTranscriber:
        """音声配列の要素数と先頭値で認識文を切り替える偽ASR。"""

        def transcribe(self, audio: np.ndarray, glossary_terms: list[Term] | None = None) -> Transcription:
            if len(audio) == 16000:
                return Transcription("warm-up")
            if len(audio) == 3:
                return Transcription("ベータを使う")
            return transcriber.transcribe(audio, glossary_terms)

    formatter = _EchoFormatter()
    engine = make_engine(
        tmp_path,
        transcriber=_MapTranscriber(),
        formatter_kind="model",
        formatter=formatter,
        glossary=glossary,
        audio_loader=lambda path: audio_map[path.name],
    )
    calls_after_spec: list[int] = []

    def requests():
        # 1) 発話再開で音声と認識文が変わったケース
        yield {"type": "start", "session_id": "s1"}
        yield {"type": "speculate", "session_id": "s1", "seq": 0, "wav_path": "spec.wav"}
        engine._jobs.join()
        calls_after_spec.append(formatter.calls)
        yield {"type": "segment", "session_id": "s1", "seq": 0, "wav_path": "final.wav"}
        yield {"type": "finish", "session_id": "s1", "mode": "formatted"}
        # 2) 1文字だけ違うケースでも先読み整形を破棄して再整形する
        yield {"type": "start", "session_id": "s2"}
        yield {"type": "speculate", "session_id": "s2", "seq": 0, "wav_path": "spec_almost.wav"}
        engine._jobs.join()
        yield {"type": "segment", "session_id": "s2", "seq": 0, "wav_path": "final_plus_one_char.wav"}
        yield {"type": "finish", "session_id": "s2", "mode": "formatted"}
        yield {"type": "shutdown"}

    events, _ = run_messages(engine, requests())
    result_s1 = next(event for event in events if event["type"] == "result" and event["session_id"] == "s1")
    result_s2 = next(event for event in events if event["type"] == "result" and event["session_id"] == "s2")

    assert calls_after_spec == [2]  # warm-up + s1 先読み整形
    # warm-up(1) + s1先読み(1) + s1再整形(1) + s2先読み(1) + s2再整形(1) = 5
    assert formatter.calls == 5
    assert result_s1["raw_text"] == "ベータを使う"
    assert result_s1["text"] == "ベータを使う。"
    assert result_s1["format_ok"] is True
    assert result_s1["timings"]["finalize.speculation_format_reused"] is False
    assert result_s1["timings"]["finalize.speculation_format_saved_s"] == 0.0
    assert result_s2["raw_text"] == "ベータを使うよ"
    assert result_s2["text"] == "ベータを使うよ。"
    assert result_s2["timings"]["finalize.speculation_format_reused"] is False
    assert result_s2["timings"]["finalize.speculation_format_saved_s"] == 0.0
    assert engine._last_utterance is not None
    assert engine._last_utterance.candidates == ("Beta",)
    # 再利用できなかった理由（認識文が変わった）が履歴に残る。
    history = [json.loads(line) for line in engine.history_path.read_text(encoding="utf-8").splitlines()]
    misses = {row["session_id"]: row["speculation_format_miss"] for row in history}
    assert misses == {"s1": "raw_text", "s2": "raw_text"}


def test_speculative_format_multi_segment_reuses_combined_result(tmp_path) -> None:
    """区間0が確定済みで区間1を先読みした場合、結合結果の先読み整形がfinish時にそのまま再利用される。"""
    glossary = [
        GlossaryEntry("PyTorch", ("パイトーチ",)),
        GlossaryEntry("Horovod", ("ホロヴォド",)),
    ]
    audio_map = {
        "seg0.wav": np.array([0.0, 0.5], dtype=np.float32),
        "spec1.wav": np.array([1.0, 0.5], dtype=np.float32),
        "seg1.wav": np.array([1.0, 0.5], dtype=np.float32),
    }

    class _SegmentTranscriber:
        """区間IDごとにヒントあり/なしの認識文を返す偽ASR。"""

        def __init__(self, first_texts: dict[int, str], second_texts: dict[int, str]) -> None:
            self.first_texts = first_texts
            self.second_texts = second_texts

        def transcribe(self, audio: np.ndarray, glossary_terms: list[Term] | None = None) -> Transcription:
            if len(audio) == 16000:
                return Transcription("warm-up")
            seg_id = int(audio[0])
            table = self.first_texts if glossary_terms is None else self.second_texts
            return Transcription(table[seg_id])

    primary_first = {0: "パイトーチで", 1: "ホロヴォドを使う"}
    primary_second = {0: "PyTorchで", 1: "Horovodを使う"}
    aux_texts = {0: "PyTorchで", 1: "Horovodを使う"}

    base_formatter = FakeFormatter("PyTorchでHorovodを使う。")
    base_engine = make_engine(
        tmp_path / "base",
        transcriber=_SegmentTranscriber(primary_first, primary_second),
        aux_transcriber=_SegmentTranscriber(aux_texts, aux_texts),
        formatter_kind="model",
        formatter=base_formatter,
        glossary=glossary,
        asr_accepts_glossary=True,
        asr_hint_format="surface-reading",
        two_pass_policy="segment-merge",
        formatter_input="d",
        audio_loader=lambda path: audio_map[path.name].copy(),
    )
    base_events, _ = run_messages(
        base_engine,
        [
            {"type": "start", "session_id": "s1"},
            {"type": "segment", "session_id": "s1", "seq": 0, "wav_path": "seg0.wav"},
            {"type": "segment", "session_id": "s1", "seq": 1, "wav_path": "seg1.wav"},
            {"type": "finish", "session_id": "s1", "mode": "formatted"},
            {"type": "shutdown"},
        ],
    )

    spec_formatter = FakeFormatter("PyTorchでHorovodを使う。")
    spec_engine = make_engine(
        tmp_path / "spec",
        transcriber=_SegmentTranscriber(primary_first, primary_second),
        aux_transcriber=_SegmentTranscriber(aux_texts, aux_texts),
        formatter_kind="model",
        formatter=spec_formatter,
        glossary=glossary,
        asr_accepts_glossary=True,
        asr_hint_format="surface-reading",
        two_pass_policy="segment-merge",
        formatter_input="d",
        audio_loader=lambda path: audio_map[path.name].copy(),
    )
    calls_before_seg1: list[int] = []

    def requests():
        yield {"type": "start", "session_id": "s1"}
        yield {"type": "segment", "session_id": "s1", "seq": 0, "wav_path": "seg0.wav"}
        spec_engine._jobs.join()
        yield {"type": "speculate", "session_id": "s1", "seq": 1, "wav_path": "spec1.wav"}
        spec_engine._jobs.join()
        calls_before_seg1.append(spec_formatter.calls)
        yield {"type": "segment", "session_id": "s1", "seq": 1, "wav_path": "seg1.wav"}
        yield {"type": "finish", "session_id": "s1", "mode": "formatted"}
        yield {"type": "shutdown"}

    spec_events, _ = run_messages(spec_engine, requests())
    base_result = next(event for event in base_events if event["type"] == "result")
    spec_result = next(event for event in spec_events if event["type"] == "result")

    assert calls_before_seg1 == [2]
    assert spec_formatter.calls == 2
    assert spec_formatter.text_calls == base_formatter.text_calls
    assert spec_result["raw_text"] == base_result["raw_text"] == "PyTorchでHorovodを使う"
    assert spec_result["text"] == base_result["text"] == "PyTorchでHorovodを使う。"
    assert spec_result["format_latency_s"] == 0.0
    assert spec_result["timings"]["finalize.speculation_reused"] is True
    assert spec_result["timings"]["finalize.speculation_format_reused"] is True
    assert spec_result["timings"]["finalize.speculation_format_saved_s"] > 0.0
    assert base_engine._last_utterance is not None
    assert spec_engine._last_utterance is not None
    assert spec_engine._last_utterance.candidates == base_engine._last_utterance.candidates == (
        "PyTorch",
        "Horovod",
    )


def test_speculative_format_ignored_when_finished_in_raw_mode(tmp_path) -> None:
    """先読み整形が完了していても、mode=raw で finish されたら先読み整形結果を使わず raw_text を返す。"""
    audio = np.array([0.0, 0.25], dtype=np.float32)
    formatter = FakeFormatter("整形済みテキスト。")
    engine = make_engine(
        tmp_path,
        transcriber=FakeTranscriber({0: "生のテキスト"}),
        formatter_kind="model",
        formatter=formatter,
        glossary=[GlossaryEntry("PyTorch", ("パイトーチ",))],
        audio_loader=lambda _path: audio.copy(),
    )
    calls_before_finish: list[int] = []

    def requests():
        yield {"type": "start", "session_id": "s1"}
        yield {"type": "speculate", "session_id": "s1", "seq": 0, "wav_path": "spec.wav"}
        engine._jobs.join()
        calls_before_finish.append(formatter.calls)
        yield {"type": "segment", "session_id": "s1", "seq": 0, "wav_path": "final.wav"}
        yield {"type": "finish", "session_id": "s1", "mode": "raw"}
        yield {"type": "shutdown"}

    events, _ = run_messages(engine, requests())
    result = next(event for event in events if event["type"] == "result")

    assert calls_before_finish == [2]  # warm-up + 先読み整形
    assert formatter.calls == 2  # finish 時の追加整形なし
    assert result["raw_text"] == "生のテキスト"
    assert result["text"] == "生のテキスト"
    assert result["format_ok"] is True
    assert result["format_latency_s"] == 0.0
    assert engine._last_utterance is not None
    assert engine._last_utterance.candidates == ()
    assert result["timings"]["finalize.speculation_reused"] is True
    assert result["timings"]["finalize.speculation_format_reused"] is False
    assert result["timings"]["finalize.speculation_format_saved_s"] == 0.0


def test_speculative_format_invalidation_on_new_generation_cancel_and_silence(tmp_path) -> None:
    """新世代推測の到着・キャンセル・無音テキストで古い先読み整形が確実に破棄または抑止される。"""
    old_fmt_started = threading.Event()
    old_fmt_release = threading.Event()

    class _BlockingFormatter:
        """1回目の本番整形だけ外部イベントで止め、入力文に応じた整形結果を返す偽整形器。"""

        def __init__(self) -> None:
            self.calls = 0
            self.seen_texts: list[str] = []

        def format(self, raw_text: str | FormatterInput, glossary: list[GlossaryEntry]):
            self.calls += 1
            text = raw_text.combined_text if isinstance(raw_text, FormatterInput) else raw_text
            self.seen_texts.append(text)
            if text == "古い文":
                old_fmt_started.set()
                assert old_fmt_release.wait(timeout=2.0)
            return f"{text}。"

    audio_map = {
        "old.wav": np.array([1.0], dtype=np.float32),
        "new.wav": np.array([2.0], dtype=np.float32),
        "silence.wav": np.array([3.0], dtype=np.float32),
    }
    formatter = _BlockingFormatter()
    engine = make_engine(
        tmp_path,
        transcriber=FakeTranscriber({1: "古い文", 2: "新しい文", 3: "..."}),
        formatter_kind="model",
        formatter=formatter,
        audio_loader=lambda path: audio_map[path.name].copy(),
    )

    def requests():
        # 1) 古い先読み整形が走行中に同じ区間の新世代推測が届くと、古い整形を捨てて新世代を再利用する。
        yield {"type": "start", "session_id": "s1"}
        yield {"type": "speculate", "session_id": "s1", "seq": 0, "wav_path": "old.wav"}
        assert old_fmt_started.wait(timeout=2.0)
        yield {"type": "speculate", "session_id": "s1", "seq": 0, "wav_path": "new.wav"}
        old_fmt_release.set()
        engine._jobs.join()
        yield {"type": "segment", "session_id": "s1", "seq": 0, "wav_path": "new.wav"}
        yield {"type": "finish", "session_id": "s1", "mode": "formatted"}
        # 2) 先読み整形後にキャンセルされたセッションはキャッシュごと破棄され、result を出さない。
        yield {"type": "start", "session_id": "s2"}
        yield {"type": "speculate", "session_id": "s2", "seq": 0, "wav_path": "new.wav"}
        engine._jobs.join()
        yield {"type": "cancel", "session_id": "s2"}
        # 3) 英数字・文字が無い無音テキストでは先読み整形を実行しない。
        yield {"type": "start", "session_id": "s3"}
        yield {"type": "speculate", "session_id": "s3", "seq": 0, "wav_path": "silence.wav"}
        engine._jobs.join()
        yield {"type": "segment", "session_id": "s3", "seq": 0, "wav_path": "silence.wav"}
        yield {"type": "finish", "session_id": "s3", "mode": "formatted"}
        yield {"type": "shutdown"}

    events, _ = run_messages(engine, requests())
    results = {event["session_id"]: event for event in events if event["type"] == "result"}

    assert set(results) == {"s1", "s3"}
    assert results["s1"]["text"] == "新しい文。"
    assert results["s1"]["timings"]["finalize.speculation_format_reused"] is True
    assert results["s3"]["text"] == ""
    assert results["s3"]["timings"]["finalize.speculation_format_reused"] is False
    # 呼び出しは warm-up + s1(old) + s1(new) + s2(new) の4回だけ。s1 finish と s3 では呼ばれない。
    assert formatter.seen_texts == ["音声入力", "古い文", "新しい文", "新しい文"]


class _WarmCountingTranscriber(FakeTranscriber):
    """1秒の無音（起動時のwarm-upと読み戻し）での呼び出し回数を数える偽ASR。"""

    def __init__(self, *args, fail_warm: bool = False, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self.warm_calls = 0
        self.warm_audio: list[bytes] = []
        self.preload_calls = 0
        self.fail_warm = fail_warm

    def preload(self) -> None:
        """重みの先読みの回数を数える。"""
        self.preload_calls += 1
        if self.fail_warm:
            raise RuntimeError("先読みの失敗")

    def transcribe(self, audio: np.ndarray, glossary: list[Term] | None = None) -> Transcription:
        if len(audio) == 16000:
            self.warm_calls += 1
            self.warm_audio.append(audio.tobytes())
            if self.fail_warm and self.warm_calls > 1:
                raise RuntimeError("読み戻しの失敗")
        return super().transcribe(audio, glossary)


def _prewarm_run(tmp_path: Path, idle_s: float, *, enable: bool = True, fail_warm: bool = False):
    """起動のwarm-upの後に時計を idle_s 進めて1回録音し、(結果, 主ASR, 補助ASR, 整形器) を返す。"""
    now = [0.0]
    primary = _WarmCountingTranscriber({0: "パイトーチ"}, fail_warm=fail_warm)
    aux = _WarmCountingTranscriber({0: "PyTorch"})
    formatter = FakeFormatter("PyTorch。")
    engine = make_engine(
        tmp_path,
        transcriber=primary,
        aux_transcriber=aux,
        formatter_kind="model",
        formatter=formatter,
        formatter_input="d",
        enable_prewarm=enable,
        clock=lambda: now[0],
    )

    def requests():
        now[0] += idle_s
        yield {"type": "start", "session_id": "s1"}
        engine._jobs.join()
        yield {"type": "segment", "session_id": "s1", "seq": 0, "wav_path": "0.wav"}
        yield {"type": "finish", "session_id": "s1", "mode": "formatted"}
        yield {"type": "shutdown"}

    events, _ = run_messages(engine, requests())
    result = next(event for event in events if event["type"] == "result")
    return result, primary, aux, formatter


def test_prewarm_runs_only_after_idle_and_keeps_output(tmp_path) -> None:
    """前回の使用から60秒以上たった録音開始でだけ各モデルを1回ずつ読み戻し、結果の文は変えない。"""
    warm, w_primary, w_aux, w_formatter = _prewarm_run(tmp_path / "idle", 61.0)
    cold, c_primary, c_aux, c_formatter = _prewarm_run(tmp_path / "busy", 59.0)
    off, o_primary, _, _ = _prewarm_run(tmp_path / "off", 61.0, enable=False)
    # 起動時に加えて、アイドル後だけ各モデルの読み戻しが1回ある。
    assert (w_primary.warm_calls, w_aux.warm_calls, w_formatter.calls) == (2, 2, 3)
    assert (c_primary.warm_calls, c_aux.warm_calls, c_formatter.calls) == (1, 1, 2)
    assert o_primary.warm_calls == 1
    # 重みの先読みも、アイドル後だけ1回ずつ走る。
    assert (w_primary.preload_calls, w_aux.preload_calls) == (1, 1)
    assert (c_primary.preload_calls, c_aux.preload_calls, o_primary.preload_calls) == (0, 0, 0)
    assert (warm["raw_text"], warm["text"]) == (cold["raw_text"], cold["text"]) == (off["raw_text"], off["text"])
    prewarm_keys = {key for key in warm["timings"] if key.startswith("prewarm.")}
    assert prewarm_keys == {
        "prewarm.asr_preload",
        "prewarm.asr_first_pass",
        "prewarm.asr_aux",
        "prewarm.asr_parallel",
        "prewarm.format_model",
    }
    assert not any(key.startswith("prewarm.") for key in cold["timings"])
    assert not any(key.startswith("prewarm.") for key in off["timings"])


def test_repeated_prewarm_uses_different_silence(tmp_path) -> None:
    """発話を挟まずに読み戻しが続いても、主ASRが前回の結果を使い回さないよう毎回違う無音を渡す。"""
    now = [0.0]
    primary = _WarmCountingTranscriber()
    engine = make_engine(tmp_path, transcriber=primary, clock=lambda: now[0])

    def requests():
        for _ in range(2):
            now[0] += 61.0
            yield {"type": "prewarm"}
            engine._jobs.join()

    run_messages(engine, requests())
    assert primary.warm_calls == 3
    assert len(set(primary.warm_audio)) == 3


def test_prewarm_reloads_formatter_weights_before_formatting(tmp_path) -> None:
    """読み戻しでは、整形モデルの重みを読み直してから1回整形する。"""
    now = [0.0]
    order: list[str] = []

    class ReloadableFormatter(FakeFormatter):
        """呼び出しの順番を記録する。"""

        def reload_weights(self) -> None:
            """読み直しを記録する。"""
            order.append("reload")

        def format(self, raw_text, glossary):
            """整形を記録する。"""
            order.append("format")
            return super().format(raw_text, glossary)

    engine = make_engine(
        tmp_path, formatter_kind="model", formatter=ReloadableFormatter("PyTorch。"), clock=lambda: now[0]
    )

    def requests():
        now[0] += 61.0
        yield {"type": "prewarm"}
        engine._jobs.join()

    run_messages(engine, requests())
    assert order == ["format", "reload", "format"]


def test_prewarm_failure_does_not_affect_session(tmp_path) -> None:
    """読み戻しが失敗しても、セッションの結果は普段どおり返る。"""
    result, _, _, _ = _prewarm_run(tmp_path, 120.0, fail_warm=True)
    assert result["raw_text"] == "パイトーチ"
    assert result["text"] == "PyTorch。"


@pytest.mark.parametrize("enable", [True, False])
def test_wake_prewarm_only_runs_once_after_idle_and_before_recording(tmp_path, enable) -> None:
    """復帰の要求が続いても録音前に一度だけ準備し、録音や履歴を作らない。"""
    now = [0.0]
    primary = _WarmCountingTranscriber({0: "パイトーチ"})
    auxiliary = _WarmCountingTranscriber({0: "PyTorch"})
    formatter = FakeFormatter("PyTorch。")
    engine = make_engine(
        tmp_path, transcriber=primary, aux_transcriber=auxiliary,
        formatter_kind="model", formatter=formatter, formatter_input="d",
        enable_prewarm=enable, clock=lambda: now[0],
    )

    def requests():
        now[0] = 59.0
        yield {"type": "prewarm"}
        engine._jobs.join()
        assert primary.warm_calls == 1

        now[0] = 61.0
        yield {"type": "prewarm"}
        yield {"type": "prewarm"}
        engine._jobs.join()
        assert primary.warm_calls == auxiliary.warm_calls == 1 + enable
        assert formatter.calls == 1 + enable
        assert not engine._sessions
        assert engine.history_path.stat().st_size == 0

        yield {"type": "start", "session_id": "s1"}
        now[0] += 61.0
        yield {"type": "prewarm"}
        engine._jobs.join()
        assert primary.warm_calls == 1 + enable
        yield {"type": "segment", "session_id": "s1", "seq": 0, "wav_path": "0.wav"}
        yield {"type": "finish", "session_id": "s1", "mode": "formatted"}
        yield {"type": "shutdown"}

    events, _ = run_messages(engine, requests())
    assert [event["type"] for event in events] == ["ready", "partial", "result"]
    assert events[0]["supports_prewarm"] is enable
    assert events[-1]["raw_text"] == "パイトーチ" and events[-1]["text"] == "PyTorch。"
    assert not any(key.startswith("prewarm.") for key in events[-1]["timings"])


def test_idle_prewarm_runs_asrs_together_and_skips_formatter_when_audio_arrives(tmp_path) -> None:
    """両ASRの準備が同時に進み、短い発話が届いたら整形器を実音声の結果にだけ使う。"""
    now = [0.0]
    primary_started = threading.Event()
    auxiliary_started = threading.Event()
    release = threading.Event()

    class BlockingWarmTranscriber(_WarmCountingTranscriber):
        """アイドル後の準備だけ停止し、どのモデルが動き始めたかを知らせる。"""

        def __init__(self, text: str, started: threading.Event) -> None:
            super().__init__({0: text})
            self.started = started

        def transcribe(self, audio: np.ndarray, glossary: list[Term] | None = None) -> Transcription:
            """準備は両モデルが始まって実音声を投入できるまで待つ。"""
            result = super().transcribe(audio, glossary)
            if len(audio) == 16000 and self.warm_calls == 2:
                self.started.set()
                assert release.wait(timeout=5.0)
            return result

    formatter = FakeFormatter("PyTorch。")
    engine = make_engine(
        tmp_path,
        transcriber=BlockingWarmTranscriber("パイトーチ", primary_started),
        aux_transcriber=BlockingWarmTranscriber("PyTorch", auxiliary_started),
        formatter_kind="model",
        formatter=formatter,
        formatter_input="d",
        clock=lambda: now[0],
    )

    def requests():
        now[0] += 61.0
        yield {"type": "start", "session_id": "s1"}
        try:
            assert primary_started.wait(timeout=2.0)
            assert auxiliary_started.wait(timeout=2.0)
            yield {"type": "segment", "session_id": "s1", "seq": 0, "wav_path": "0.wav"}
            yield {"type": "finish", "session_id": "s1", "mode": "formatted"}
        finally:
            release.set()

    events, _ = run_messages(engine, requests())
    result = next(event for event in events if event["type"] == "result")
    assert result["raw_text"] == "パイトーチ" and result["text"] == "PyTorch。"
    assert result["timings"]["prewarm.asr_parallel"] > 0
    assert "prewarm.format_model" not in result["timings"]
    assert formatter.calls == 2


def test_idle_prewarm_loads_formatter_alongside_asrs(tmp_path) -> None:
    """並行の読み戻しでは、ASRの準備中に音声が届いても整形器の準備を飛ばさず、認識はその完了を待たない。"""
    now = [0.0]
    warm_started = threading.Event()
    release = threading.Event()
    recognized = threading.Event()

    class RecordingTranscriber(_WarmCountingTranscriber):
        """実音声の認識が終わったことを知らせる。"""

        def transcribe(self, audio: np.ndarray, glossary: list[Term] | None = None) -> Transcription:
            """準備用の無音以外を認識したら合図を出す。"""
            result = super().transcribe(audio, glossary)
            if len(audio) != 16000:
                recognized.set()
            return result

    class BlockingWarmFormatter(FakeFormatter):
        """アイドル後の準備だけ停止し、準備中に実際の整形が重ならないことを確かめる。"""

        active = 0

        def format(self, asr_text, glossary):
            """2回目の呼び出し（読み戻し）は合図まで待つ。"""
            self.active += 1
            assert self.active == 1
            try:
                result = super().format(asr_text, glossary)
                if self.calls == 2:
                    warm_started.set()
                    assert release.wait(timeout=5.0)
                return result
            finally:
                self.active -= 1

    formatter = BlockingWarmFormatter("PyTorch。")
    engine = make_engine(
        tmp_path,
        transcriber=RecordingTranscriber({0: "パイトーチ"}),
        aux_transcriber=_WarmCountingTranscriber({0: "PyTorch"}),
        formatter_kind="model",
        formatter=formatter,
        formatter_input="d",
        parallel_formatter_prewarm=True,
        clock=lambda: now[0],
    )

    def requests():
        now[0] += 61.0
        yield {"type": "start", "session_id": "s1"}
        try:
            assert warm_started.wait(timeout=2.0)
            yield {"type": "segment", "session_id": "s1", "seq": 0, "wav_path": "0.wav"}
            yield {"type": "finish", "session_id": "s1", "mode": "formatted"}
            assert recognized.wait(timeout=2.0)
        finally:
            release.set()

    events, _ = run_messages(engine, requests())
    result = next(event for event in events if event["type"] == "result")
    assert result["raw_text"] == "パイトーチ" and result["text"] == "PyTorch。"
    assert result["timings"]["prewarm.format_model"] > 0
    assert formatter.calls == 3


def test_job_queue_serves_prewarm_last_and_reports_waiting() -> None:
    """読み戻しは通常・推測のジョブより後に取り出され、待ち中のジョブがあれば打ち切りの合図を返す。"""
    queue = _JobQueue()
    session = _Session("s1", None, [])
    prewarm = _PrewarmJob(session)
    segment = _SegmentJob(session, 0, Path("0.wav"))
    speculation = _SpeculateJob(session, 1, Path("1.wav"), 1)
    queue.put_prewarm(prewarm)
    assert queue.has_waiting() is False
    queue.put_speculation(speculation)
    queue.put(segment)
    assert queue.has_waiting() is True
    assert [queue.get(), queue.get(), queue.get()] == [segment, speculation, prewarm]
    for _ in range(3):
        queue.task_done()
    queue.join()


def test_prewarm_stops_when_a_real_job_is_waiting(tmp_path) -> None:
    """読み戻しの各段の前に通常のジョブが待っていれば、残りのモデルを読み戻さない。"""
    primary = _WarmCountingTranscriber({0: "zero"})
    engine = make_engine(tmp_path, transcriber=primary)
    session = engine._sessions.setdefault("s1", _Session("s1", None, []))
    engine._jobs.put(_SegmentJob(session, 0, Path("0.wav")))
    engine._prewarm(_PrewarmJob(None))
    engine._prewarm(_PrewarmJob(session))
    assert primary.warm_calls == 0
    assert session.prewarm_timings == {}


def test_correction_suggestions_follow_diff_rules() -> None:
    """直す前と後の差分から、英字を含む直しだけを辞書の候補にし、読みはカタカナの元の部分から取る。"""
    from voiceime.engine.corrections import suggest_glossary_additions

    # カタカナ→英字：読みに元のカタカナを入れる。
    assert suggest_glossary_additions("クイズで書き起こした", "Qwenで書き起こした", []) == [
        {"surface": "Qwen", "readings": ["クイズ"], "in_glossary": False}
    ]
    # 英字の語の途中だけの変更：語全体を表記にし、元が英字なので読みは空。辞書にあればin_glossary。
    assert suggest_glossary_additions("Qwemで書き起こした", "Qwenで書き起こした", ["Qwen"]) == [
        {"surface": "Qwen", "readings": [], "in_glossary": True}
    ]
    # 箇所ごとに候補を作る。長音を含むカタカナも読みにする。
    assert suggest_glossary_additions("パイトーチとクイズ", "PyTorchとQwen", []) == [
        {"surface": "PyTorch", "readings": ["パイトーチ"], "in_glossary": False},
        {"surface": "Qwen", "readings": ["クイズ"], "in_glossary": False},
    ]
    # 英字を含まない変更と、変更なしは候補にしない。
    assert suggest_glossary_additions("確認しておいて", "確かめておいて", []) == []
    assert suggest_glossary_additions("Qwenで確認", "Qwenで確認", []) == []


def _correction_engine(tmp_path: Path) -> tuple[RecognitionEngine, FakeFormatter, Path, list[Path]]:
    """訂正と発話音声の試験用に、偽のエンジンと辞書・音声の保存先を組み立てる。"""
    base_glossary = tmp_path / "base.jsonl"
    base_glossary.write_text(
        json.dumps({"surface": "PyTorch", "readings": ["パイトーチ"]}, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    user_dir = tmp_path / "user"

    def load() -> tuple[list[GlossaryEntry], list[Path]]:
        """起動時の既定の一覧と同じく、存在する本人用の辞書を後ろに足して読む。"""
        paths = [base_glossary, *([user_dir / "glossary.jsonl"] if (user_dir / "glossary.jsonl").exists() else [])]
        return load_glossary(*paths), paths

    glossary, files = load()
    wav_dir = tmp_path / "wav"
    wav_dir.mkdir()
    wav_paths = [wav_dir / "0.wav", wav_dir / "1.wav"]
    _write_pcm_wav(wav_paths[0], [1] * 100)
    _write_pcm_wav(wav_paths[1], [2] * 50)
    formatter = FakeFormatter("PyTorchでクイズを試す。")
    engine = make_engine(
        tmp_path,
        transcriber=FakeTranscriber({0: ["パイトーチでクイズを", "PyTorchでクイズを"], 1: "試す"}),
        formatter_kind="model",
        formatter=formatter,
        glossary=glossary,
        asr_accepts_glossary=True,
        aux_transcriber=FakeTranscriber({0: "パイトーチでQwenを", 1: "試す"}),
        glossary_files=files,
        glossary_loader=load,
        user_data_dir=user_dir,
        utterance_audio_dir=user_dir / "utterances_audio",
    )
    return engine, formatter, user_dir, wav_paths


def _utterance_then(engine: RecognitionEngine, wav_paths: list[Path], corrections: list[dict]):
    """1回の発話のresultを受け取った後に、訂正の命令を送る要求列を作る。"""
    yield {"type": "start", "session_id": "s-0007", "app": {"name": "Slack"}, "screen_text": "画面の文字"}
    for seq, wav_path in enumerate(wav_paths):
        yield {"type": "segment", "session_id": "s-0007", "seq": seq, "wav_path": str(wav_path)}
    yield {"type": "finish", "session_id": "s-0007", "mode": "formatted"}
    engine._jobs.join()
    yield from corrections
    yield {"type": "shutdown"}


def test_finalized_utterance_audio_is_saved_after_result_with_history_details(tmp_path, monkeypatch) -> None:
    """result出力後に区間WAVをseq順で結合し、権限と履歴の詳細を記録する。"""
    import re
    import struct
    import wave

    import voiceime.engine as engine_module

    engine, _, user_dir, wav_paths = _correction_engine(tmp_path)
    original_concatenate_wavs = engine_module.concatenate_wavs

    def concatenate_after_result(paths: tuple[Path, ...], output_path: Path) -> None:
        """発話イベントが標準出力へ出たことを確認してから区間WAVを結合する。"""
        assert engine._output is not None
        assert any(
            json.loads(line)["type"] == "result"
            for line in engine._output.getvalue().splitlines()
        )
        original_concatenate_wavs(paths, output_path)

    monkeypatch.setattr(engine_module, "concatenate_wavs", concatenate_after_result)

    def requests():
        """seq=1を先に届け、結合音声がseq順になることを確かめる。"""
        yield {"type": "start", "session_id": "s-0007", "app": {"name": "Slack"}, "screen_text": "画面の文字"}
        yield {"type": "segment", "session_id": "s-0007", "seq": 1, "wav_path": str(wav_paths[1])}
        yield {"type": "segment", "session_id": "s-0007", "seq": 0, "wav_path": str(wav_paths[0])}
        yield {"type": "finish", "session_id": "s-0007", "mode": "formatted"}
        yield {"type": "shutdown"}

    events, _ = run_messages(engine, requests())
    result = next(event for event in events if event["type"] == "result")
    history = json.loads(engine.history_path.read_text(encoding="utf-8"))
    assert result["raw_text"] == history["raw_text"] == "PyTorchでクイズを試す"
    assert history["text"] == "PyTorchでクイズを試す。"
    assert history["format_ok"] is True
    assert history["session_id"] == "s-0007"
    assert re.fullmatch(r"utterances_audio/\d{8}T\d{6}-s-0007\.wav", history["audio_path"])
    assert history["asr_primary_first_pass"] == "パイトーチでクイズを試す"
    assert history["asr_aux"] == "パイトーチでQwenを試す"
    assert history["candidates"] == ["PyTorch"]
    assert history["app_name"] == "Slack"
    assert "screen_text" not in history
    from datetime import datetime

    assert datetime.fromisoformat(history["timestamp"]).utcoffset() is not None

    audio_path = user_dir / history["audio_path"]
    assert stat.S_IMODE(audio_path.parent.stat().st_mode) == 0o700
    assert stat.S_IMODE(audio_path.stat().st_mode) == 0o600
    with wave.open(str(audio_path), "rb") as audio:
        assert (audio.getframerate(), audio.getnchannels(), audio.getsampwidth()) == (16000, 1, 2)
        assert audio.getnframes() == 150
        samples = struct.unpack("<150h", audio.readframes(150))
    assert samples == tuple([1] * 100 + [2] * 50)


def test_correction_commit_saves_record_audio_glossary_and_reloads(tmp_path) -> None:
    """correction_draftで候補を返し、correction_commitで記録・連結した音声・辞書を保存して辞書を読み直す。"""
    from voiceime.formatter.glossary import select_glossary

    engine, formatter, user_dir, wav_paths = _correction_engine(tmp_path)
    corrected = "PyTorchでQwenを試す。"
    additions = [{"surface": "Qwen", "readings": ["クイズ"]}]
    events, _ = run_messages(
        engine,
        _utterance_then(engine, wav_paths, [
            {"type": "correction_draft", "request_id": "q-0001", "session_id": "s-0007", "corrected_text": corrected},
            {
                "type": "correction_commit",
                "request_id": "q-0002",
                "session_id": "s-0007",
                "corrected_text": corrected,
                "glossary_additions": additions,
                "replacement": {"result": "copied_to_clipboard", "reason": "text_mismatch", "target_app_name": "Slack"},
            },
        ]),
    )

    result = next(event for event in events if event["type"] == "result")
    assert result["raw_text"] == "PyTorchでクイズを試す"
    draft = next(event for event in events if event["type"] == "correction_draft")
    assert draft == {
        "type": "correction_draft",
        "request_id": "q-0001",
        "session_id": "s-0007",
        "suggestions": [{"surface": "Qwen", "readings": ["クイズ"], "in_glossary": False}],
    }
    saved = next(event for event in events if event["type"] == "correction_saved")
    record_path = user_dir / "corrections.jsonl"
    assert saved["request_id"] == "q-0002" and saved["session_id"] == "s-0007"
    assert saved["record_path"] == str(record_path)
    assert saved["glossary_added"] == additions
    assert saved["glossary_reloaded"] is True

    # 記録の行：項目と値。
    record = json.loads(record_path.read_text(encoding="utf-8"))
    history = json.loads(engine.history_path.read_text(encoding="utf-8"))
    for key in ("session_id", "asr_primary_first_pass", "asr_aux", "candidates"):
        assert history[key] == record[key]
    audio_path = Path(saved["audio_path"])
    assert audio_path.parent == user_dir / "corrections_audio"
    assert audio_path.name.endswith("-s-0007.wav")
    assert record["audio_path"] == f"corrections_audio/{audio_path.name}"
    # ISO 8601で、ローカル時刻のオフセットが付く。
    from datetime import datetime

    assert datetime.fromisoformat(record["timestamp"]).utcoffset() is not None
    assert {key: value for key, value in record.items() if key not in {"timestamp", "audio_path"}} == {
        "session_id": "s-0007",
        "asr_primary": "PyTorchでクイズを試す",
        "asr_primary_first_pass": "パイトーチでクイズを試す",
        "asr_aux": "パイトーチでQwenを試す",
        "candidates": [entry.surface for entry in formatter.glossary_calls[-1]],
        "screen_text": "画面の文字",
        "model_output": "PyTorchでクイズを試す。",
        "user_corrected": corrected,
        "format_ok": True,
        "added_to_glossary": additions,
        "app_name": "Slack",
        "formatter": "model",
        "glossary_files": [str(tmp_path / "base.jsonl")],
        "replacement": {"result": "copied_to_clipboard", "reason": "text_mismatch", "target_app_name": "Slack"},
    }
    assert "PyTorch" in record["candidates"]
    assert stat.S_IMODE(record_path.stat().st_mode) == 0o600
    assert stat.S_IMODE(audio_path.parent.stat().st_mode) == 0o700

    # 音声：区間2つ（100と50サンプル）を1本につなぐ。
    import wave

    with wave.open(str(audio_path), "rb") as audio:
        assert (audio.getframerate(), audio.getnchannels(), audio.getsampwidth()) == (16000, 1, 2)
        assert audio.getnframes() == 150

    # 辞書：本人用の辞書へ追記し、読み直した辞書と索引で新しい語が選択の対象になる。
    user_glossary = user_dir / "glossary.jsonl"
    assert [json.loads(line) for line in user_glossary.read_text(encoding="utf-8").splitlines()] == additions
    assert stat.S_IMODE(user_glossary.stat().st_mode) == 0o600
    assert engine.glossary_files == [tmp_path / "base.jsonl", user_glossary]
    assert "Qwen" in [entry.surface for entry in engine.glossary]
    assert "Qwen" in [
        entry.surface for entry in select_glossary("クイズを試す", engine.glossary, selection_index=engine.glossary_index)
    ]


@pytest.mark.parametrize(
    ("correction", "expected_message"),
    [
        ({"session_id": "s-other", "corrected_text": "直した文"}, "session_id"),
        ({"session_id": "s-0007", "corrected_text": "  "}, "corrected_text"),
        (
            {
                "session_id": "s-0007",
                "corrected_text": "PyTorchでQwenを試す。",
                "glossary_additions": [{"surface": "Qwen", "readings": ["くいず"]}],
            },
            "カタカナ",
        ),
    ],
)
def test_correction_commit_rejects_invalid_requests_without_correction_data(tmp_path, correction, expected_message) -> None:
    """訂正内容が不正でも発話音声だけを残し、訂正の記録や辞書は書かない。"""
    engine, _, user_dir, wav_paths = _correction_engine(tmp_path)
    message = {"type": "correction_commit", "request_id": "q-0003", "glossary_additions": [], **correction}
    events, _ = run_messages(engine, _utterance_then(engine, wav_paths, [message]))

    error = events[-1]
    assert error["type"] == "error"
    assert error["request_id"] == "q-0003"
    assert expected_message in error["message"]
    assert len(list((user_dir / "utterances_audio").glob("*.wav"))) == 1
    assert not (user_dir / "corrections.jsonl").exists()
    assert not (user_dir / "glossary.jsonl").exists()
    assert "Qwen" not in [entry.surface for entry in engine.glossary]


def test_correction_without_previous_utterance_returns_error(tmp_path) -> None:
    """直前の発話が無いときは、draftとcommitのどちらもerrorを返し、何も保存しない。"""
    engine, _, user_dir, _ = _correction_engine(tmp_path)
    events, _ = run_messages(engine, [
        {"type": "correction_draft", "request_id": "q-1", "session_id": "s-0007", "corrected_text": "直した文"},
        {
            "type": "correction_commit",
            "request_id": "q-2",
            "session_id": "s-0007",
            "corrected_text": "直した文",
            "glossary_additions": [],
        },
        {"type": "shutdown"},
    ])

    errors = [event for event in events if event["type"] == "error"]
    assert [error["request_id"] for error in errors] == ["q-1", "q-2"]
    assert all(error["session_id"] == "s-0007" for error in errors)
    assert not user_dir.exists()


def test_correction_commit_keeps_record_when_audio_is_missing(tmp_path) -> None:
    """一時WAVが消えていた場合は、audio_pathをnullにして記録は保存する。辞書に足す語が無ければ読み直さない。"""
    engine, _, user_dir, wav_paths = _correction_engine(tmp_path)

    def requests():
        """resultの後に一時WAVを消してから確定する。"""
        for message in _utterance_then(engine, wav_paths, []):
            if message["type"] == "shutdown":
                for wav_path in wav_paths:
                    wav_path.unlink()
                yield {
                    "type": "correction_commit",
                    "request_id": "q-0004",
                    "session_id": "s-0007",
                    "corrected_text": "PyTorchでQwenを試す。",
                    "glossary_additions": [],
                }
            yield message

    events, _ = run_messages(engine, requests())

    saved = next(event for event in events if event["type"] == "correction_saved")
    assert saved["audio_path"] is None
    assert saved["glossary_added"] == []
    assert saved["glossary_reloaded"] is False
    record = json.loads((user_dir / "corrections.jsonl").read_text(encoding="utf-8"))
    assert record["audio_path"] is None
    assert record["user_corrected"] == "PyTorchでQwenを試す。"
    assert not (user_dir / "glossary.jsonl").exists()


def test_run_with_aux_streams_primary_draft_to_draft_capable_aux(tmp_path) -> None:
    """補助ASRがtranscribe_with_draftを持つとき、主ASRの完了前後に応じてドラフト供給が切り替わる。"""
    allow_primary = threading.Event()
    observed_before: list[str | None] = []
    observed_after: list[str | None] = []

    class _DelayedPrimary:
        def transcribe(self, _audio, _glossary=None) -> Transcription:
            assert allow_primary.wait(timeout=2.0)
            return Transcription("パイトーチを試す")

    class _DraftAwareAux:
        def transcribe(self, _audio, _glossary=None) -> Transcription:
            raise AssertionError("transcribe_with_draftが優先して呼ばれるはず")

        def transcribe_with_draft(self, _audio, _glossary=None, draft_provider=None) -> Transcription:
            assert draft_provider is not None
            observed_before.append(draft_provider())
            allow_primary.set()
            deadline = time.perf_counter() + 2.0
            draft = draft_provider()
            while draft is None and time.perf_counter() < deadline:
                time.sleep(0.005)
                draft = draft_provider()
            observed_after.append(draft)
            return Transcription("PyTorchを試す")

    engine = make_engine(
        tmp_path,
        transcriber=_DelayedPrimary(),
        aux_transcriber=_DraftAwareAux(),
        asr_hint_mode="none",
        formatter_kind="none",
    )
    timings: dict[str, float] = {}
    primary_result, aux_text = engine._run_with_aux(
        lambda: engine.transcriber.transcribe(np.zeros(160, dtype=np.float32), None),
        np.zeros(160, dtype=np.float32),
        timings,
    )
    assert primary_result.text == "パイトーチを試す"
    assert aux_text == "PyTorchを試す"
    assert observed_before == [None]
    assert observed_after == ["パイトーチを試す"]
    assert "asr_first_pass" in timings and "asr_aux" in timings and "asr_parallel" in timings


def test_engine_passes_dynamic_screen_terms_to_formatter_only(tmp_path) -> None:
    """画面文字の未登録語は整形候補に優先追加されるが、2回目ASRヒントの枠には混ぜない。"""
    formatter = FakeFormatter("fricとPyTorchを確認する。")
    primary = FakeTranscriber({0: "フリックとパイトーチを確認する"})
    engine = make_engine(
        tmp_path,
        transcriber=primary,
        formatter_kind="model",
        formatter=formatter,
        glossary=[GlossaryEntry("PyTorch", ("パイトーチ",))],
        asr_accepts_glossary=True,
        asr_hint_mode="two-pass",
    )
    wav_path = tmp_path / "0.wav"

    events, _ = run_messages(
        engine,
        [
            {
                "type": "start",
                "session_id": "s-dyn",
                "app": {"name": "Muse"},
                "screen_text": "fric ダッシュボード / fric の設定 / AGENTS.md",
            },
            {"type": "segment", "session_id": "s-dyn", "seq": 0, "wav_path": str(wav_path)},
            {"type": "finish", "session_id": "s-dyn", "mode": "formatted"},
            {"type": "shutdown"},
        ],
    )

    assert any(event["type"] == "result" for event in events)
    # 2回目ASRヒントには既存辞書のPyTorchだけが渡り、未登録動的語fricは入らない。
    second_pass_hints = [term.surface for term in (primary.calls[-1] or [])]
    assert second_pass_hints == ["PyTorch"]
    # 整形モデルへはfricが候補の先頭に入り、PyTorchも残る。
    formatter_surfaces = [entry.surface for entry in formatter.glossary_calls[-1]]
    assert "fric" in formatter_surfaces
    assert "PyTorch" in formatter_surfaces
    assert formatter_surfaces.index("fric") < formatter_surfaces.index("PyTorch")


def test_quick_fix_replaces_remembered_text_for_next_context(tmp_path):
    """Quick Fixで直した発話は、次の発話の文脈に直した後の文で入る（誤った出力を引き継がない）。"""
    engine = make_engine(tmp_path, formatter_context=2, enable_prewarm=False)
    engine._remember_utterance_text("Slack", "DeiTを回した。")
    engine._remember_utterance_text("Slack", "次の文。")
    engine._replace_remembered_text("Slack", "DeiTを回した。", "DETRを回した。")
    engine._replace_remembered_text("Herdr", "次の文。", "別のアプリの文。")

    assert engine._recent_texts_for("Slack", 2) == ["次の文。", "DETRを回した。"]


def test_speculative_second_pass_reused_when_hints_match(tmp_path):
    """先行2回目ASRのヒントが補助ASR合算後と一致すれば、補助完了後に再実行せず再利用する。"""
    glossary = [GlossaryEntry("PyTorch", ("パイトーチ",))]
    primary = FakeTranscriber({0: ["パイトーチを使う", "PyTorchを使う"]})
    aux = FakeTranscriber({0: "パイトーチを使う"})
    engine = make_engine(
        tmp_path,
        transcriber=primary,
        aux_transcriber=aux,
        formatter_kind="none",
        glossary=glossary,
        asr_accepts_glossary=True,
        asr_hint_format="surface-reading",
        two_pass_policy="segment-merge",
    )
    events, _ = run_messages(
        engine,
        [
            {"type": "start", "session_id": "s-match"},
            {"type": "segment", "session_id": "s-match", "seq": 0, "wav_path": "0.wav"},
            {"type": "finish", "session_id": "s-match", "mode": "formatted"},
            {"type": "shutdown"},
        ],
    )
    result = next(event for event in events if event["type"] == "result")
    assert result["raw_text"] == "PyTorchを使う"
    # warm-up(None) + 1回目(None) + 先行2回目([PyTorch]) の3回だけ呼ばれ、再実行されない。
    assert primary.calls == [None, None, [Term("PyTorch", "パイトーチ")]]


def test_speculative_second_pass_reexecuted_when_hints_differ(tmp_path):
    """先行2回目ASRのヒントが補助ASR合算後と異なれば、最終ヒントで再実行する。"""
    glossary = [
        GlossaryEntry("PyTorch", ("パイトーチ",)),
        GlossaryEntry("Horovod", ("ホロヴォド",)),
    ]
    primary = FakeTranscriber({0: ["パイトーチとホロを使う", "PyTorchとホロを使う", "PyTorchとHorovodを使う"]})
    aux = FakeTranscriber({0: "PyTorchとHorovodを使う"})
    engine = make_engine(
        tmp_path,
        transcriber=primary,
        aux_transcriber=aux,
        formatter_kind="none",
        glossary=glossary,
        asr_accepts_glossary=True,
        asr_hint_format="surface-reading",
        two_pass_policy="always",
    )
    events, _ = run_messages(
        engine,
        [
            {"type": "start", "session_id": "s-diff"},
            {"type": "segment", "session_id": "s-diff", "seq": 0, "wav_path": "0.wav"},
            {"type": "finish", "session_id": "s-diff", "mode": "formatted"},
            {"type": "shutdown"},
        ],
    )
    result = next(event for event in events if event["type"] == "result")
    assert result["raw_text"] == "PyTorchとHorovodを使う"
    assert primary.calls == [
        None,
        None,
        [Term("PyTorch", "パイトーチ")],
        [Term("PyTorch", "パイトーチ"), Term("Horovod", "ホロヴォド")],
    ]


def test_drop_unheard_reply_removes_only_replies_missing_from_primary() -> None:
    """主ASRに無い文頭の「はい」だけを補助ASRの文から除き、話した返事と別の語は残す。"""
    from voiceime.engine import _drop_unheard_reply

    cases = [
        ("はい。明日は晴れるかな。", ("うん。明日は晴れるかな", "えっ?明日は晴れるかな"), "明日は晴れるかな。"),
        ("はい、お願いします。", ("お願いします", "お願いします"), "お願いします。"),
        ("はい。", ("うん。", "うん。"), ""),
        # 主ASRのどちらかにあれば、話した返事として残す。
        ("はい。お願いします。", ("はいお願いします", "お願いします"), None),
        # 文頭以外の返事と、「はい」で始まる別の語は残す。
        ("それで、はい。終わり。", ("それで終わり", "それで終わり"), None),
        ("はいけいを変える。", ("背景を変える", "背景を変える"), None),
    ]
    for aux_text, primary_texts, expected in cases:
        assert _drop_unheard_reply(aux_text, primary_texts) == (aux_text if expected is None else expected), aux_text


def test_format_text_reverts_unheard_latin(tmp_path):
    """整形が音の離れた英字へ変えた語を、最終の文では認識文のカタカナへ戻す。"""
    source = FormatterInput(first_pass="ハーネスを直す", combined_text="ハーネスを直す", qwen_hypothesis="ハーネスを直す。")
    for output, expected in (("Harrisを直す。", "ハーネスを直す。"), ("harnessを直す。", "harnessを直す。")):
        engine = make_engine(
            tmp_path,
            aux_transcriber=object(),
            formatter_kind="model",
            formatter=FakeFormatter(output),
            formatter_input="d",
        )
        assert engine._format_text("ハーネスを直す", [], "formatted", formatter_input=source, timings={}) == (expected, True)


def test_format_inputs_drop_unheard_reply_per_segment(tmp_path):
    """整形へ渡す補助ASRの欄だけから、区間ごとに話していない「はい」を除く。"""
    engine = make_engine(
        tmp_path,
        aux_transcriber=object(),
        formatter_kind="model",
        formatter=FakeFormatter("整形"),
        formatter_input="d",
    )
    texts = {0: "うん。始める", 1: "はい終わり"}
    _, _, _, formatter_input = engine._assemble_format_inputs(
        texts, {}, texts, {0: "はい。始める。", 1: "はい。終わり。"}
    )
    assert formatter_input.qwen_hypothesis == "始める。はい。終わり。"

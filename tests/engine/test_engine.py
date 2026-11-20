"""認識エンジンのプロトコルと検査処理を、小さな偽モデルで確認する。"""

from __future__ import annotations

import io
import json
import stat
import threading
from pathlib import Path

import numpy as np

from voiceime.asr.base import Transcription
from voiceime.engine import RecognitionEngine, apply_confirmed_replacements
from voiceime.formatter.glossary import GlossaryEntry, load_glossary
from voiceime.formatter.output_check import is_valid_output


class FakeTranscriber:
    """音声配列の先頭値に対応した固定文を返し、必要なら遅延とログも出す。"""

    def __init__(
        self,
        texts: dict[int, str] | None = None,
        print_log: bool = False,
        started_event: threading.Event | None = None,
        release_event: threading.Event | None = None,
    ):
        self.texts = texts or {}
        self.print_log = print_log
        self.started_event = started_event
        self.release_event = release_event
        self.calls: list[list[str] | None] = []

    def transcribe(self, audio: np.ndarray, glossary: list[str] | None = None) -> Transcription:
        """workerが読み込んだ区間の文と受け取った用語ヒントを記録する。"""
        self.calls.append(glossary)
        if self.print_log:
            print("fake model log")
        if len(audio) != 16000:
            if self.started_event is not None and self.release_event is not None:
                self.started_event.set()
                self.release_event.wait(timeout=2)
            return Transcription(self.texts[int(audio[0])])
        return Transcription("warm-up")


class FakeFormatter:
    """固定出力を返し、raw modeで呼ばれないことを検査できる。"""

    def __init__(self, text: str):
        self.text = text
        self.calls = 0

    def format(self, raw_text: str, glossary: list[GlossaryEntry]):
        """設定した文を返す。"""
        self.calls += 1
        return self.text


def make_engine(
    tmp_path: Path,
    transcriber: FakeTranscriber | None = None,
    formatter_kind: str = "none",
    formatter: object | None = None,
    glossary: list[GlossaryEntry] | None = None,
    asr_accepts_glossary: bool = False,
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
        audio_loader=lambda path: np.array([int(path.stem)], dtype=np.float32),
    )


def run_messages(engine: RecognitionEngine, messages: list[dict]) -> tuple[list[dict], str]:
    """JSON要求列を一括で渡し、出力イベントと生の標準出力文字列を返す。"""
    source = io.StringIO("".join(json.dumps(message) + "\n" for message in messages))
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

    assert events[0] == {"type": "ready", "asr": "fake-asr", "formatter": "none"}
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
    events, _ = run_messages(
        engine,
        [
            {"type": "start", "session_id": "s1", "app": {"name": "Notes"}},
            {"type": "segment", "session_id": "s1", "seq": 0, "wav_path": "0.wav"},
            {"type": "finish", "session_id": "s1", "mode": "raw"},
            {"type": "shutdown"},
        ],
    )

    result = next(event for event in events if event["type"] == "result")
    history_path = tmp_path / "history.jsonl"
    history = json.loads(history_path.read_text())
    assert formatter.calls == 1  # 起動時のwarm-upだけで、sessionのraw modeでは呼ばない。
    assert result["text"] == "zero"
    assert result["format_latency_s"] == 0
    assert stat.S_IMODE(history_path.stat().st_mode) == 0o600
    assert history["app_name"] == "Notes"
    assert history["raw_text"] == history["text"] == "zero"


def test_output_check_uses_nfkc_lengths_and_rejects_preambles_and_code_blocks():
    """NFKC後の長さ比を通し、短文・前置き・コードフェンスを拒否する。

    20文字の等長文は通る。
    40文字から2文字への縮小と10文字から51文字への増加は落とす。
    """
    assert is_valid_output("あ" * 20, "い" * 20)
    assert not is_valid_output("あいうえお" * 8, "了解")
    assert not is_valid_output("あ" * 10, "い" * 51)
    assert not is_valid_output("あ" * 10, " 整形結果: い")
    assert not is_valid_output("あ" * 10, "```text\nい\n```")
    assert is_valid_output("Ａ" * 10, "い" * 2)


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


def test_asr_hints_obey_term_and_character_limits(tmp_path):
    """Whisper向けの用語ヒントを既定の16語・240文字以内に制限する。"""
    entries = [GlossaryEntry(f"語{i:02d}", ()) for i in range(20)]
    engine = make_engine(tmp_path, glossary=entries, asr_accepts_glossary=True)

    hints = engine._asr_hints(entries)
    assert hints == [f"語{i:02d}" for i in range(16)]
    assert len("、".join(hints)) <= 240

    long_entries = [GlossaryEntry(f"語{i}" + "あ" * 100, ()) for i in range(4)]
    long_hints = engine._asr_hints(long_entries)
    assert len(long_hints) == 2
    assert len("、".join(long_hints)) <= 240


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

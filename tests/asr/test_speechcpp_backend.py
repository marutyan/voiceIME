"""speech.cppのworkerを呼ぶ`SpeechCppWorkerTranscriber`が、要求にモデルのオプションを正しく足すかを確かめる。

本物の`speech`の代わりに、受け取った`transcribe`の要求をそのまま文字列にして返す偽のworkerを使う。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np

from voiceime.asr.base import Term
from voiceime.asr import speechcpp_backend
from voiceime.asr.speechcpp_backend import SpeechCppDirectTranscriber, SpeechCppWorkerTranscriber
from voiceime.asr.systems import GLOSSARY_BACKENDS, MODELS

# 偽のworker。readyを返し、transcribeを受けたら、chunk以外の要求の中身をtextに入れてendを返す。
FAKE_WORKER = """
import json, sys
print(json.dumps({"type": "ready"}), flush=True)
for line in sys.stdin:
    message = json.loads(line)
    if message["type"] == "transcribe":
        request = {k: v for k, v in message.items() if k not in ("type", "id")}
        print(json.dumps({"type": "end", "id": message["id"], "text": json.dumps(request, sort_keys=True)}), flush=True)
"""


def make_fake_cli(tmp_path: Path) -> Path:
    """`<cli> worker <model>`の形で起動できる偽の実行ファイルを作る。"""
    script = tmp_path / "fake_worker.py"
    script.write_text(FAKE_WORKER, encoding="utf-8")
    cli = tmp_path / "speech"
    cli.write_text(f"#!/bin/sh\nexec {sys.executable} {script}\n", encoding="utf-8")
    cli.chmod(0o755)
    return cli


def test_request_options_are_added_to_every_request(tmp_path: Path) -> None:
    transcriber = SpeechCppWorkerTranscriber("model.gguf", cli=make_fake_cli(tmp_path), request_options={"language": "ja"})
    try:
        first = json.loads(transcriber.transcribe(np.zeros(1600, dtype=np.float32)).text)
        second = json.loads(transcriber.transcribe(np.zeros(1600, dtype=np.float32)).text)
    finally:
        transcriber.close()
    assert first == {"language": "ja", "sample_rate": 16000}
    assert second == first


def test_without_options_the_request_is_unchanged(tmp_path: Path) -> None:
    transcriber = SpeechCppWorkerTranscriber("model.gguf", cli=make_fake_cli(tmp_path))
    try:
        request = json.loads(transcriber.transcribe(np.zeros(1600, dtype=np.float32), [Term("Haas", "ハース")]).text)
    finally:
        transcriber.close()
    assert request == {"keywords": "Haas=ハース", "sample_rate": 16000}


def test_cohere_runs_on_speechcpp_017_in_japanese_without_hints() -> None:
    spec = MODELS["cohere-transcribe-2.0-speechcpp-q8_0"]
    assert spec.backend == "speechcpp-0.17"
    assert spec.option == "ja"
    assert spec.backend not in GLOSSARY_BACKENDS


def test_build_transcriber_falls_back_to_worker_when_custom_lib_missing(tmp_path, monkeypatch) -> None:
    """カスタムlibspeech.dylibが存在しない環境では従来のspeech workerへフォールバックする。"""
    import voiceime.asr.speechcpp_backend as backend
    from voiceime.asr.systems import build_transcriber

    called: list[tuple[str, dict | None]] = []

    class _FakeWorker:
        def __init__(self, model_path, cli=None, request_options=None):
            called.append((model_path, request_options))

    monkeypatch.setattr(backend, "SPEECH_LIB_CUSTOM", tmp_path / "missing.dylib")
    monkeypatch.setattr(backend, "SpeechCppWorkerTranscriber", _FakeWorker)

    build_transcriber(MODELS["haas-ja-v1.0-speechcpp-q8_0"], "greedy")
    build_transcriber(MODELS["cohere-transcribe-2.0-speechcpp-q8_0"], "greedy")

    assert called == [
        (MODELS["haas-ja-v1.0-speechcpp-q8_0"].source, None),
        (MODELS["cohere-transcribe-2.0-speechcpp-q8_0"].source, {"language": "ja"}),
    ]


def test_direct_transcriber_passes_draft_callback_without_leak(tmp_path) -> None:
    """SpeechCppDirectTranscriberのtranscribe_with_draftが遅延ドラフト供給関数を呼び出す。"""
    import ctypes
    import voiceime.asr.speechcpp_backend as backend

    captured: dict[str, object] = {}

    class _FakeLib:
        def speech_load_params_new(self, _p): return 0
        def speech_load_params_free(self, _p): pass
        def speech_load_params_set_warmup(self, _p, _w): return 0
        def speech_model_load(self, _path, _p, model_out):
            ctypes.cast(model_out, ctypes.POINTER(ctypes.c_void_p))[0] = 1
            return 0
        def speech_model_free(self, _m): pass
        def speech_request_new(self, _m, req_out):
            ctypes.cast(req_out, ctypes.POINTER(ctypes.c_void_p))[0] = 2
            return 0
        def speech_request_free(self, _r): pass
        def speech_request_set_audio(self, _r, _ptr, _n, _sr): return 0
        def speech_request_set_string(self, _r, _opt, _val): return 0
        def speech_request_set_draft_callback(self, _r, cb, ud):
            captured["cb"] = cb
            captured["ud"] = ud
            return 0
        def speech_transcribe(self, _r):
            ptr = captured["cb"](captured["ud"])
            captured["draft_bytes"] = ctypes.string_at(ptr) if ptr else None
            return 0
        def speech_request_result(self, _r): return 3
        def speech_result_text(self, _res): return b"PyTorch"
        def speech_last_error(self): return b""

    original_loader = backend._load_speech_lib
    backend._load_speech_lib = lambda _path: _FakeLib()
    try:
        t = backend.SpeechCppDirectTranscriber("dummy.gguf", lib_path=tmp_path / "lib.dylib")
        try:
            res = t.transcribe_with_draft(np.zeros(160, dtype=np.float32), draft_provider=lambda: "パイトーチ")
        finally:
            t.close()
    finally:
        backend._load_speech_lib = original_loader

    assert res.text == "PyTorch"
    assert captured["draft_bytes"] == "パイトーチ".encode("utf-8")


def test_preload_reads_every_byte_of_the_model_once(tmp_path: Path, monkeypatch) -> None:
    """重みの先読みは、端数を含むファイル全体を重複なく読む。"""
    model = tmp_path / "model.gguf"
    model.write_bytes(bytes(105))
    monkeypatch.setattr(speechcpp_backend, "_PRELOAD_CHUNK_BYTES", 10)
    ranges = []
    original = speechcpp_backend.os.preadv

    def record(fd, buffers, offset):
        """読んだ区間を記録する。"""
        count = original(fd, buffers, offset)
        ranges.append((offset, count))
        return count

    monkeypatch.setattr(speechcpp_backend.os, "preadv", record)
    # モデルを読み込まずに、先読みだけを確かめる。
    transcriber = SpeechCppDirectTranscriber.__new__(SpeechCppDirectTranscriber)
    transcriber.model_path = str(model)
    transcriber.preload()
    assert sorted(ranges) == [(offset, min(10, 105 - offset)) for offset in range(0, 105, 10)]

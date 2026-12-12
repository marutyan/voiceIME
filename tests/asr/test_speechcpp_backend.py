"""speech.cppのworkerを呼ぶ`SpeechCppWorkerTranscriber`が、要求にモデルのオプションを正しく足すかを確かめる。

本物の`speech`の代わりに、受け取った`transcribe`の要求をそのまま文字列にして返す偽のworkerを使う。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np

from voiceime.asr.base import Term
from voiceime.asr.speechcpp_backend import SpeechCppWorkerTranscriber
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

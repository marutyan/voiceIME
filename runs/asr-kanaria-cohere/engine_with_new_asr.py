"""エンジン（`python -m voiceime.engine`）を、新しいASRを選べる状態で起動する試験用の入口。

`src/`を変えずに、Kanaria v1.0とCohere Transcribe 2.0（Nano含む）をspeech.cpp 0.17.0で動かすASRとして
`MODELS`へ足し、`--asr`や`--aux-asr`に名前で指定できるようにする。アプリが使う0.11.0には触らない。
どちらも用語のヒント（keywords）を受け付けないため、ヒントを受けるASRの一覧（GLOSSARY_BACKENDS）には入れない。

実行例（手元のMac、リポジトリの直下で）：
    PYTHONPATH=src .venv/bin/python runs/asr-kanaria-cohere/engine_with_new_asr.py --aux-asr cohere2-ja
"""

from __future__ import annotations

import runpy
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import voiceime.asr.systems as systems  # noqa: E402
from run_eval import SPEECH_SYSTEMS, OptionWorker  # noqa: E402

NEW_SYSTEMS = ("kanaria-greedy", "kanaria-beam", "cohere2-ja", "cohere2-nano-ja")
for name in NEW_SYSTEMS:
    # backendは既存の一覧にない名前にし、build_transcriberの分岐を下の差し替えで受ける。
    systems.MODELS[name] = systems.ModelSpec("speechcpp-experiment", name)

_original_build = systems.build_transcriber


def build_transcriber(spec, decode_mode):
    """新しいASRならspeech.cpp 0.17.0のworkerを、それ以外は既存の作り方を返す。"""
    if spec.backend == "speechcpp-experiment":
        return OptionWorker(*SPEECH_SYSTEMS[spec.source])
    return _original_build(spec, decode_mode)


systems.build_transcriber = build_transcriber
sys.argv[0] = "voiceime.engine"
runpy.run_module("voiceime.engine.__main__", run_name="__main__", alter_sys=False)

"""エンジン（`python -m voiceime.engine`）を、新しいASRを選べる状態で起動する試験用の入口。

`src/`を変えずに、Kanaria v1.0とCohere Transcribe 2.0（Nano含む）をspeech.cpp 0.17.0で動かすASRとして
`MODELS`へ足し、`--asr`や`--aux-asr`に名前で指定できるようにする。アプリが使う0.17.0の独自ビルドには触らない。
どちらも用語のヒント（keywords）を受け付けないため、ヒントを受けるASRの一覧（GLOSSARY_BACKENDS）には入れない。

実行例（手元のMac、リポジトリの直下で）：
    PYTHONPATH=src .venv/bin/python scripts/eval/engine_with_new_asr.py --aux-asr cohere2-ja
"""

from __future__ import annotations

import os
import runpy
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import voiceime.asr.systems as systems  # noqa: E402
from run_asr import SPEECH_SYSTEMS, OptionWorker  # noqa: E402

NEW_SYSTEMS = ("kanaria-greedy", "kanaria-beam", "cohere2-ja", "cohere2-nano-ja")
for name in NEW_SYSTEMS:
    # backendは既存の一覧にない名前にし、build_transcriberの分岐を下の差し替えで受ける。
    systems.MODELS[name] = systems.ModelSpec("speechcpp-experiment", name)

# Haasの新しい版は用語のヒントを受け付けるので、既定のHaasと同じbackend名にしてヒントの扱いをそろえる。
HAAS_SYSTEMS = ("haas-q8-020", "haas15-q8", "haas15-q8-intended")
for name in HAAS_SYSTEMS:
    systems.MODELS[name] = systems.ModelSpec("speechcpp", name)

_original_build = systems.build_transcriber


def build_transcriber(spec, decode_mode):
    """評価用に足したASRならspeech.cppのworkerを、それ以外は既存の作り方を返す。"""
    if spec.source in (*NEW_SYSTEMS, *HAAS_SYSTEMS):
        return OptionWorker(*SPEECH_SYSTEMS[spec.source])
    return _original_build(spec, decode_mode)


systems.build_transcriber = build_transcriber

# 比較用：環境変数VOICEIME_FORCE_PRIORITY=Nのとき、優先語（画面の語と文脈の語）の先頭N語を、発話との一致の点数に
# 関係なく整形の候補に入れる。評価では画面の文字を渡さないので、実質は文脈の語だけに効く（2026-12-13）。
FORCE_PRIORITY = int(os.environ.get("VOICEIME_FORCE_PRIORITY", "0"))
if FORCE_PRIORITY:
    import voiceime.engine as engine_module

    _original_select = engine_module.select_glossary_with_priority

    def select_with_forced_priority(text, entries, priority_entries, max_entries, *args, **kwargs):
        """優先語の先頭N語を、別名の語として候補の先頭に足してから元の選び方を呼ぶ。"""
        forced = list(priority_entries)[:FORCE_PRIORITY] if isinstance(priority_entries, (list, tuple)) else []
        kwargs["alias_entries"] = [*kwargs.get("alias_entries", ()), *forced]
        return _original_select(text, entries, priority_entries, max_entries, *args, **kwargs)

    engine_module.select_glossary_with_priority = select_with_forced_priority
sys.argv[0] = "voiceime.engine"
runpy.run_module("voiceime.engine.__main__", run_name="__main__", alter_sys=False)

"""新しいASR（Kanaria v1.0、Cohere Transcribe 2.0とNano）を、今の主ASR（Haas）と補助ASR（Qwen3-ASR）と同じ音声で比べる。

本人の録音4組（dev-user〜dev-user4）とQuick Fixで保存した音声を、用語のヒントなしで1回ずつ認識し、
1発話1行のJSONLを`OUT_DIR/<system>.jsonl`へ書く。書き起こしは本人の発話なので、gitの管理外の`data/`へ置く。
KanariaとCohereはspeech.cpp 0.17.0（`models/asr/speech.cpp-0.17/speech`）で動かす。アプリが使う0.17.0の独自ビルドには触らない。

実行例（手元のMac、リポジトリの直下で）：
    PYTHONPATH=src .venv/bin/python scripts/eval/run_asr.py kanaria-greedy kanaria-beam
    PYTHONPATH=src .venv/bin/python scripts/eval/run_asr.py --adlib kanaria-greedy   # 公開ベンチマークADLIB
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

from voiceime.asr.base import load_audio
from voiceime.asr.speechcpp_backend import SpeechCppWorkerTranscriber

REPO = Path(__file__).resolve().parents[2]
OUT_DIR = REPO / "data/asr-kanaria-cohere"
SPEECH_017 = REPO / "models/asr/speech.cpp-0.17/speech"
SPEECH_020 = REPO / "models/asr/speech.cpp-0.20/speech"
HAAS_Q8 = REPO / "models/asr/haas-ja-v1.0-gguf/Haas-616M-ja-v1.0-Q8_0.gguf"
HAAS_15_Q8 = REPO / "models/asr/haas-ja-v1.5-gguf/Haas-629M-ja-v1.5-Q8_0.gguf"
MANIFESTS = ("dev-user", "dev-user2", "dev-user3", "dev-user4")

# 比べるASR。speech.cppのものは（実行ファイル、モデル、要求に足すオプション）。
SPEECH_SYSTEMS: dict[str, tuple[Path, str, dict]] = {
    "haas-q8": (REPO / "models/asr/speech.cpp/bin/speech", str(HAAS_Q8), {}),
    # Haas v1.5（2026-12-18公開）は0.20.0以降で動く。版の違いを分けるため、v1.0も同じ0.20.0で動かす。
    "haas-q8-020": (SPEECH_020, str(HAAS_Q8), {}),
    "haas15-q8": (SPEECH_020, str(HAAS_15_Q8), {}),
    "haas15-q8-intended": (SPEECH_020, str(HAAS_15_Q8), {"transcript_mode": "intended"}),
    "kanaria-greedy": (SPEECH_017, "kanaria-v1.0", {}),
    "kanaria-beam": (SPEECH_017, "kanaria-v1.0", {"decoding": "beam"}),
    # Cohereの重みは計測の後に`models/asr/cohere-transcribe-2.0-gguf/`へ移した（エンジンの既定と同じ場所）。
    "cohere2-ja": (SPEECH_017, str(REPO / "models/asr/cohere-transcribe-2.0-gguf/cohere-transcribe-2.1B-v2.0-Q8_0.gguf"),
                   {"language": "ja"}),
    "cohere2-q4k-ja": (SPEECH_017, str(REPO / "models/asr/cohere-transcribe-2.0-gguf/cohere-transcribe-2.1B-v2.0-Q4_K.gguf"),
                       {"language": "ja"}),
    "cohere2-nano-ja": (SPEECH_017, str(REPO / "models/asr/cohere-transcribe-2.0-gguf/cohere-transcribe-456M-v2.0-Q8_0.gguf"),
                        {"language": "ja"}),
}


class OptionWorker(SpeechCppWorkerTranscriber):
    """実行ファイルと、要求ごとのオプション（`decoding`、`language`）を名前の一覧から指定するworker。"""

    def __init__(self, cli: Path, model: str, options: dict) -> None:
        super().__init__(model, cli=cli, request_options=options)


def load_items() -> list[dict]:
    """評価する発話の一覧。本人録音は`spoken_text`（フィラー込みの読み上げ文）、訂正は直した文を正解にする。"""
    items = []
    for name in MANIFESTS:
        base = REPO / "data" / name
        for line in open(base / "manifest.jsonl", encoding="utf-8"):
            row = json.loads(line)
            items.append(
                {
                    "set": name,
                    "id": row["id"],
                    "audio": str(base / row["audio_path"]),
                    "reference": row["spoken_text"],
                    "terms": row.get("terms", []),
                    "glossary": row.get("glossary", []),
                }
            )
    for line in open(REPO / "data/user/corrections.jsonl", encoding="utf-8"):
        row = json.loads(line)
        items.append(
            {
                "set": "corrections",
                "id": Path(row["audio_path"]).stem,
                "audio": str(REPO / "data/user" / row["audio_path"]),
                "reference": row["user_corrected"],
                "terms": [],
                "glossary": [],
            }
        )
    return items


def load_adlib_items() -> list[dict]:
    """ADLIB devterm（`scripts/eval/public-bench/prepare_adlib.py`で取り出したもの）の発話の一覧。採点はADLIB本体で行う。"""
    items = []
    for line in open(REPO / "data/pubbench/adlib-data/manifest.jsonl", encoding="utf-8"):
        row = json.loads(line)
        items.append({"set": "adlib", "id": row["id"], "audio": row["audio"], "reference": row["reference"],
                      "terms": [], "glossary": []})
    return items


def build(system: str):
    """名前からASRを作る。Qwen3-ASRは既存の補助ASRの定義を使う。"""
    if system in SPEECH_SYSTEMS:
        return OptionWorker(*SPEECH_SYSTEMS[system])
    if system == "qwen3-asr-0.6b-8bit":
        from voiceime.asr.systems import MODELS, build_transcriber

        return build_transcriber(MODELS[system], "greedy")
    raise SystemExit(f"知らないASR：{system}")


def run(system: str, items: list[dict], prefix: str = "") -> None:
    """1つのASRで全発話を認識し、遅延（音声を渡してから文字が返るまで）と一緒に書き出す。"""
    transcriber = build(system)
    transcriber.transcribe(load_audio(Path(items[0]["audio"])), None)  # 初回の準備を計測から外す
    out = OUT_DIR / f"{prefix}{system}.jsonl"
    with open(out, "w", encoding="utf-8") as f:
        for item in items:
            audio = load_audio(Path(item["audio"]))
            start = time.perf_counter()
            text = transcriber.transcribe(audio, None).text
            elapsed = time.perf_counter() - start
            row = {**item, "system": system, "hypothesis": text, "latency_s": elapsed, "audio_s": len(audio) / 16000}
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
    if hasattr(transcriber, "close"):
        transcriber.close()
    print(system, "done", out)


if __name__ == "__main__":
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    names = sys.argv[1:]
    if names and names[0] == "--adlib":
        # 公開ベンチマークADLIBの音声で比べる。出力は`adlib-<system>.jsonl`。
        for name in names[1:]:
            run(name, load_adlib_items(), "adlib-")
    else:
        all_items = load_items()
        for name in names:
            run(name, all_items)

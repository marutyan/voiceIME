"""WhisperKit（Swift製、Core MLでencoderをNeural Engineへ載せる）を`whisperkit-cli`で動かす方式。

Swiftのライブラリを直接呼べないため、全発話を1回のCLI実行でまとめて書き起こし、
WhisperKitが発話ごとに出すJSONの報告（内部で測った時間を含む）から結果を作る。
遅延には報告の`fullPipeline`（読み込んだ音声のlog-melから文字が出るまで）を使い、モデルの読み込みを含めない。
発話ごとに用語集を変えられないため、用語集のヒントは使わない。

`whisperkit-cli`は https://github.com/argmaxinc/argmax-oss-swift をcommit 9f99b5cで
`swift build -c release --product whisperkit-cli`して作り、`WHISPERKIT_CLI`へ置いた。
"""

from __future__ import annotations

import json
import re
import subprocess
import tempfile
from pathlib import Path
from typing import TextIO

# whisperkit-cliの実行ファイルと、Core MLのモデルとtokenizerを保存する場所。
WHISPERKIT_DIR = Path("/Users/marutyan/PrivateDev/voiceIME/models/asr/whisperkit")
WHISPERKIT_CLI = WHISPERKIT_DIR / "bin" / "whisperkit-cli"

# デコード設定ごとのCLIの追加引数。greedyはタイムスタンプと温度を上げたやり直しを切る。
DECODE_FLAGS = {
    "transcribe": [],
    "greedy": ["--without-timestamps", "--temperature-fallback-count", "0"],
}


def build_command(model: str, decode_mode: str, audio_paths: list[Path], report_dir: Path) -> list[str]:
    """whisperkit-cliの実行コマンドを作る。遅延を1発話ずつ測るため、同時に処理する数を1にする。"""
    command = [
        "/usr/bin/time", "-l",
        str(WHISPERKIT_CLI), "transcribe",
        "--model", model,
        "--download-model-path", str(WHISPERKIT_DIR / "models"),
        "--download-tokenizer-path", str(WHISPERKIT_DIR / "tokenizers"),
        "--language", "ja",
        "--chunking-strategy", "none",
        "--concurrent-worker-count", "1",
        "--report", "--report-path", str(report_dir),
        *DECODE_FLAGS[decode_mode],
    ]
    for path in audio_paths:
        command += ["--audio-path", str(path)]
    return command


def parse_time_l(stderr: str) -> dict[str, float]:
    """`/usr/bin/time -l`の出力から、最大の常駐メモリとメモリ使用量の最大値（GB）を取り出す。"""
    result = {}
    for key, name in (("maximum resident set size", "max_rss_gb"), ("peak memory footprint", "peak_footprint_gb")):
        match = re.search(rf"(\d+)\s+{key}", stderr)
        if match:
            result[name] = int(match.group(1)) / 1e9
    return result


def run_whisperkit(
    model: str,
    decode_mode: str,
    records: list[dict],
    manifest_dir: Path,
    system: str,
    warmup: int,
    out: TextIO,
) -> dict:
    """全発話をwarm-upの後に1回のCLI実行で書き起こし、結果を`out`へ書く。metaへ足す情報を返す。"""
    audio_paths = [manifest_dir / r["audio_path"] for r in records]
    # warm-upは先頭の発話を先に処理させる。同名の報告は後の本番の処理で上書きされる。
    warmup_paths = [audio_paths[0]] * warmup
    with tempfile.TemporaryDirectory() as tmp:
        report_dir = Path(tmp)
        command = build_command(model, decode_mode, warmup_paths + audio_paths, report_dir)
        completed = subprocess.run(command, capture_output=True, text=True)
        if completed.returncode != 0:
            raise RuntimeError(f"whisperkit-cliが失敗した：{completed.stderr[-2000:]}")
        for record, path in zip(records, audio_paths):
            report = json.loads((report_dir / f"{path.stem}.json").read_text())
            timings = report["timings"]
            row = {
                "id": record["id"],
                "system": system,
                "stage": "asr",
                "hyp": report["text"],
                "latency_s": timings["fullPipeline"],
                "details": {
                    "logmel_s": timings["logmels"],
                    "encoder_s": timings["encoding"],
                    "decoder_s": timings["fullPipeline"] - timings["encoding"] - timings["logmels"],
                    "n_tokens": timings["totalDecodingLoops"],
                    "fallbacks": timings["totalDecodingFallbacks"],
                },
            }
            out.write(json.dumps(row, ensure_ascii=False) + "\n")
    return {"command": command, "model_load_s": timings["modelLoading"], **parse_time_l(completed.stderr)}

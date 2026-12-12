"""ADLIB devterm（開発用語を日英混在で話した247発話、CC BY-NC-SA 4.0）の音声をparquetからWAVへ取り出す。

データは holotherapper/adlib-devterm の revision c00fea2 を `data/pubbench/adlib-data/test.parquet` に置いてある。
ASRの比較（`runs/asr-kanaria-cohere/run_eval.py --adlib`）が読めるよう、16kHzモノラルにそろえ、
1行1発話のmanifest（id、音声の場所、正解文）を書く。採点はADLIB本体（`data/pubbench/adlib-src`、commit 65266dd）で行う。

実行例（手元のMac、リポジトリの直下で）：
    uv run --no-project --with pyarrow --with soundfile --with soxr python -I runs/public-bench/prepare_adlib.py
"""

import io
import json
from pathlib import Path

import pyarrow.parquet as pq
import soundfile as sf
import soxr

REPO = Path(__file__).resolve().parents[2]
DATA = REPO / "data/pubbench/adlib-data"

table = pq.read_table(DATA / "test.parquet").to_pylist()
(DATA / "audio").mkdir(exist_ok=True)
total_s = 0.0
with open(DATA / "manifest.jsonl", "w", encoding="utf-8") as manifest:
    for row in table:
        audio, rate = sf.read(io.BytesIO(row["audio"]["bytes"]), dtype="float32", always_2d=True)
        audio = audio.mean(axis=1)
        if rate != 16000:
            audio = soxr.resample(audio, rate, 16000)
        path = DATA / "audio" / f"{row['id']}.wav"
        sf.write(path, audio, 16000, subtype="PCM_16")
        total_s += len(audio) / 16000
        manifest.write(json.dumps({"id": row["id"], "audio": str(path), "reference": row["transcription"],
                                   "category": row["category"], "speaker_id": row["speaker_id"]},
                                  ensure_ascii=False) + "\n")
print(len(table), "utterances", round(total_s / 3600, 2), "hours")

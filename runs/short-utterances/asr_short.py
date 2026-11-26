"""合成音声（tts/manifest.jsonl）を、条件Dの入力と同じ手順で認識する（キューが割り当てたGPU1枚）。

Haas の1回目（ヒント無し）、Qwen3-ASR 0.6B の1回目、main の select_glossary で選んだヒント（上限16）を付けた Haas の2回目と
segment-merge。手順は第3弾の音声の追加認識（runs/asr-tts/r3-audio-topup-20261123 の topup_pipeline.py）と同じで、
Qwen と2回目は train_pipeline.py（第3弾の学習用音声の認識、写しをそのまま使う）の関数を呼ぶ。出力は asr/。
"""
from __future__ import annotations

import json
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from queue import Empty, Queue

import train_pipeline as base

F7 = Path.home() / "voiceime-work-f7short"
base.OUTPUTS = F7 / "asr"
# 短い発話が千件余りなので、CPU decode の worker は第3弾（18）より少なくする。
base.HAAS_WORKERS_PER_GPU = 8


class ShortSpeechWorker(base.SpeechWorker):
    """Haas の子プロセスへこの作業の識別名を付ける（topup_pipeline.R3AudioSpeechWorker と同じ起動引数）。"""

    def __init__(self, threads: int) -> None:
        self.process = subprocess.Popen(
            ["voiceime-f7short-haas-worker", "worker", str(base.SPEECH_MODEL), "--device", "gpu",
             "--threads", str(threads), "--no-warmup", "--decode-on-cpu"],
            executable=str(base.SPEECH), stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=None,
            text=True, encoding="utf-8", bufsize=1,
        )
        self.next_id = 0
        ready = self._read_message()
        if ready.get("type") != "ready":
            raise RuntimeError(f"speech.cpp workerの起動応答が不正: {ready}")


base.SpeechWorker = ShortSpeechWorker


def haas_firstpass(records: list[dict]) -> Path:
    """ヒント無しの Haas 1回目（topup_pipeline.haas_firstpass と同じ処理）。"""
    output_path = base.OUTPUTS / "haas-firstpass.jsonl"
    if output_path.is_file():
        return output_path
    work_queue: Queue[dict] = Queue()
    for record in records:
        work_queue.put(record)
    results: dict[str, dict] = {}
    lock = threading.Lock()
    errors: list[str] = []

    def work() -> None:
        """1つの worker でキューの音声を順に認識する。"""
        worker = ShortSpeechWorker(base.HAAS_THREADS_PER_WORKER)
        try:
            while True:
                try:
                    record = work_queue.get_nowait()
                except Empty:
                    return
                audio = base.load_audio(Path(record["audio_abs"]))
                started = time.perf_counter()
                result = worker.transcribe(audio, None)
                with lock:
                    results[record["id"]] = {"id": record["id"], "system": base.HAAS_SYSTEM, "stage": "asr",
                                             "hyp": result.text, "latency_s": time.perf_counter() - started,
                                             "speaker": record["speaker"]}
        except Exception as error:  # noqa: BLE001 - 1 worker の異常も全体を失敗にする
            errors.append(f"{type(error).__name__}: {error}")
        finally:
            worker.close()

    count = min(base.HAAS_WORKERS_PER_GPU, len(records))
    with ThreadPoolExecutor(max_workers=count) as pool:
        for future in as_completed([pool.submit(work) for _ in range(count)]):
            future.result()
    if errors or len(results) != len(records):
        raise RuntimeError(f"Haas 1回目の失敗: {errors} {len(results)}/{len(records)}")
    base.write_jsonl(output_path, [results[r["id"]] for r in records])
    return output_path


def main() -> None:
    """3つの認識を順に行い、行ごとに1つへまとめて asr/asr.jsonl に書く。"""
    base.OUTPUTS.mkdir(parents=True, exist_ok=True)
    records = base.read_jsonl(F7 / "tts/manifest.jsonl")
    for record in records:
        record["dataset"] = "f7short"
        record["audio_abs"] = str(F7 / "tts" / record["audio_path"])
    haas = {r["id"]: r for r in base.read_jsonl(haas_firstpass(records))}
    for record in records:
        record["haas_first_pass_hyp"] = haas[record["id"]]["hyp"]
        record["haas_first_pass_latency_s"] = float(haas[record["id"]]["latency_s"])
    qwen_path, qwen_run = base.qwen_firstpass(0, records)
    combined_path, twopass_run = base.run_twopass(0, records, base.read_jsonl(qwen_path))
    rows = base.read_jsonl(combined_path)
    if [r["id"] for r in rows] != [r["id"] for r in records]:
        raise RuntimeError("認識結果の行がmanifestと一致しない")
    base.write_jsonl(base.OUTPUTS / "asr.jsonl", rows)
    (base.OUTPUTS / "run.json").write_text(json.dumps({"rows": len(rows), "qwen": qwen_run, "twopass": twopass_run},
                                                      ensure_ascii=False, indent=1, default=str) + "\n")


if __name__ == "__main__":
    main()

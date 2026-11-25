"""F3の辞書でHaasへのヒントが変わった発話だけ、2回目の認識と区間の採否をやり直す。

ヒントと採否は第2回の認識（round1 recognize.run_hypotheses）と同じ規則で、Haas初回とQwenの文は保存済みのものを使う。
"""
from __future__ import annotations

import json
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from pathlib import Path

import train_pipeline as prior_asr
from voiceime.asr.base import load_audio
from voiceime.engine import asr_hints, merge_two_pass_text

from f3_common import CUSTOM_SETS, DATA, ROUND2, TRAIN_SETS, read, selection, write

WORKERS = 8


class NamedSpeechWorker(prior_asr.SpeechWorker):
    """第2回と同じspeech.cppのworkerを、この実験のプロセス名で起動する。"""

    def __init__(self, threads: int) -> None:
        self.process = subprocess.Popen(
            ["voiceime-f3custom-haas-worker", "worker", str(prior_asr.SPEECH_MODEL), "--device", "gpu",
             "--threads", str(threads), "--no-warmup", "--decode-on-cpu"],
            executable=str(prior_asr.SPEECH), stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=None,
            text=True, encoding="utf-8", bufsize=1,
        )
        self.next_id = 0
        ready = self._read_message()
        if ready.get("type") != "ready":
            raise RuntimeError(f"speech.cpp workerの起動応答が不正: {ready}")


def plan(name: str) -> list[dict]:
    """ヒントが変わった行について、音声・初回・新しいヒントと採否に使う語を集める。"""
    changed = {r["id"] for r in read(DATA / "selection" / f"{name}.jsonl") if r["hints_changed"]}
    index = selection(name)
    by_surface = {e.surface: e for e in index.entries}
    cap = 20 if name in TRAIN_SETS else 48
    tts = ROUND2 / "tts" / name
    audio = {r["id"]: tts / r["audio_path"] for r in read(tts / "manifest.jsonl")}
    items = []
    for row in read(ROUND2 / "asr" / name / "combined.jsonl"):
        if row["id"] not in changed:
            continue
        candidates = index.select(row["first_pass"] + "\n" + row["qwen_hypothesis"], max_entries=cap)
        hints = asr_hints(candidates[:16], "surface-reading") or []
        items.append({"id": row["id"], "audio": audio[row["id"]], "first_pass": row["first_pass"],
                      "old_combined": row["custom"]["combined_text"], "hints": hints,
                      "entries": [by_surface[t.surface] for t in hints]})
    if len(items) != len(changed):
        raise ValueError(f"{name}: ヒントが変わった行の過不足")
    return items


def decode(part: list[dict]) -> list[dict]:
    """1つのworkerで割り当てた行を認識し、確実に停止する。"""
    worker = NamedSpeechWorker(2)
    try:
        results = []
        for item in part:
            if item["hints"]:
                second = worker.transcribe(load_audio(item["audio"]), item["hints"]).text
            else:
                # 第2回と同じく、ヒントが無ければ2回目は初回の文と同じにする。
                second = item["first_pass"]
            merged = merge_two_pass_text(item["first_pass"], second, item["entries"]).text
            results.append({"id": item["id"], "second_pass": second, "combined_text": merged,
                            "hints": [asdict(t) for t in item["hints"]],
                            "combined_changed": merged != item["old_combined"]})
        return results
    finally:
        worker.close()


def main() -> None:
    """集合ごとに再認識し、data/haas-rerun/<集合>.jsonl へ保存する。"""
    out = DATA / "haas-rerun"
    out.mkdir(parents=True, exist_ok=True)
    summary = {}
    for name in sys.argv[1:] or [*CUSTOM_SETS, *TRAIN_SETS]:
        path = out / f"{name}.jsonl"
        if path.exists():
            rows = read(path)
        else:
            items = plan(name)
            count = max(1, min(WORKERS, len(items)))
            with ThreadPoolExecutor(max_workers=count) as pool:
                grouped = list(pool.map(decode, (items[i::count] for i in range(count))))
            by_id = {r["id"]: r for group in grouped for r in group}
            rows = [by_id[item["id"]] for item in items]
            write(path, rows)
        summary[name] = {"rerun": len(rows), "combined_changed": sum(r["combined_changed"] for r in rows)}
        print(name, summary[name], flush=True)
    (DATA / "haas-rerun-summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n")


if __name__ == "__main__":
    main()

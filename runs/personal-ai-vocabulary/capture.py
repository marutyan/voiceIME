"""学習用音声を現行ASRに通し、整形直前の3入力と選択用語を保存する。"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import runpy
import subprocess
import sys

from prepare import read_jsonl

REPO = Path(__file__).resolve().parents[2]


def capture_engine() -> None:
    """整形する代わりに、学習時に必要な入力と実際の用語選択を1行で記録する。"""
    from voiceime.engine import RecognitionEngine, select_glossary_with_priority
    from voiceime.engine.__main__ import main

    with Path(os.environ["VOICEIME_CAPTURE_TRACE"]).open("x", encoding="utf-8") as trace:
        def capture(self, raw_text, glossary, mode, screen_glossary=None, selection_text=None,
                    formatter_input=None, *, timings):
            """辞書には置換規則を含めず、通常の整形器と同じ選択関数で候補を絞る。"""
            selected = select_glossary_with_priority(
                selection_text if selection_text is not None else raw_text,
                glossary, screen_glossary or [], self.formatter_max_glossary,
                selection_index=self.glossary_index,
            )
            item = {
                "first_pass": formatter_input.first_pass,
                "combined_text": formatter_input.combined_text,
                "qwen_hypothesis": formatter_input.qwen_hypothesis,
                "glossary": [{"surface": entry.surface, "readings": entry.readings} for entry in selected],
            }
            trace.write(json.dumps(item, ensure_ascii=False) + "\n")
            trace.flush()
            return raw_text, True

        RecognitionEngine._format_text = capture
        main()


def collect(work: Path) -> None:
    """学習・開発用の音声だけを処理し、正式評価の認識結果は生成しない。"""
    tools = runpy.run_path(str(REPO / "runs/general-keep/asr_triples.py"))
    trace_path = work / "capture-trace.jsonl"
    command = [
        sys.executable, str(Path(__file__).resolve()), "--capture-engine",
        "--glossary", str(work / "glossary.jsonl"), "--history", str(work / "capture-history.jsonl"),
        "--no-speculate",
    ]
    env = {**os.environ, "HF_HUB_OFFLINE": "1", "VOICEIME_CAPTURE_TRACE": str(trace_path)}
    with (work / "capture.log").open("x") as stderr, (work / "captured.jsonl").open("x") as output:
        proc = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=stderr,
                                text=True, encoding="utf-8", env=env, cwd=REPO)
        try:
            event = proc.stdout.readline()
            if not event or json.loads(event)["type"] != "ready":
                raise RuntimeError("認識エンジンの起動に失敗しました。capture.logを確認してください")
            with trace_path.open(encoding="utf-8") as trace:
                rows = read_jsonl(work / "train-scripted.jsonl") + read_jsonl(work / "dev-scripted.jsonl")
                for index, row in enumerate(rows, 1):
                    event = tools["transcribe"](proc, row["id"], work / row["audio_path"])
                    if not event["format_ok"] or not any(char.isalnum() for char in event["raw_text"]):
                        raise RuntimeError(f"学習入力を記録できません: {row['id']}")
                    line = trace.readline()
                    if not line:
                        raise RuntimeError(f"整形入力の記録がありません: {row['id']}")
                    output.write(json.dumps({"id": row["id"], **json.loads(line)}, ensure_ascii=False) + "\n")
                    output.flush()
                    if index % 50 == 0 or index == len(rows):
                        print(f"認識入力 {index}/{len(rows)}件", flush=True)
            tools["send"](proc, {"type": "shutdown"})
            if proc.wait(timeout=25) != 0:
                raise RuntimeError("エンジンが正常終了しませんでした")
        finally:
            if proc.poll() is None:
                proc.terminate()
                proc.wait(timeout=10)


if __name__ == "__main__":
    if sys.argv[1:2] == ["--capture-engine"]:
        sys.argv.pop(1)
        capture_engine()
    else:
        parser = argparse.ArgumentParser(description=__doc__)
        parser.add_argument("--work", type=Path, required=True)
        collect(parser.parse_args().work.resolve())

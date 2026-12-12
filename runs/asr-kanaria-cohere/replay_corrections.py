"""音声をエンジン全体（ASR→候補選び→整形）へ通し、整形後の文を書き出す。

対象は2つ。Quick Fixで保存した訂正の音声（同じ誤りがまだ出るかを見る）と、本人録音の台本あり4組。
エンジンは`engine_with_new_asr.py`から起動し、指定しない設定はアプリが引数なしで起動したときの既定と同じにする。
履歴は本人の履歴を汚さないよう`--history`で出力先の横へ書く。画面の文字は渡さない（訂正の記録の大半で空だったため）。
結果は本人の発話の書き起こしなので、gitの管理外の`data/asr-kanaria-cohere/`へ書く。

実行例（手元のMac、リポジトリの直下で）：
    PYTHONPATH=src .venv/bin/python runs/asr-kanaria-cohere/replay_corrections.py --label current
    PYTHONPATH=src .venv/bin/python runs/asr-kanaria-cohere/replay_corrections.py --label aux-cohere2 -- --aux-asr cohere2-ja
"""

from __future__ import annotations

import argparse
import json
import os
import runpy
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
OUT_DIR = REPO / "data/asr-kanaria-cohere"
LAUNCHER = Path(__file__).resolve().parent / "engine_with_new_asr.py"
BENCH = runpy.run_path(str(REPO / "runs/engine-multiasr/scripts/bench_engine.py"))
MANIFESTS = {
    "real1": REPO / "data/dev-user/manifest-scripted.jsonl",
    "real2": REPO / "data/dev-user2/manifest.jsonl",
    "real3": REPO / "data/dev-user3/manifest.jsonl",
    "real4": REPO / "data/dev-user4/manifest.jsonl",
    # 一般会話の合成音声150文。辞書に語を足したとき、話していない用語が出過ぎないかを見るために使う。
    "general": REPO / "data/general-text/chat/say-manifest.jsonl",
}


def load_items() -> list[dict]:
    """訂正の音声と本人録音を、音声の場所と正解（直した文、または台本の整形後の文）の組にする。"""
    items = []
    for line in open(REPO / "data/user/corrections.jsonl", encoding="utf-8"):
        row = json.loads(line)
        items.append({
            "set": "corrections", "id": Path(row["audio_path"]).stem, "wav": REPO / "data/user" / row["audio_path"],
            "reference": row["user_corrected"], "old_output": row["model_output"], "terms": [], "glossary": [],
        })
    for name, manifest in MANIFESTS.items():
        for line in open(manifest, encoding="utf-8"):
            row = json.loads(line)
            items.append({
                "set": name, "id": row["id"], "wav": manifest.parent / row["audio_path"],
                "reference": row["target_text"], "terms": row.get("terms", []), "glossary": row.get("glossary", []),
            })
    return items


def load_adlib_items() -> list[dict]:
    """公開ベンチマークADLIB devtermの発話（`runs/public-bench/prepare_adlib.py`で取り出したもの）。"""
    items = []
    for line in open(REPO / "data/pubbench/adlib-data/manifest.jsonl", encoding="utf-8"):
        row = json.loads(line)
        items.append({"set": "adlib", "id": row["id"], "wav": Path(row["audio"]), "reference": row["reference"],
                      "terms": [], "glossary": []})
    return items


def main() -> None:
    """全発話を1件ずつエンジンへ送り、整形後の文と遅延を書き出す。"""
    parser = argparse.ArgumentParser()
    parser.add_argument("--label", required=True)
    parser.add_argument("--adlib", action="store_true", help="公開ベンチマークADLIBの音声を使う（出力は`e2e-adlib-<label>`）")
    parser.add_argument("engine_args", nargs="*", help="エンジンへ足す引数（既定からの差分だけ）")
    args = parser.parse_args()
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    items = load_adlib_items() if args.adlib else load_items()
    if args.adlib:
        args.label = f"adlib-{args.label}"
    out_path = OUT_DIR / f"e2e-{args.label}.jsonl"
    stderr_path = OUT_DIR / f"e2e-{args.label}.stderr.log"
    command = [sys.executable, str(LAUNCHER), "--history", str(OUT_DIR / f"e2e-{args.label}.history.jsonl")]
    command += args.engine_args
    with open(stderr_path, "w", encoding="utf-8") as stderr_file, open(out_path, "w", encoding="utf-8") as out:
        proc = subprocess.Popen(
            command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=stderr_file, text=True,
            encoding="utf-8", env={**os.environ, "HF_HUB_OFFLINE": "1"},
        )
        ready = BENCH["_read_event"](proc, stderr_path)
        if ready.get("type") != "ready":
            raise RuntimeError(f"ready前に想定外のイベント：{ready}")
        for i in range(2):
            BENCH["_run_utterance"](proc, f"warmup-{i}", items[0]["wav"], stderr_path)
        for item in items:
            result = BENCH["_run_utterance"](proc, item["id"], item["wav"], stderr_path)
            row = {**item, "wav": str(item["wav"]), "label": args.label, "output": result["text"],
                   "raw": result["raw_text"], "total_latency_s": result["total_latency_s"]}
            out.write(json.dumps(row, ensure_ascii=False) + "\n")
        BENCH["_send"](proc, {"type": "shutdown"})
        proc.wait(timeout=60)
    print("done", out_path)


if __name__ == "__main__":
    main()

"""辞書の条件ごとに正式評価を実行し、整形へ渡した用語候補も発話ごとに記録する。

既存の計測（`runs/engine-multiasr/scripts/bench_engine.py`）と同じエンジン設定・送信手順を使い、
出力行の形式も同じにする。違いは、整形の直前に選ばれた用語候補を `<label>-selection.jsonl` へ残すことだけ。
実行場所：手元のMac（リポジトリ直下）。
    PYTHONPATH=runs/personal-ai-vocabulary .venv/bin/python runs/personal-ai-vocabulary/traced_eval.py \
        --arms Aplus A --sets frequent general real1 real2 real3
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import runpy
import subprocess
import sys

REPO = Path(__file__).resolve().parents[2]
WORK = REPO / "data/personal-ai-vocabulary/michiru-v1"
OUT = WORK / "formal-eval/traced"
BENCH = runpy.run_path(str(REPO / "runs/engine-multiasr/scripts/bench_engine.py"))

# 現行の既定と同じ3つの辞書。A+はこの後ろに36語の辞書を足す（同じ表記の語は読みがまとまる）。
CURRENT = [REPO / "data/text/glossary.jsonl", REPO / "data/text/glossary-cv.jsonl", REPO / "data/user/glossary.jsonl"]
FREQUENT = WORK / "dataset/glossary.jsonl"
# default と final は辞書を指定せず、アプリと同じくエンジンの既定の辞書一覧を使う。
# default は頻用語を既定に入れた時点（2026-12-05 17時台）、final は競合する語を除き、FPNの読みを足した後の既定。
ARMS = {"A": CURRENT, "B": [FREQUENT], "Aplus": [*CURRENT, FREQUENT], "default": [], "final": [],
        "kanjiA": [], "kanjiB": []}
# 辞書以外に起動引数を足す条件。kanjiA・kanjiBは、finalに漢字を読みに直す照合（案A・案B）を足したもの。
ARM_ENGINE_ARGS = {"kanjiA": ["--kanji-reading", "kanji"], "kanjiB": ["--kanji-reading", "kanji_hira"]}
# summarize.pyと同じ評価集合。
MANIFESTS = {
    "frequent": WORK / "test-scripted.jsonl",
    "general": REPO / "data/general-text/chat/say-manifest.jsonl",
    "real1": REPO / "data/dev-user/manifest-scripted.jsonl",
    "real2": REPO / "data/dev-user2/manifest.jsonl",
    "real3": REPO / "data/dev-user3/manifest.jsonl",
    # 頻用36語を本人が読んだ録音（2026-12-05）。最終評価だけに使い、学習にも辞書の読みの調整にも使わない。
    "real4": REPO / "data/dev-user4/manifest.jsonl",
}
# 以前の計測と同じ整形モデル・補助認識・入力形式・候補上限・warm-up回数。
ENGINE_ARGS = ["--asr", "haas-ja-v1.0-speechcpp-q8_0", "--formatter", "models/formatter/f1011-w33/mlx-4bit",
               "--aux-asr", "qwen3-asr-0.6b-8bit", "--formatter-input", "d", "--formatter-max-glossary", "48"]
WARMUP = 2


def traced_engine() -> None:
    """エンジンの用語候補の選択関数を包み、選ばれた表記を1回の整形ごとに1行で書き出す。"""
    import voiceime.engine as module
    from voiceime.engine.__main__ import main

    select = module.select_glossary_with_priority
    with Path(os.environ["VOICEIME_SELECTION_TRACE"]).open("x", encoding="utf-8") as trace:
        def traced(*args, **kwargs):
            """既存の選択結果をそのまま返し、表記の一覧だけを記録する。"""
            selected = select(*args, **kwargs)
            trace.write(json.dumps([entry.surface for entry in selected], ensure_ascii=False) + "\n")
            trace.flush()
            return selected

        module.select_glossary_with_priority = traced
        main()


def run(arm: str, name: str) -> None:
    """1つの辞書条件と評価集合を処理し、計測行・候補・メタ情報を新しいファイルへ保存する。"""
    label = f"{name}-{arm}"
    manifest = MANIFESTS[name]
    records = BENCH["read_manifest"](manifest)
    paths = {kind: OUT / f"{label}{suffix}" for kind, suffix in
             (("e2e", "-e2e.jsonl"), ("selection", "-selection.jsonl"), ("stderr", ".stderr.log"),
              ("history", ".history.jsonl"), ("meta", ".meta.json"))}
    glossary = ["--glossary", *map(str, ARMS[arm])] if ARMS[arm] else []
    command = [sys.executable, str(Path(__file__).resolve()), "--engine", *ENGINE_ARGS,
               *ARM_ENGINE_ARGS.get(arm, []), *glossary, "--history", str(paths["history"])]
    env = {**os.environ, "HF_HUB_OFFLINE": "1", "VOICEIME_SELECTION_TRACE": str(paths["selection"])}
    rows = []
    with paths["stderr"].open("x") as stderr:
        proc = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=stderr,
                                text=True, encoding="utf-8", env=env, cwd=REPO)
        try:
            ready = BENCH["_read_event"](proc, paths["stderr"])
            if ready.get("type") != "ready":
                raise RuntimeError(f"エンジンの準備に失敗: {ready}")
            warm = manifest.parent / records[0]["audio_path"]
            for index in range(WARMUP):
                BENCH["_run_utterance"](proc, f"warmup-{index}", warm, paths["stderr"])
            for record in records:
                result = BENCH["_run_utterance"](proc, record["id"], manifest.parent / record["audio_path"],
                                                 paths["stderr"])
                rows.append({"id": record["id"], "system": label, "stage": "e2e", "hyp": result["text"],
                             "latency_s": result["total_latency_s"], "asr_latency_s": result["asr_latency_s"],
                             "format_latency_s": result["format_latency_s"], "timings": result["timings"],
                             "format_ok": result["format_ok"], "raw_text": result["raw_text"]})
            BENCH["_send"](proc, {"type": "shutdown"})
            if proc.wait(timeout=30) != 0:
                raise RuntimeError(f"エンジンが正常終了しませんでした: {paths['stderr']}")
        finally:
            if proc.poll() is None:
                proc.terminate()
                proc.wait(timeout=10)
    selections = paths["selection"].read_text(encoding="utf-8").splitlines()
    # warm-upの分を除き、残りが発話と1対1で対応することを確かめる。
    selections = selections[WARMUP:]
    if len(selections) != len(rows):
        raise RuntimeError(f"候補の記録数が発話数と一致しません: {label} {len(selections)}/{len(rows)}")
    with paths["e2e"].open("x", encoding="utf-8") as output:
        for row in rows:
            output.write(json.dumps(row, ensure_ascii=False) + "\n")
    paths["selection"].write_text(
        "".join(json.dumps({"id": row["id"], "candidates": json.loads(line)}, ensure_ascii=False) + "\n"
                for row, line in zip(rows, selections, strict=True)), encoding="utf-8")
    paths["meta"].write_text(json.dumps({
        "label": label, "command": command, "manifest": str(manifest), "n_records": len(rows), "warmup": WARMUP,
        "git_commit": BENCH["git_commit"](), "format_fallbacks": sum(not row["format_ok"] for row in rows),
    }, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"{label}: {len(rows)}件", flush=True)


def main() -> None:
    """指定した条件と評価集合の組をすべて順に実行する。"""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--arms", nargs="+", choices=sorted(ARMS), required=True)
    parser.add_argument("--sets", nargs="+", choices=sorted(MANIFESTS), required=True)
    args = parser.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)
    for arm in args.arms:
        for name in args.sets:
            run(arm, name)


if __name__ == "__main__":
    if sys.argv[1:2] == ["--engine"]:
        sys.argv.pop(1)
        traced_engine()
    else:
        main()

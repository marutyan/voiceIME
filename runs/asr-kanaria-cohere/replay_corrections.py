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
import random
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


HISTORY = Path.home() / "Library/Application Support/voiceIME/history.jsonl"
# 訂正の発話の文脈として渡す、同じアプリの直前の発話の件数（エンジンの既定の`--context-utterances`と同じ）。
CONTEXT_UTTERANCES = 3


def history_contexts() -> dict[str, str]:
    """訂正の発話ごとに、実際の履歴で直前に同じアプリへ入った文（最大3件）をつないだ文脈を作る。

    古い履歴には時刻とsession_idが無いので、訂正の直す前の出力と同じ文・同じアプリの行を履歴から探し、
    その前の同じアプリの行を新しい順に使う。時間の上限（10分）は確かめられないので掛けない。
    """
    history = [json.loads(line) for line in open(HISTORY, encoding="utf-8")]
    contexts = {}
    for line in open(REPO / "data/user/corrections.jsonl", encoding="utf-8"):
        row = json.loads(line)
        index = next((i for i, h in enumerate(history)
                      if h.get("text") == row["model_output"] and h.get("app_name") == row.get("app_name")), None)
        if index is None:
            continue
        previous = [h["text"] for h in history[:index] if h.get("app_name") == row.get("app_name") and h.get("text")]
        contexts[Path(row["audio_path"]).stem] = "\n".join(previous[-CONTEXT_UTTERANCES:])
    return contexts


def general_collision_contexts(items: list[dict]) -> dict[str, str]:
    """一般会話の文ごとに、その文の一般語と読みが重なる辞書の用語（無ければよく使う用語）を1つ選び、その用語を含む短い文を文脈にする。

    文脈に用語があっても、話していない用語に書き換えないかを確かめるために使う（衝突の文脈）。
    用語の探し方は学習の文脈づくり（datagen/context/build_context.py）と同じ規則にする。
    """
    sys.path.insert(0, str(REPO / "datagen/context"))
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from build_context import build_reading_index, collision_surfaces
    # 一般会話の文は漢字かな交じりなので、macOS標準の単語区切りで漢字を読みに直してから照合する
    # （12-05の実験の実装を評価用に写したもの。kanji_reading.py）。
    from kanji_reading import kanji_reading_text

    from voiceime.engine.__main__ import _default_glossaries

    paths = [path for path in _default_glossaries() if path.exists()]
    reading_index = build_reading_index(paths)
    max_len = max(len(reading) for reading in reading_index)
    manifest = {json.loads(line)["id"]: json.loads(line) for line in open(MANIFESTS["general"], encoding="utf-8")}
    frequent_terms = [
        json.loads(line)["surface"]
        for name in ("glossary-frequent.jsonl", "glossary-models.jsonl")
        for line in open(REPO / "data/text" / name, encoding="utf-8") if line.strip()
    ]
    contexts = {}
    rng = random.Random(0)
    for item in items:
        if item["set"] != "general":
            continue
        row = manifest[item["id"]]
        kana = kanji_reading_text(row["spoken_text"], "kanji_hira") or row["spoken_text"]
        row = {**row, "spoken_text_kana": kana, "terms": []}
        surfaces = sorted(collision_surfaces(row, reading_index, max_len))
        # 読みが重なる用語が無い文には、よく使う用語（頻用語とモデル名）からランダムに選んだ語の文脈を付け、
        # 話題と関係ない文脈の用語を文へ入れないかを見る。
        term = rng.choice(surfaces) if surfaces else rng.choice(frequent_terms)
        contexts[item["id"]] = f"{term}の設定を確認した。"
    return contexts


def run_utterance(proc, item: dict, stderr_path: Path, context_text: str | None) -> dict:
    """1発話を送り、resultを返す。本人録音はアプリ名を付けてエンジンの直前の発話の記憶を使えるようにし、
    訂正は記憶を使わず（アプリ名なし）、履歴から作った文脈を`context_text`で渡す。"""
    start = {"type": "start", "session_id": item["id"]}
    if item["set"] in ("corrections", "general") and context_text:
        start["context_text"] = context_text
    elif item["set"] != "corrections":
        start["app"] = {"name": f"eval-{item['set']}"}
    BENCH["_send"](proc, start)
    BENCH["_send"](proc, {"type": "segment", "session_id": item["id"], "seq": 0, "wav_path": str(item["wav"])})
    BENCH["_send"](proc, {"type": "finish", "session_id": item["id"], "mode": "formatted"})
    while True:
        event = BENCH["_read_event"](proc, stderr_path)
        if event.get("type") == "partial":
            continue
        if event.get("type") == "result" and event.get("session_id") == item["id"]:
            return event
        raise RuntimeError(f"想定外のイベント：{event}")


def main() -> None:
    """全発話を1件ずつエンジンへ送り、整形後の文と遅延を書き出す。"""
    parser = argparse.ArgumentParser()
    parser.add_argument("--label", required=True)
    parser.add_argument("--history-context", action="store_true",
                        help="訂正の発話に、実際の履歴の直前の発話を文脈として渡す")
    parser.add_argument("--general-collision-context", action="store_true",
                        help="一般会話の文に、読みが重なる用語を含む文脈を渡す（話していない用語が出ないかを見る）")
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
        contexts = history_contexts() if args.history_context else {}
        if args.general_collision_context:
            contexts.update(general_collision_contexts(items))
        for item in items:
            result = run_utterance(proc, item, stderr_path, contexts.get(item["id"]))
            row = {**item, "wav": str(item["wav"]), "label": args.label, "output": result["text"],
                   "context_text": contexts.get(item["id"]),
                   "raw": result["raw_text"], "total_latency_s": result["total_latency_s"]}
            out.write(json.dumps(row, ensure_ascii=False) + "\n")
        BENCH["_send"](proc, {"type": "shutdown"})
        proc.wait(timeout=60)
    print("done", out_path)


if __name__ == "__main__":
    main()

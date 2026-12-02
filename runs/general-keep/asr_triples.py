"""一般の話題の文を合成音声にして手元の認識の構成へ通し、整形モデルへ渡る3つの欄（1回目・結合文・Qwen の仮説）を集める。

「書き換えない例」を、実際の使用と同じ入力の形（実際の認識結果）で学習・評価するための材料づくりに使う。
音声は macOS の `say` で作る（声は行ごとに順に替える）。認識は既定の構成（主ASR、補助ASR、用語をヒントにした2回目）で、
整形は呼ばない。途中で止めても、済んだ行は飛ばして再開できる。

使い方（手元のPC、リポジトリのルートから）:
    HF_HUB_OFFLINE=1 uv run python runs/general-keep/asr_triples.py --rows A.jsonl B.jsonl \
        --audio-dir data/general-text/keep-audio --out data/general-text/keep-asr-triples.jsonl
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
# 行ごとに順に使う日本語の声。1つの声の癖だけを学ばせないために替える。
VOICES = ("Kyoko", "Eddy (Japanese (Japan))", "Flo (Japanese (Japan))", "Reed (Japanese (Japan))",
          "Sandy (Japanese (Japan))", "Shelley (Japanese (Japan))")
# 子プロセスのエンジンが3つの欄を書き出すファイルを受け取る環境変数。
TRIPLES_ENV = "VOICEIME_TRIPLES_OUT"
# `say` の1文あたりの時間切れ（秒）。通常は1秒前後で終わる。
SAY_TIMEOUT_S = 60
GLOSSARIES = ("data/text/glossary.jsonl", "data/user/glossary.jsonl", "data/text/glossary-cv.jsonl")


def synthesize(text: str, voice: str, wav: Path) -> str:
    """`say` で16kHz・16bit・モノラルの WAV を作り、使った声を返す。

    `say` はまれに固まるので時間切れを置き、切れたら作りかけを消して既定の声でやり直す。
    """
    for candidate in (voice, VOICES[0]):
        try:
            subprocess.run(["say", "-v", candidate, "-o", str(wav), "--data-format=LEI16@16000", text],
                           check=True, timeout=SAY_TIMEOUT_S)
            return candidate
        except subprocess.TimeoutExpired:
            wav.unlink(missing_ok=True)
    raise RuntimeError(f"音声を作れません: {wav.name}")


def engine_child() -> None:
    """エンジンを起動する子プロセス。整形の直前で3つの欄を書き出し、整形は行わず認識の文を返す。"""
    from voiceime.engine import RecognitionEngine
    from voiceime.engine.__main__ import main

    out = open(os.environ[TRIPLES_ENV], "a", encoding="utf-8")

    def record_inputs(self, raw_text, glossary, mode, screen_glossary=None, selection_text=None,
                      formatter_input=None, *, timings):
        fields = None if formatter_input is None else {
            "first_pass": formatter_input.first_pass, "combined_text": formatter_input.combined_text,
            "qwen_hypothesis": formatter_input.qwen_hypothesis}
        out.write(json.dumps({"raw_text": raw_text, "input": fields}, ensure_ascii=False) + "\n")
        out.flush()
        return raw_text, True

    RecognitionEngine._format_text = record_inputs
    main()


def send(proc: subprocess.Popen, message: dict) -> None:
    """エンジンへ要求を1件送る。"""
    proc.stdin.write(json.dumps(message, ensure_ascii=False) + "\n")
    proc.stdin.flush()


def transcribe(proc: subprocess.Popen, session_id: str, wav: Path) -> dict:
    """1発話を送り、結果のイベントを返す。"""
    send(proc, {"type": "start", "session_id": session_id})
    send(proc, {"type": "segment", "session_id": session_id, "seq": 0, "wav_path": str(wav)})
    send(proc, {"type": "finish", "session_id": session_id, "mode": "formatted"})
    while True:
        line = proc.stdout.readline()
        if not line:
            raise RuntimeError("エンジンが予期せず終了しました")
        event = json.loads(line)
        if event.get("type") == "partial":
            continue
        if event.get("type") == "result" and event.get("session_id") == session_id:
            return event
        raise RuntimeError(f"想定外のイベント: {event}")


def main() -> None:
    """音声を作り、認識へ通して、行ごとの3つの欄を保存する。"""
    if os.environ.get(TRIPLES_ENV) and "--engine-child" in sys.argv:
        sys.argv.remove("--engine-child")
        engine_child()
        return
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rows", type=Path, nargs="+", required=True, help="`id` と `spoken_text` を持つ JSONL")
    parser.add_argument("--audio-dir", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    rows = [json.loads(line) for path in args.rows for line in path.open(encoding="utf-8")]
    args.audio_dir.mkdir(parents=True, exist_ok=True)
    done = {json.loads(line)["id"] for line in args.out.open(encoding="utf-8")} if args.out.exists() else set()
    todo = [(i, r) for i, r in enumerate(rows) if r["id"] not in done]
    print(f"全 {len(rows)} 行、済み {len(done)} 行、残り {len(todo)} 行", flush=True)
    if not todo:
        return
    raw_path = args.out.with_suffix(".engine-inputs.tmp.jsonl")
    raw_path.unlink(missing_ok=True)
    command = [sys.executable, str(Path(__file__).resolve()), "--engine-child", "--formatter-input", "d",
               "--aux-asr", "qwen3-asr-0.6b-8bit", "--glossary", *GLOSSARIES,
               "--history", str(args.out.with_suffix(".history.tmp.jsonl")), "--no-speculate"]
    env = {**os.environ, "HF_HUB_OFFLINE": "1", TRIPLES_ENV: str(raw_path)}
    with open(args.out.with_suffix(".stderr.log"), "w", encoding="utf-8") as stderr:
        proc = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=stderr, text=True,
                                encoding="utf-8", env=env, cwd=REPO)
        try:
            if json.loads(proc.stdout.readline()).get("type") != "ready":
                raise RuntimeError("エンジンが ready を返しません")
            with args.out.open("a", encoding="utf-8") as out, raw_path.open(encoding="utf-8") as raw:
                for n, (index, row) in enumerate(todo, 1):
                    voice = VOICES[index % len(VOICES)]
                    wav = args.audio_dir / f"{row['id']}.wav"
                    if not wav.exists():
                        voice = synthesize(row["spoken_text"], voice, wav)
                    event = transcribe(proc, row["id"], wav)
                    line = raw.readline()
                    # 認識の文が空のときは整形の段へ進まず、欄は記録されない。
                    recorded = json.loads(line) if line else {"input": None}
                    out.write(json.dumps({"id": row["id"], "voice": voice, "raw_text": event.get("raw_text"),
                                          "input": recorded["input"]}, ensure_ascii=False) + "\n")
                    out.flush()
                    if n % 200 == 0:
                        print(f"{n}/{len(todo)}", flush=True)
        finally:
            proc.stdin.close()
            proc.wait(timeout=60)
    raw_path.unlink(missing_ok=True)
    args.out.with_suffix(".history.tmp.jsonl").unlink(missing_ok=True)


if __name__ == "__main__":
    main()

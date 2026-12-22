"""`replay_corrections.py`の出力を、構成ごとに集計する。

- 本人録音（台本あり4組）：整形後のCER、用語の正答（正しい表記で出た数）、遅延。従来の評価と同じ指標。
- 訂正の音声：本人が直した文と、句読点・空白・大文字小文字を除いて一致した件数と、CER。
集計値だけを`runs/asr-kanaria-cohere/summary-e2e.json`へ保存する（書き起こしは含めない）。

実行例（手元のMac、リポジトリの直下で）：
    PYTHONPATH=src .venv/bin/python scripts/eval/summarize_e2e.py current aux-cohere2
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

from voiceime.eval.metrics import calculate_cer, calculate_term_accuracy, normalize_for_cer, summarize_latency

REPO = Path(__file__).resolve().parents[2]
IN_DIR = REPO / "data/asr-kanaria-cohere"
SETS = ("real1", "real2", "real3", "real4", "corrections", "general")
# 英字の語。正解に無い英字の語が出力に出たかの判定に使う。
ASCII_WORD = re.compile(r"[A-Za-z][A-Za-z0-9.+-]*")


def ascii_words(text: str) -> set[str]:
    """文に含まれる英字の語を小文字でまとめて返す。"""
    return {word.lower() for word in ASCII_WORD.findall(text)}


def summarize(label: str) -> dict:
    """1つの構成の結果を評価集合ごとに集計する。"""
    rows = [json.loads(line) for line in open(IN_DIR / f"e2e-{label}.jsonl", encoding="utf-8")]
    result = {}
    for name in (*SETS, "real1-4"):
        part = [r for r in rows if r["set"] == name or (name == "real1-4" and r["set"].startswith("real"))]
        if not part:
            continue
        correct = sum(calculate_term_accuracy(r["terms"], r["glossary"], r["output"])["correct"] for r in part)
        total = sum(len(r["terms"]) for r in part)
        latency = summarize_latency(r["total_latency_s"] for r in part)
        result[name] = {
            "n": len(part),
            "cer": calculate_cer([r["reference"] for r in part], [r["output"] for r in part])["rate"],
            "terms": f"{correct}/{total}",
            "exact_match": sum(normalize_for_cer(r["reference"]) == normalize_for_cer(r["output"]) for r in part),
            # 正解に無い英字の語が出力に出た発話の数。辞書に語を足して「話していない用語」が増えないかを見る。
            "unspoken_english": sum(bool(ascii_words(r["output"]) - ascii_words(r["reference"])) for r in part),
            "latency_p50_s": latency["median_s"],
            "latency_p90_s": latency["p90_s"],
        }
    return result


if __name__ == "__main__":
    summary = {label: summarize(label) for label in sys.argv[1:]}
    out_path = REPO / "runs/asr-kanaria-cohere/summary-e2e.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(summary, ensure_ascii=False, indent=1))
    print("| 構成 | 集合 | 件数 | CER | 用語 | 完全一致 | 話していない英字の語が出た発話 | 遅延 p50 / p90 |")
    print("|---|---|---:|---:|---:|---:|---:|---:|")
    for name in (*SETS, "real1-4"):
        for label, sets in summary.items():
            if name not in sets:
                continue
            s = sets[name]
            print(f"| {label} | {name} | {s['n']} | {s['cer']:.2%} | {s['terms']} | {s['exact_match']} | "
                  f"{s['unspoken_english']} | {s['latency_p50_s']:.2f} / {s['latency_p90_s']:.2f}s |")

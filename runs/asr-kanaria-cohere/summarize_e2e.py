"""`replay_corrections.py`の出力を、構成ごとに集計する。

- 本人録音（台本あり4組）：整形後のCER、用語の正答（正しい表記で出た数）、遅延。従来の評価と同じ指標。
- 訂正の音声：本人が直した文と、句読点・空白・大文字小文字を除いて一致した件数と、CER。
集計値だけを`runs/asr-kanaria-cohere/summary-e2e.json`へ保存する（書き起こしは含めない）。

実行例（手元のMac、リポジトリの直下で）：
    PYTHONPATH=src .venv/bin/python runs/asr-kanaria-cohere/summarize_e2e.py current aux-cohere2
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from voiceime.eval.metrics import calculate_cer, calculate_term_accuracy, normalize_for_cer, summarize_latency

REPO = Path(__file__).resolve().parents[2]
IN_DIR = REPO / "data/asr-kanaria-cohere"
SETS = ("real1", "real2", "real3", "real4", "corrections")


def summarize(label: str) -> dict:
    """1つの構成の結果を評価集合ごとに集計する。"""
    rows = [json.loads(line) for line in open(IN_DIR / f"e2e-{label}.jsonl", encoding="utf-8")]
    result = {}
    for name in (*SETS, "real1-4"):
        part = [r for r in rows if r["set"] == name or (name == "real1-4" and r["set"].startswith("real"))]
        correct = sum(calculate_term_accuracy(r["terms"], r["glossary"], r["output"])["correct"] for r in part)
        total = sum(len(r["terms"]) for r in part)
        latency = summarize_latency(r["total_latency_s"] for r in part)
        result[name] = {
            "n": len(part),
            "cer": calculate_cer([r["reference"] for r in part], [r["output"] for r in part])["rate"],
            "terms": f"{correct}/{total}",
            "exact_match": sum(normalize_for_cer(r["reference"]) == normalize_for_cer(r["output"]) for r in part),
            "latency_p50_s": latency["median_s"],
            "latency_p90_s": latency["p90_s"],
        }
    return result


if __name__ == "__main__":
    summary = {label: summarize(label) for label in sys.argv[1:]}
    (REPO / "runs/asr-kanaria-cohere/summary-e2e.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1))
    print("| 構成 | 集合 | 件数 | CER | 用語 | 完全一致 | 遅延 p50 / p90 |")
    print("|---|---|---:|---:|---:|---:|---:|")
    for name in (*SETS, "real1-4"):
        for label, sets in summary.items():
            s = sets[name]
            print(f"| {label} | {name} | {s['n']} | {s['cer']:.2%} | {s['terms']} | {s['exact_match']} | "
                  f"{s['latency_p50_s']:.2f} / {s['latency_p90_s']:.2f}s |")

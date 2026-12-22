"""`run_asr.py`の出力を、ASRごとにCER・用語・遅延で集計し、表（Markdown）とJSONで出す。

- CER：正解と出力の両方で、その発話の用語の表記を読みへ置き換えてから測る（英字とカタカナの書き方の違いを
  ASRの誤りに数えないため）。訂正の音声は用語の一覧が無いので、そのままの文で測る。訂正の正解は整形後の文で
  フィラーを含まないため、値は高めに出る。ASRどうしの比較にだけ使う。
- 用語：正しい表記のまま出た数（exact）と、表記か辞書の読みのどれかで出た数（loose）。looseは、辞書の照合で
  整形の候補に入りうるかの目安になる。
集計値だけを`runs/asr-kanaria-cohere/summary.json`へ保存する（書き起こしは含めない）。

実行例（手元のMac、リポジトリの直下で）：
    PYTHONPATH=src .venv/bin/python scripts/eval/summarize_asr.py haas-q8 kanaria-greedy ...
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from voiceime.eval.metrics import (
    calculate_cer,
    calculate_term_accuracy,
    replace_glossary_surfaces_with_readings,
    summarize_latency,
)

REPO = Path(__file__).resolve().parents[2]
IN_DIR = REPO / "data/asr-kanaria-cohere"
GROUPS = {"本人録音（台本あり4組、184）": ("dev-user", "dev-user2", "dev-user3", "dev-user4"), "訂正の音声（74）": ("corrections",)}


def summarize(system: str) -> dict:
    """1つのASRの結果を、評価集合のまとまりごとに集計する。"""
    rows = [json.loads(line) for line in open(IN_DIR / f"{system}.jsonl", encoding="utf-8")]
    result: dict = {}
    for group, sets in GROUPS.items():
        part = [row for row in rows if row["set"] in sets and not row["id"].startswith("dev-user-f")]
        refs = [replace_glossary_surfaces_with_readings(r["reference"], r["glossary"]) for r in part]
        hyps = [replace_glossary_surfaces_with_readings(r["hypothesis"], r["glossary"]) for r in part]
        exact = loose = total = 0
        for row in part:
            term = calculate_term_accuracy(row["terms"], row["glossary"], row["hypothesis"])
            exact += term["correct"]
            loose += term["loose_correct"]
            total += term["total"]
        latency = summarize_latency(row["latency_s"] for row in part)
        result[group] = {
            "n": len(part),
            "cer": calculate_cer(refs, hyps)["rate"],
            "terms_exact": exact,
            "terms_loose": loose,
            "terms_total": total,
            "latency_p50_s": latency["median_s"],
            "latency_p90_s": latency["p90_s"],
            "rtfx": sum(r["audio_s"] for r in part) / sum(r["latency_s"] for r in part),
        }
    return result


if __name__ == "__main__":
    summary = {system: summarize(system) for system in sys.argv[1:]}
    out_path = REPO / "runs/asr-kanaria-cohere/summary.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(summary, ensure_ascii=False, indent=1))
    for group in GROUPS:
        print(f"\n### {group}\n")
        print("| ASR | CER | 用語（表記） | 用語（表記か読み） | 遅延 p50 / p90 | RTFx |")
        print("|---|---:|---:|---:|---:|---:|")
        for system, groups in summary.items():
            g = groups[group]
            terms = f"{g['terms_exact']}/{g['terms_total']}" if g["terms_total"] else "–"
            loose = f"{g['terms_loose']}/{g['terms_total']}" if g["terms_total"] else "–"
            print(
                f"| {system} | {g['cer']:.2%} | {terms} | {loose} | "
                f"{g['latency_p50_s']:.3f} / {g['latency_p90_s']:.3f}s | {g['rtfx']:.0f} |"
            )

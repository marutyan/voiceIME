"""4つの選び方について、用語選択にかかる時間を手元のPC（MacのCPU）で測る。

エンジンは1発話でヒント用（上限20）と整形の一覧用（上限48）の2回選ぶため、その2回の合計を1発話の時間とする。
入力は通常のval 1,000発話の「Haas初回＋改行＋元のQwen」で、評価と同じ。辞書はF3の辞書（新規表記は後回し）。
索引を作る時間（エンジンの起動時に1回）も別に測る。

使い方（手元のPC）：uv run python runs/glossary-selection/time_selection.py <辞書と入力のフォルダ> <出力JSON>
"""
from __future__ import annotations

import json
import platform
import statistics
import sys
import time
from dataclasses import replace
from pathlib import Path

from voiceime.formatter.glossary import DEFAULT_MAX_ENTRIES, DEFAULT_MIN_SCORE, GlossaryIndex, load_glossary

# 1発話あたりの繰り返し回数。発話ごとに中央値を取り、一時的な負荷の影響を抑える。
ROUNDS = 3
# エンジンの整形の一覧の上限（engine.__main__ の既定値と同じ）。
FORMATTER_CAP = 48
RULES = {
    "current": (False, False, DEFAULT_MIN_SCORE),
    "h": (True, False, DEFAULT_MIN_SCORE),
    "hf": (True, True, DEFAULT_MIN_SCORE),
    "hft": (True, True, 70.0),
}


def read(path: Path) -> list[dict]:
    """JSONLを順序どおりに読む。"""
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def entries(folder: Path, homophone: bool):
    """評価と同じ辞書（基準v1・v2、新規表記は後回し、慣習読みと同音の読みは選択専用）。"""
    alt = [folder / "glossary-custom-readings-f3.jsonl"]
    if homophone:
        alt.append(folder / "glossary-homophone-readings-f3.jsonl")
    extra = folder / "glossary-v3-additions-f3.jsonl"
    loaded = load_glossary(folder / "glossary-v1.jsonl", folder / "glossary-v2.jsonl", extra, alt_readings_path=alt)
    extra_surfaces = {r["surface"] for r in read(extra)}
    return [replace(e, priority=False) if e.surface in extra_surfaces else e for e in loaded]


def main() -> None:
    """条件ごとに索引を作る時間と、1発話あたりの選択時間を測ってJSONへ書く。"""
    folder, output = Path(sys.argv[1]), Path(sys.argv[2])
    haas = {r["id"]: r["hyp"] for r in read(folder / "haas-plus-qwen06-val-plain.jsonl")}
    qwen = {r["id"]: r["hyp"] for r in read(folder / "multiasr-val-qwen06-firstpass.jsonl")}
    texts = [haas[i] + "\n" + qwen[i] for i in haas]
    indexes, build = {}, {}
    for name, (homophone, fuzzy, min_score) in RULES.items():
        loaded = entries(folder, homophone)
        start = time.perf_counter()
        indexes[name] = GlossaryIndex(loaded, fuzzy_alt_readings=fuzzy, min_score=min_score)
        build[name] = round(time.perf_counter() - start, 3)
    per_text = {name: [[] for _ in texts] for name in RULES}
    for _ in range(ROUNDS):
        # 条件を交互に回し、計測中の負荷の変化が特定の条件に偏らないようにする。
        for position, text in enumerate(texts):
            for name, index in indexes.items():
                start = time.perf_counter()
                index.select(text, DEFAULT_MAX_ENTRIES)
                index.select(text, FORMATTER_CAP)
                per_text[name][position].append(time.perf_counter() - start)
    result = {"machine": platform.platform(), "processor": platform.processor(), "python": platform.python_version(),
              "utterances": len(texts), "rounds": ROUNDS, "index_build_s": build, "per_utterance_ms": {}}
    for name in RULES:
        # 発話ごとに繰り返しの中央値を取り、その分布を要約する。
        values = sorted(1000 * statistics.median(v) for v in per_text[name])
        result["per_utterance_ms"][name] = {
            "median": round(statistics.median(values), 2), "mean": round(statistics.mean(values), 2),
            "p90": round(values[int(0.9 * len(values))], 2), "max": round(values[-1], 2)}
    output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n")
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()

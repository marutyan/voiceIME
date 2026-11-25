"""F3-customとFULL-scratch（同じF3の辞書）の通常文・専用文のCER差を、行の復元抽出（2,000回、seed 0）で区間推定する。

集計CERは行ごとの編集数の和を参照文字数の和で割った値で、採点（calculate_cer）と同じ定義。
"""
from __future__ import annotations

import json
import random
from pathlib import Path

from voiceime.eval.metrics import calculate_cer

HOME = Path.home()
F3 = HOME / "voiceime-work-f3custom"
JOBS = json.loads((F3 / "evaluation/inputs/jobs.json").read_text())


def read(path):
    """JSONLを順序どおりに読む。"""
    with open(path, encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def edits(model: str, split: str, refs: list[dict]) -> list[tuple[int, int]]:
    """行ごとの（編集数、参照文字数）。"""
    hyps = {r["id"]: r["hyp"] for r in read(F3 / "evaluation" / model / "inference" / f"{split}.jsonl")}
    out = []
    for r in refs:
        c = calculate_cer([r["target_text"]], [hyps[r["id"]]])
        out.append((c["edit_errors"], c["reference_characters"]))
    return out


def interval(a, b, seed=0, rounds=2000):
    """差（b−a、ポイント）の点推定と95%区間。"""
    rng = random.Random(seed)
    n = len(a)
    rate = lambda xs, idx: sum(xs[i][0] for i in idx) / max(1, sum(xs[i][1] for i in idx))
    full = range(n)
    point = 100 * (rate(b, full) - rate(a, full))
    diffs = sorted(100 * (rate(b, idx) - rate(a, idx)) for idx in ([rng.randrange(n) for _ in full] for _ in range(rounds)))
    return {"rows": n, "diff_pt": round(point, 3), "ci95": [round(diffs[49], 3), round(diffs[1949], 3)],
            "better_worse_same": [sum(y[0] < x[0] for x, y in zip(a, b)), sum(y[0] > x[0] for x, y in zip(a, b)),
                                  sum(y[0] == x[0] for x, y in zip(a, b))]}


def main() -> None:
    """全体と言い直し・箇条書きの区分を evaluation/bootstrap.json に保存する。"""
    result = {}
    for split in ("val", "test-novel", "val-custom", "novel-custom", "add-custom"):
        refs = read(JOBS[split]["manifest"])
        groups = {"all": refs}
        if split in ("val", "test-novel"):
            for tag in ("self_correction", "list"):
                groups[tag] = [r for r in refs if tag in (r.get("tags") or [])]
        for name, rows in groups.items():
            result[f"{split}/{name}"] = interval(edits("FULL-scratch", split, rows), edits("F3-custom", split, rows))
    (F3 / "evaluation/bootstrap.json").write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n")
    print(json.dumps(result, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()

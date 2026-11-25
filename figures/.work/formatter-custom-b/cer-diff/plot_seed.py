#!/usr/bin/env python3
"""F3b-subをseed 0と1で学習した2本の、FULL-scratch（同じ辞書）とのCER差と95%区間を区分ごとに並べる。
2本の点の離れ方が、学習のseedだけによるばらつきの大きさを示す。

元データ: runs/formatter-custom-b/bootstrap-s1.json（行の復元抽出2,000回、seed 0）
出力: figures/formatter-custom-b/cer-diff/seed-cer-diff.png
"""

import json
import sys
from pathlib import Path

import matplotlib.pyplot as plt

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from method_styles import METHOD_STYLES  # noqa: E402
from plot import GROUPS  # noqa: E402

import paperstyle as ps  # noqa: E402

ROOT = Path(__file__).resolve().parents[4]
SOURCE = ROOT / "runs/formatter-custom-b/bootstrap-s1.json"
OUTPUT = ROOT / "figures/formatter-custom-b/cer-diff/seed-cer-diff.png"
# （bootstrap-s1.json の条件名、凡例）。同じ条件の別seedなので同じ色にし、seed 1は白抜きの印で区別する。
RUNS = (("F3b-sub", "F3b-sub（seed 0）"), ("F3b-sub-s1", "F3b-sub（seed 1）"))


def main() -> None:
    """区分ごとにseed 0と1の差と区間を横向きの点と線で描く。"""
    ps.use("screen")
    data = json.loads(SOURCE.read_text(encoding="utf-8"))
    style = METHOD_STYLES["F3b-sub"]
    figure, axis = plt.subplots(figsize=(10.0, 5.0), layout="constrained")
    for row, (key, _) in enumerate(GROUPS):
        for i, (name, label) in enumerate(RUNS):
            item = data[f"{name} - FULL-scratch/{key}"]
            low, high = item["ci95"]
            y = row + (i - 0.5) * 0.3
            axis.plot([low, high], [y, y], color=style["color"], lw=2.0)
            axis.plot(item["diff_pt"], y, marker=style["marker"], color=style["color"], ms=8,
                      mfc=style["color"] if i == 0 else "white", mec=style["color"] if i else "white",
                      mew=1.5 if i else 0.8, ls="none", label=label if row == 0 else None)
    axis.axvline(0, color="black", lw=1.0)
    axis.set_yticks(range(len(GROUPS)), [label for _, label in GROUPS])
    axis.invert_yaxis()
    axis.set_xlabel("CERの差（ポイント、各学習 − FULL-scratch）。右ほど悪い")
    figure.legend(loc="outside upper center", ncol=2, frameon=True)
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    figure.savefig(OUTPUT, dpi=150)


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""通常の評価でのCER差（各条件 − FULL-scratch＋同じ辞書）と95%区間を、区分ごとに並べる。

元データ: runs/formatter-custom-b/bootstrap.json（行の復元抽出2,000回、seed 0）
出力: figures/formatter-custom-b/cer-diff/regular-cer-diff.png
"""

import json
import sys
from pathlib import Path

import matplotlib.pyplot as plt

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import paperstyle as ps  # noqa: E402
from method_styles import METHOD_ORDER, METHOD_STYLES  # noqa: E402

ROOT = Path(__file__).resolve().parents[4]
SOURCE = ROOT / "runs/formatter-custom-b/bootstrap.json"
OUTPUT = ROOT / "figures/formatter-custom-b/cer-diff/regular-cer-diff.png"
# 縦に並べる区分（集合/区分）と表示名。
GROUPS = (("val/all", "val 全体（1,000行）"), ("val/self_correction", "val 言い直し（203行）"),
          ("val/list", "val 箇条書き（84行）"), ("test-novel/all", "test-novel 全体（500行）"),
          ("test-novel/self_correction", "test-novel 言い直し（111行）"),
          ("test-novel/list", "test-novel 箇条書き（50行）"))


def main() -> None:
    """区分ごとに3条件の差と区間を横向きの点と線で描く。"""
    ps.use("screen")
    data = json.loads(SOURCE.read_text(encoding="utf-8"))
    figure, axis = plt.subplots(figsize=(10.0, 6.0), layout="constrained")
    offsets = {name: (i - 1) * 0.24 for i, name in enumerate(METHOD_ORDER)}
    for row, (key, _) in enumerate(GROUPS):
        for name in METHOD_ORDER:
            item = data[f"{name} - FULL-scratch/{key}"]
            low, high = item["ci95"]
            y = row + offsets[name]
            style = METHOD_STYLES[name]
            axis.plot([low, high], [y, y], color=style["color"], lw=2.0)
            axis.plot(item["diff_pt"], y, marker=style["marker"], color=style["color"], ms=8,
                      mfc=style["color"], mec="white", ls="none",
                      label=name if row == 0 else None)
    axis.axvline(0, color="black", lw=1.0)
    axis.set_yticks(range(len(GROUPS)), [label for _, label in GROUPS])
    axis.invert_yaxis()
    axis.set_xlabel("CERの差（ポイント、各条件 − FULL-scratch）。右ほど悪い")
    # 凡例は区間の線と重ならないよう、図の上の専用の行に置く。区間の説明は記録のキャプションに書く。
    figure.legend(loc="outside upper center", ncol=3, frameon=True)
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    figure.savefig(OUTPUT, dpi=150)


if __name__ == "__main__":
    main()

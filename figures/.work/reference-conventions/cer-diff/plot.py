#!/usr/bin/env python3
"""F6-ref（正解文の書き方を統一した材料、seed 0・1の重みの平均）と、比較対象の F5-sc-soup01・F3b-sub-soup01 の
CER差と95%区間を、集合・区分ごとに並べる。正解文を直した val-r2 と元の val を並べ、評価専用の集合は点線より下に分けて描く。

元データ: runs/reference-conventions/bootstrap.json（行の復元抽出2,000回、seed 0。平均どうしの差）
出力: figures/reference-conventions/cer-diff/cer-diff.png
"""

import json
import sys
from pathlib import Path

import matplotlib.pyplot as plt

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import paperstyle as ps  # noqa: E402

ROOT = Path(__file__).resolve().parents[4]
SOURCE = ROOT / "runs/reference-conventions/bootstrap.json"
OUTPUT = ROOT / "figures/reference-conventions/cer-diff/cer-diff.png"
# 縦に並べる区分（集合/区分）と表示名。最後の3つは評価専用（判断に使わない）。
GROUPS = (("val-r2/all", "val-r2 全体"), ("val-r2/self_correction", "val-r2 言い直し行"), ("val-r2/list", "val-r2 箇条書き行"),
          ("val/all", "val 全体"), ("val/self_correction", "val 言い直し行"), ("val/list", "val 箇条書き行"),
          ("val-custom/all", "val-custom"), ("add-custom/all", "add-custom"),
          ("val-selfcorr-1to6/all", "val-selfcorr 型1〜6"),
          ("test-novel/all", "test-novel 全体（評価専用）"), ("test-novel/list", "test-novel 箇条書き行（評価専用）"),
          ("novel-custom/all", "novel-custom（評価専用）"))
# （比較の鍵、凡例、塗りつぶすか）。
PAIRS = (("F6-ref-soup01 - F5-sc-soup01", "F6-ref − F5-sc（2本の平均どうし）", True),
         ("F6-ref-soup01 - F3b-sub-soup01", "F6-ref − F3b-sub（2本の平均どうし）", False))


def main() -> None:
    """区分ごとに2つの差と区間を横向きの点と線で描く。"""
    ps.use("screen")
    data = json.loads(SOURCE.read_text(encoding="utf-8"))
    styles = ps.method_styles(baselines=[p[0] for p in PAIRS])
    figure, axis = plt.subplots(figsize=(11.0, 7.0), layout="constrained")
    for row, (key, _) in enumerate(GROUPS):
        for i, (pair, label, filled) in enumerate(PAIRS):
            item = data[f"{pair}/{key}"]
            low, high = item["ci95"]
            y = row + (i - 0.5) * 0.3
            style = styles[pair]
            axis.plot([low, high], [y, y], color=style["color"], lw=2.4 if filled else 1.4)
            axis.plot(item["diff_pt"], y, marker=style["marker"], color=style["color"], ms=8 if filled else 6,
                      mfc=style["color"] if filled else "white", mec=style["color"], mew=1.2, ls="none",
                      label=label if row == 0 else None)
    axis.axvline(0, color="black", lw=1.0)
    axis.axhline(len(GROUPS) - 3.5, color="gray", lw=0.8, ls="--")
    axis.set_yticks(range(len(GROUPS)), [label for _, label in GROUPS])
    axis.invert_yaxis()
    axis.set_xlabel("CERの差（ポイント、F6-ref − 比較対象）。左ほど F6-ref が良い")
    figure.legend(loc="outside upper center", ncol=2, frameon=True)
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    figure.savefig(OUTPUT, dpi=150)


if __name__ == "__main__":
    main()

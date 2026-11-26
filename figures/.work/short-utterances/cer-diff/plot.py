#!/usr/bin/env python3
"""F7-short（短い発話の追加行を足した材料、seed 0・1の重みの平均）と、既定の F5-sc-soup01 の CER差と95%区間を、
集合・区分ごとに並べる。val-short は差が大きいため左の枠に分け、評価専用の集合は右の枠の点線より下に描く。
val-short の (b)（正解が空）は CER が定義できないため描かない。

元データ: runs/short-utterances/bootstrap.json（行の復元抽出2,000回、seed 0。平均どうしの差）
出力: figures/short-utterances/cer-diff/cer-diff.png
"""

import json
import sys
from pathlib import Path

import matplotlib.pyplot as plt

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import paperstyle as ps  # noqa: E402

ROOT = Path(__file__).resolve().parents[4]
SOURCE = ROOT / "runs/short-utterances/bootstrap.json"
OUTPUT = ROOT / "figures/short-utterances/cer-diff/cer-diff.png"
PAIR = "F7-short-soup01 - F5-sc-soup01"
# 左の枠（val-short、差が大きい）と右の枠（ほかの集合、差が小さい）に分けて描く。右の枠の最後の2つは評価専用（判断に使わない）。
SHORT_GROUPS = (("val-short/all", "val-short 全体"), ("val-short/a", "val-short (a) 短い日常語"),
                ("val-short/c", "val-short (c) 短い発話の用語"))
OTHER_GROUPS = (("val/all", "val 全体"), ("val-r2/all", "val-r2 全体"), ("val/self_correction", "val 言い直し行"),
                ("val/list", "val 箇条書き行"), ("val-custom/all", "val-custom"), ("add-custom/all", "add-custom"),
                ("val-selfcorr-1to6/all", "val-selfcorr 型1〜6"), ("val-selfcorr/type2", "val-selfcorr 型2"),
                ("val-selfcorr/type4", "val-selfcorr 型4"), ("val-selfcorr-t6/all", "val-selfcorr 型6"),
                ("test-novel/all", "test-novel（評価専用）"), ("novel-custom/all", "novel-custom（評価専用）"))


def draw(axis, data: dict, groups: tuple, style: dict, label: bool) -> None:
    """区分ごとの差と区間を横向きの点と線で描き、数値を右に添える。"""
    for row, (key, _) in enumerate(groups):
        item = data[f"{PAIR}/{key}"]
        low, high = item["ci95"]
        axis.plot([low, high], [row, row], color=style["color"], lw=2.4)
        axis.plot(item["diff_pt"], row, marker=style["marker"], color=style["color"], ms=8, ls="none",
                  label="F7-short − F5-sc（2本の平均どうし）" if label and row == 0 else None)
        axis.annotate(f"{item['diff_pt']:+.2f}（{low:+.2f}〜{high:+.2f}）", (item["diff_pt"], row), xytext=(0, 9),
                      textcoords="offset points", ha="center", fontsize=9, color="dimgray")
    axis.axvline(0, color="black", lw=1.0)
    axis.set_yticks(range(len(groups)), [name for _, name in groups])
    axis.set_ylim(len(groups) - 0.5, -0.7)


def main() -> None:
    """val-short と、ほかの集合を別の横軸の枠に描く。"""
    ps.use("screen")
    data = json.loads(SOURCE.read_text(encoding="utf-8"))
    style = ps.method_styles(baselines=[PAIR])[PAIR]
    figure, (left, right) = plt.subplots(1, 2, figsize=(15.0, 6.5), layout="constrained",
                                         gridspec_kw={"width_ratios": [1, 1.25]})
    draw(left, data, SHORT_GROUPS, style, True)
    draw(right, data, OTHER_GROUPS, style, False)
    right.axhline(len(OTHER_GROUPS) - 2.5, color="gray", lw=0.8, ls="--")
    left.set_title("短い発話の評価 val-short（233行）")
    right.set_title("これまでの評価集合")
    for axis in (left, right):
        axis.set_xlabel("CERの差（ポイント、F7-short − F5-sc）。左ほど F7-short が良い")
    figure.legend(loc="outside upper center", ncol=1, frameon=True)
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    figure.savefig(OUTPUT, dpi=150)


if __name__ == "__main__":
    main()

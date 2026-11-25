#!/usr/bin/env python3
"""F4-sc（言い直しの型の学習例を追加、seed 0・1の重みの平均）と既定の F3b-sub-soup01 のCER差と95%区間を、
集合・区分ごとに並べる。判断に使う集合（val、val-custom、add-custom、val-selfcorr）と評価専用の集合を分けて描く。

元データ: runs/selfcorrection-patterns/bootstrap.json（行の復元抽出2,000回、seed 0。平均どうしの差と、同じseedどうしの差）
出力: figures/selfcorrection-patterns/cer-diff/cer-diff.png
"""

import json
import sys
from pathlib import Path

import matplotlib.pyplot as plt

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import paperstyle as ps  # noqa: E402

ROOT = Path(__file__).resolve().parents[4]
SOURCE = ROOT / "runs/selfcorrection-patterns/bootstrap.json"
OUTPUT = ROOT / "figures/selfcorrection-patterns/cer-diff/cer-diff.png"
# 縦に並べる区分（集合/区分）と表示名。最後の3つは評価専用（判断に使わない）。
GROUPS = (("val-selfcorr/type1", "val-selfcorr 型1 繰り返し"), ("val-selfcorr/type2", "val-selfcorr 型2 言いかけの放棄"),
          ("val-selfcorr/type3", "val-selfcorr 型3 合図の後に続行"), ("val-selfcorr/type4", "val-selfcorr 型4 フィラーに挟まれた言い直し"),
          ("val-selfcorr/type5", "val-selfcorr 型5 並列"),
          ("val/all", "val 全体"), ("val/self_correction", "val 言い直し行"), ("val/list", "val 箇条書き行"),
          ("val-custom/all", "val-custom"), ("add-custom/all", "add-custom"),
          ("test-novel/all", "test-novel 全体（評価専用）"), ("test-novel/self_correction", "test-novel 言い直し行（評価専用）"),
          ("novel-custom/all", "novel-custom（評価専用）"))
# （比較の鍵、凡例、塗りつぶすか）。平均どうしを主に、同じseedどうしを白抜きで重ねる。
PAIRS = (("F4-sc-soup01 - F3b-sub-soup01", "2本の平均どうし", True),
         ("F4-sc-s0 - F3b-sub", "seed 0 どうし", False),
         ("F4-sc-s1 - F3b-sub-s1", "seed 1 どうし", False))


def main() -> None:
    """区分ごとに3つの差と区間を横向きの点と線で描く。"""
    ps.use("screen")
    data = json.loads(SOURCE.read_text(encoding="utf-8"))
    styles = ps.method_styles(baselines=[p[0] for p in PAIRS])
    figure, axis = plt.subplots(figsize=(11.0, 8.0), layout="constrained")
    for row, (key, _) in enumerate(GROUPS):
        for i, (pair, label, filled) in enumerate(PAIRS):
            item = data[f"{pair}/{key}"]
            low, high = item["ci95"]
            y = row + (i - 1) * 0.25
            style = styles[pair]
            axis.plot([low, high], [y, y], color=style["color"], lw=2.4 if filled else 1.2)
            axis.plot(item["diff_pt"], y, marker=style["marker"], color=style["color"], ms=8 if filled else 6,
                      mfc=style["color"] if filled else "white", mec=style["color"], mew=1.2, ls="none",
                      label=label if row == 0 else None)
    axis.axvline(0, color="black", lw=1.0)
    axis.axhline(len(GROUPS) - 3.5, color="gray", lw=0.8, ls="--")
    axis.set_yticks(range(len(GROUPS)), [label for _, label in GROUPS])
    axis.invert_yaxis()
    axis.set_xlabel("CERの差（ポイント、F4-sc − F3b-sub）。左ほど F4-sc が良い")
    figure.legend(loc="outside upper center", ncol=3, frameon=True)
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    figure.savefig(OUTPUT, dpi=150)


if __name__ == "__main__":
    main()

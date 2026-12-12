"""文脈の欄を付けて学習した整形モデル（F13）と今までの既定（F1011-w33）を、手元の3つの評価で並べる図を作る。

各条件の値は `runs/asr-kanaria-cohere/summarize_e2e.py` の集計関数で `data/asr-kanaria-cohere/e2e-<条件>.jsonl` から計算し、
図の元データとして同じディレクトリの data.json に保存する（本人の文は含めず、集計値だけ）。
「文脈あり」は同じアプリへの直前3発話を整形モデルへ渡した条件（--formatter-context 3）。

実行例（手元のMac、リポジトリの直下で）：
    uv run --with matplotlib python figures/f13-context/make_figure.py
"""

import json
import sys
from pathlib import Path

import matplotlib.pyplot as plt

REPO = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(REPO / "runs/asr-kanaria-cohere"))
from summarize_e2e import summarize  # noqa: E402

# (評価ファイルの条件名, 図の凡例)。左の2本が今までの既定、右の4本が新しい学習。
CONDITIONS = [
    ("w33-off-rerun", "F1011-w33（今までの既定）"),
    ("w33-fctx", "F1011-w33＋文脈"),
    ("f13-off", "F13 2本平均"),
    ("f13-fctx", "F13 2本平均＋文脈"),
    ("f1013-off", "F1013-w33（新しい既定）"),
    ("f1013-fctx", "F1013-w33＋文脈"),
]
COLORS = ["#7f7f7f", "#c7c7c7", "#9ecae1", "#c6dbef", "#2171b5", "#6baed6"]
# (集合, 指標, 図の題, 良い向き)
PANELS = [
    ("corrections", "exact_match", "(a) 訂正74件：本人の直した文と一致した数", "多いほど良い"),
    ("real1-4", "cer", "(b) 本人録音184発話：CER [%]", "低いほど良い"),
    ("general", "unspoken_english", "(c) 一般の会話150文：話していない英字の語が出た発話", "少ないほど良い"),
]

data = {label: summarize(label) for label, _ in CONDITIONS}
(HERE / "data.json").write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n")

plt.rcParams["font.family"] = "Hiragino Sans"
fig, axes = plt.subplots(1, len(PANELS), figsize=(13, 4.2))
for ax, (split, metric, title, direction) in zip(axes, PANELS):
    values = [data[label][split][metric] * (100 if metric == "cer" else 1) for label, _ in CONDITIONS]
    bars = ax.bar(range(len(CONDITIONS)), values, color=COLORS)
    for bar, v in zip(bars, values):
        ax.text(bar.get_x() + bar.get_width() / 2, v, f"{v:.2f}" if metric == "cer" else f"{v}",
                ha="center", va="bottom", fontsize=9)
    ax.set_title(f"{title}\n（{direction}）", fontsize=10)
    ax.set_xticks([])
    ax.spines[["top", "right"]].set_visible(False)
fig.legend(bars, [name for _, name in CONDITIONS], loc="lower center", ncol=3, frameon=False, fontsize=9)
fig.tight_layout(rect=(0, 0.12, 1, 1))
fig.savefig(HERE / "f13-context.png", dpi=160)
print(HERE / "f13-context.png")

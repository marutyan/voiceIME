"""新しいASR（Kanaria、Cohere Transcribe 2.0とNano）と今のASR（Haas、Qwen3-ASR）を、4つの見方で並べる図を作る。

(a) 本人録音184発話で、正解の用語が整形の候補に入った割合（`runs/asr-kanaria-cohere/candidate_recall.py`の出力）
(b) 公開ベンチマークADLIB devtermの用語の正答（`runs/public-bench/adlib-summary.json`）
(c) asr-ja-bench 5種の加重CER（公開値。Haasとqwen3はHaasのモデルカード、他はspeech.cpp 0.17.0の説明。どれもjacer 1.2のstrict）
(d) 本人録音での1発話の認識時間の中央値（`runs/asr-kanaria-cohere/summary.json`、M3 Pro、他の計測と並行させずに測った）

実行例（手元のMac、リポジトリの直下で）：
    uv run --no-project --with matplotlib python -I figures/asr-kanaria-cohere/make_figure.py
"""

import json
from pathlib import Path

import matplotlib.pyplot as plt

REPO = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
SYSTEMS = ["haas-q8", "kanaria-greedy", "cohere2-ja", "cohere2-nano-ja", "qwen3-asr-0.6b-8bit"]
LABELS = ["Haas\n(今の主)", "Kanaria", "Cohere 2.0", "Cohere\nNano", "Qwen3-ASR\n(今の補助)"]
# candidate_recall.pyの出力（2026-12-12、220語中）。
CANDIDATE_HITS = {"haas-q8": 130, "kanaria-greedy": 129, "cohere2-ja": 141, "cohere2-nano-ja": 131, "qwen3-asr-0.6b-8bit": 125}
# asr-ja-benchの公開値（strict CER、%）。出典は上の説明。
ASR_JA_BENCH = {"haas-q8": 6.12, "kanaria-greedy": 6.28, "cohere2-ja": 5.73, "cohere2-nano-ja": 8.02, "qwen3-asr-0.6b-8bit": 9.77}

own = json.loads((REPO / "runs/asr-kanaria-cohere/summary.json").read_text())
adlib = json.loads((REPO / "runs/public-bench/adlib-summary.json").read_text())
group = "本人録音（台本あり4組、184）"
panels = [
    ("(a) 本人録音：正解の語が候補に入った割合 [%]", [CANDIDATE_HITS[s] / 220 * 100 for s in SYSTEMS], True),
    ("(b) ADLIB：用語の正答 [%]", [adlib[f"adlib-{s}"]["term_accuracy"] * 100 for s in SYSTEMS], True),
    ("(c) asr-ja-bench：CER [%]（公開値、低いほど良い）", [ASR_JA_BENCH[s] for s in SYSTEMS], False),
    ("(d) 本人録音：認識時間の中央値 [秒]（低いほど良い）", [own[s][group]["latency_p50_s"] for s in SYSTEMS], False),
]
data = {title: dict(zip(SYSTEMS, values)) for title, values, _ in panels}
(HERE / "data.json").write_text(json.dumps(data, ensure_ascii=False, indent=1))

plt.rcParams["font.family"] = "Hiragino Sans"
fig, axes = plt.subplots(1, 4, figsize=(16, 3.8))
for ax, (title, values, higher_better) in zip(axes, panels):
    best = max(values) if higher_better else min(values)
    colors = ["#2a6fdb" if v == best else "#9aa5b1" for v in values]
    bars = ax.bar(range(len(values)), values, color=colors)
    ax.bar_label(bars, fmt="%.1f" if values[0] > 1 else "%.2f", fontsize=9)
    ax.set_xticks(range(len(values)), LABELS, fontsize=8)
    ax.set_title(title, fontsize=9.5)
    ax.spines[["top", "right"]].set_visible(False)
fig.tight_layout()
fig.savefig(HERE / "asr-comparison.png", dpi=160)
print("saved", HERE / "asr-comparison.png")

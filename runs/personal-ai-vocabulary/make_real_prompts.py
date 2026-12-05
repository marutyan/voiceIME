"""頻用36語を本人が読む録音台本（dev-user4）を、録音用のJSONLと読む人向けのMarkdownで書き出す。

台本には読み方を書かない。本人の普段の読み方を録り、合成音声との差と辞書の読みの過不足を確かめるため。
実行場所：手元のMac（リポジトリ直下）。
    PYTHONPATH=runs/personal-ai-vocabulary .venv/bin/python runs/personal-ai-vocabulary/make_real_prompts.py
録音：tools/apple-speech/.build/release/record-prompts --manifest data/user-prompts/dev-user4.jsonl --out-dir data/dev-user4
"""

from __future__ import annotations

import json
from pathlib import Path
import re

from prepare import read_jsonl

REPO = Path(__file__).resolve().parents[2]
GLOSSARY = REPO / "data/text/glossary-frequent.jsonl"
OUT = REPO / "data/user-prompts"
NAME = "dev-user4"
FILLERS = ("えっと", "えーと", "えー", "あの")

# （読む文, 期待する出力, 正解の優先語, タグ）。36語を1回以上含め、どの条件でも誤りが多かった語は2回にした。
# 対照の文は優先語を含まず、音が近い語（上流、マップ、ラマ、データ）を誤って用語へ変えないかを見る。
PROMPTS = [
    ("えっと、Claude Codeでテストを全部回しておいて。", "Claude Codeでテストを全部回しておいて。", ["Claude Code"], []),
    ("この設計はClaudeにもう一回見てもらおう。", "この設計はClaudeにもう一回見てもらおう。", ["Claude"], []),
    ("Codexが途中で止まってたから、続きをお願い。", "Codexが途中で止まってたから、続きをお願い。", ["Codex"], []),
    ("Antigravityに、あの、画像の確認だけ頼んで。", "Antigravityに画像の確認だけ頼んで。", ["Antigravity"], []),
    ("ChatGPTとGeminiで同じ質問をして、答えを比べたい。", "ChatGPTとGeminiで同じ質問をして、答えを比べたい。", ["ChatGPT", "Gemini"], []),
    ("Qwenの小さいモデルを手元で動かしてみる。", "Qwenの小さいモデルを手元で動かしてみる。", ["Qwen"], []),
    ("えっと、Qwenで書き起こした文を、あの、確認しておいて。", "Qwenで書き起こした文を確認しておいて。", ["Qwen"], []),
    ("Qwen3の0.6Bを、いや、1.7Bを試して。", "Qwen3の1.7Bを試して。", ["Qwen3"], ["self_correction"]),
    ("えーと、Gemmaの新しい版が出たらしいから見ておいて。", "Gemmaの新しい版が出たらしいから見ておいて。", ["Gemma"], []),
    ("Gemmaのほうが日本語は自然だった。", "Gemmaのほうが日本語は自然だった。", ["Gemma"], []),
    ("Geminiの返答を、えっと、メモに貼っておいて。", "Geminiの返答をメモに貼っておいて。", ["Gemini"], []),
    ("Llamaの論文で使ってた学習率を確認したい。", "Llamaの論文で使ってた学習率を確認したい。", ["Llama", "学習率"], []),
    ("DeepSeekの新しいモデルはMoEだったよね。", "DeepSeekの新しいモデルはMoEだったよね。", ["DeepSeek", "MoE"], []),
    ("OpenAIの発表、あとで、あの、まとめて読む。", "OpenAIの発表、あとでまとめて読む。", ["OpenAI"], []),
    ("Transformerの層の数を半分にして比べてみよう。", "Transformerの層の数を半分にして比べてみよう。", ["Transformer"], []),
    ("Attentionの重みを図にしておいてください。", "Attentionの重みを図にしておいてください。", ["Attention"], []),
    ("LoRAのランクを8から、いや、16に上げて。", "LoRAのランクを16に上げて。", ["LoRA"], ["self_correction"]),
    ("全部の重みじゃなくてLoRAで十分だと思う。", "全部の重みじゃなくてLoRAで十分だと思う。", ["LoRA"], []),
    ("RMSNormに変えたら学習が安定した。", "RMSNormに変えたら学習が安定した。", ["RMSNorm"], []),
    ("PyTorchのバージョンを、えー、上げたら動かなくなった。", "PyTorchのバージョンを上げたら動かなくなった。", ["PyTorch"], []),
    ("このコードはPyTorchで書き直したほうが早いかも。", "このコードはPyTorchで書き直したほうが早いかも。", ["PyTorch"], []),
    ("Fine-tuningする前に、事前学習のモデルでどこまでできるか見たい。", "Fine-tuningする前に、事前学習のモデルでどこまでできるか見たい。",
     ["Fine-tuning", "事前学習"], []),
    ("大きいモデルから小さいモデルに蒸留して速くしたい。", "大きいモデルから小さいモデルに蒸留して速くしたい。", ["蒸留"], []),
    ("えっと、蒸留の、蒸留の温度はいくつにしてた？", "蒸留の温度はいくつにしてた？", ["蒸留"], ["self_correction"]),
    ("量子化したモデルの速さを測っておいて。", "量子化したモデルの速さを測っておいて。", ["量子化"], []),
    ("勾配が、あの、途中で消えてるみたい。", "勾配が途中で消えてるみたい。", ["勾配"], []),
    ("DETRの学習は、えー、時間がかかるから先に回しておく。", "DETRの学習は時間がかかるから先に回しておく。", ["DETR"], []),
    ("DINOの特徴を使って似た画像を探して。", "DINOの特徴を使って似た画像を探して。", ["DINO"], []),
    ("DINOとViTで、あ、ViTじゃなくてResNetで比べて。", "DINOとResNetで比べて。", ["DINO", "ResNet"], ["self_correction"]),
    ("YOLOで物体検出した結果を見せて。", "YOLOで物体検出した結果を見せて。", ["YOLO", "物体検出"], []),
    ("えーと、YOLOの新しい版は、NMSなしで動くらしい。", "YOLOの新しい版はNMSなしで動くらしい。", ["YOLO", "NMS"], []),
    ("SAMでセグメンテーションのマスクを作っておいて。", "SAMでセグメンテーションのマスクを作っておいて。", ["SAM", "セグメンテーション"], []),
    ("ViTの入力サイズを、えっと、変えてもう一回。", "ViTの入力サイズを変えてもう一回。", ["ViT"], []),
    ("ViTのパッチの大きさはいくつだった？", "ViTのパッチの大きさはいくつだった？", ["ViT"], []),
    ("FPNを入れると、小さい物体が取れるようになった。", "FPNを入れると、小さい物体が取れるようになった。", ["FPN"], []),
    ("IoUのしきい値を0.5にしてmAPを計算して。", "IoUのしきい値を0.5にしてmAPを計算して。", ["IoU", "mAP"], []),
    ("川の上流のほうが水がきれいだった。", "川の上流のほうが水がきれいだった。", [], ["control"]),
    ("駅までの道はマップで確認しておくね。", "駅までの道はマップで確認しておくね。", [], ["control"]),
    ("動物園でラマを見てきた。", "動物園でラマを見てきた。", [], ["control"]),
    # DETRの読み「ディータ」が「データ」と近く、合成評価で無関係の17発話の候補にDETRが入ったため確かめる。
    ("このデータを先に整理しておいて。", "このデータを先に整理しておいて。", [], ["control"]),
]


def build_rows() -> list[dict]:
    """各台本に、採点で使う正解語と辞書の読みを付けた録音用の行を作る。"""
    glossary = {row["surface"]: row for row in read_jsonl(GLOSSARY)}
    covered = {term for _, _, terms, _ in PROMPTS for term in terms}
    if covered != glossary.keys():
        raise ValueError(f"36語の網羅が崩れています: 不足={sorted(glossary.keys() - covered)}")
    rows = []
    for index, (spoken, target, terms, tags) in enumerate(PROMPTS):
        rows.append({
            "id": f"{NAME}-p{index:03d}", "split": "test-user", "spoken_text": spoken, "target_text": target,
            "terms": terms, "glossary": [{"surface": t, "readings": glossary[t]["readings"]} for t in dict.fromkeys(terms)],
            "group": glossary[terms[0]]["group"] if terms else "control",
            "fillers": sum(len(re.findall(word, spoken)) for word in FILLERS), "tags": tags,
            "prompt_kind": "scripted",
        })
    return rows


def write_markdown(rows: list[dict]) -> str:
    """本人が録音前に読む台本を、読む文と期待する出力の組で並べる。"""
    lines = [f"# 本人の録音の台本（{NAME}）", "",
             "用語は普段どおりの読み方で読んでください。台本には読み方を書いていません。"
             "「えっと」や言い直しは書いてあるとおりに読んでください。", ""]
    for row in rows:
        lines += [f"## {row['id']}", "", f"読む文：{row['spoken_text']}", "", f"期待する出力：{row['target_text']}", ""]
    return "\n".join(lines)


def main() -> None:
    """録音用のJSONLと台本のMarkdownを新しいファイルへ書き出す。"""
    rows = build_rows()
    with (OUT / f"{NAME}.jsonl").open("x", encoding="utf-8") as output:
        for row in rows:
            output.write(json.dumps(row, ensure_ascii=False) + "\n")
    with (OUT / f"{NAME}.md").open("x", encoding="utf-8") as markdown:
        markdown.write(write_markdown(rows))
    print(f"{len(rows)}件、正解語の延べ{sum(len(r['terms']) for r in rows)}回")


if __name__ == "__main__":
    main()

# Fun-ASR-Nano-2512 を補助ASR の候補として測る（2026-11-30）

## 目的

本人の録音に残る誤り（SPA、P2P、hashlib.sha512）を、別のASR なら聞き取れるかを確かめる。
Artificial Analysis の英語の順位表で先頭の Fun-Realtime-ASR-preview と同じ系統の公開版が Fun-ASR-Nano-2512 である。

## 条件

- 重み：`mlx-community/Fun-ASR-Nano-2512-8bit`（1.5GB、`models/asr/fun-asr-nano-2512-8bit`）。言語の指定は `ja`。
- 入力：本人の録音の台本つき50文（dev-user）と32文（dev-user2）。用語のヒントは渡さない。
- 比べる相手：主ASR の Haas（speech.cpp、Q8_0）と、補助ASR の Qwen3-ASR 0.6B（8bit）。どちらもヒントなし。
- 数え方：正解の文にある用語が、聞き取り結果にその表記のまま出た数（大文字小文字と空白は無視）。
- 実行：`uv run python runs/fun-asr-nano/run_fun.py --manifest <manifest> --system fun-asr-nano-2512-8bit --out <out>`。
  `src/voiceime/asr/systems.py` へ次の1行を足した状態で動かした（測定後に外した）。
  `"fun-asr-nano-2512-8bit": ModelSpec("mlx-audio", f"{LOCAL_MODEL_DIR}/fun-asr-nano-2512-8bit", option="ja")`

この重みは mlx-audio-plus で変換されたもので、入っている mlx-audio 0.6.7 ではそのまま動かない。合わせた点は4つある。

1. トークナイザを `Qwen3-0.6B/` の下に置く（元のファイルへのリンク）。
2. 補助部（audio_adaptor）も量子化された重みとして読む。
3. 出力層は埋め込みと別の重み（`llm.lm_head.weight`）で計算する。
4. LLM部を単精度にする。半精度のままでは途中で値があふれ、出力が「!」の連続になる。

## 結果

| ASR | dev-user の用語 | dev-user2 の用語 | 1文の時間（中央値） |
|---|---|---|---|
| Haas（主） | 28/67 | 10/42 | 0.11秒 |
| Qwen3-ASR 0.6B（補助） | 24/67 | 8/42 | 0.34秒 |
| Fun-ASR-Nano-2512 | 17/67 | 8/42 | 0.81秒 |

残っている誤りの聞き取りは次のとおり。

| 語 | Fun-ASR-Nano の聞き取り |
|---|---|
| SPA（2回読む） | 2回とも SPM |
| P2P | P2P（正しい） |
| hashlib.sha512 | ハッシュリブ社五一二 |

同じ日に、手元にあった Whisper large-v3 と large-v3-turbo（どちらも8bit）でも SPA の文を聞いた。
どちらも SPA を1回だけ出し、SPM とは聞かなかった。

## 分かったこと

- Fun-ASR-Nano は補助ASR として Qwen3-ASR 0.6B より良くない。用語は少なく、時間は2.4倍かかる。採用しない。
- SPA の2回目を SPM と聞くのは Haas、Qwen3-ASR、Fun-ASR-Nano に共通する。Whisper だけが SPM と聞かない。
- 単精度にした分、8bit 版の速さは正しく測れていない可能性がある。ただし用語の数で劣るので結論は変わらない。

## 追加：補助ASR を Whisper large-v3-turbo に替える

ヒントなしの単体では、Whisper large-v3-turbo（8bit）が dev-user の用語を 42/67 聞き取った（Haas 28、Qwen3-ASR 24、large-v3 は 36/67）。
そこで補助ASR だけを Whisper large-v3-turbo に替え、他は既定のまま全体の流れで測った（`--aux-asr whisper-large-v3-turbo-q8`、実行名 `auxwhisper-base`、`auxwhisper-user`）。

| 補助ASR | 録音 | 用語 | CER | つなぎ言葉の残り | 時間（中央値 / p90） |
|---|---|---|---|---|---|
| Qwen3-ASR 0.6B（既定） | dev-user | 63/67 | 1.93% | 0/98 | 0.87 / 1.23秒 |
| Whisper large-v3-turbo | dev-user | 63/67 | 2.62% | 0/98 | 1.23 / 1.57秒 |
| Qwen3-ASR 0.6B（既定） | dev-user2 | 40/42 | 4.40% | 0/89 | 0.83秒 |
| Whisper large-v3-turbo | dev-user2 | 40/42 | 5.18% | 0/89 | 1.25 / 1.40秒 |

用語の数は変わらず、CER と時間が悪くなる。時間は目標の1.0秒を超える。採用しない。
単体の聞き取りで用語が多くても、ヒントつきの2回目の聞き取りと整形を通すと差が消える。

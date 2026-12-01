# 公開の評価（asr-ja-bench）での計測

日本語の音声認識の公開の評価 [asr-ja-bench](https://huggingface.co/datasets/third-intelligence/asr-ja-bench) と同じ正解文・同じ採点（[jacer](https://github.com/third-intelligence/jacer) v1.2）で、手元の構成を測る。公開されている他モデルの値と並べるために使う。今は5種類のうち FLEURS（読み上げ650発話）だけを測っている。

## 置き場所（リポジトリには入れない）

- `data/pubbench/fleurs/`：FLEURS 日本語の評価用音声（`google/fleurs` の `data/ja_jp/audio/test.tar.gz`、CC-BY-4.0）。`wav16/` は16bitへ変換したもの、`manifest.jsonl` は asr-ja-bench の修正を当てた正解文。
- `data/pubbench/bench/`：asr-ja-bench の一覧。`data/pubbench/jacer-src/`：jacer のソース。

## 実行（手元のPC、リポジトリのルートから）

```bash
# 構成全体（最終出力は hyp、認識の段は raw_text）
HF_HUB_OFFLINE=1 uv run python runs/engine-multiasr/scripts/bench_engine.py \
  --manifest data/pubbench/fleurs/manifest.jsonl --aux-asr qwen3-asr-0.6b-8bit --formatter-input d \
  --formatter <整形モデル> --formatter-max-glossary 48 \
  --glossary data/text/glossary.jsonl data/user/glossary.jsonl data/text/glossary-cv.jsonl --label <名前>

# 採点。jacer はプロジェクトの依存に入れず、別の環境の Python で実行する。
<jacer を入れた環境>/bin/python -I runs/public-bench/score_jacer.py \
  --manifest data/pubbench/fleurs/manifest.jsonl \
  --run <名前> runs/engine-multiasr/<名前>-e2e.jsonl hyp
```

jacer の環境は、`uv venv` で作った別の場所に `uv pip install data/pubbench/jacer-src` で入れる。

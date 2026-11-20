#!/usr/bin/env bash
# 学習後のHugging Face形式の重みを、手元の推論用にMLXの4bit（group size 64）へ変換する。
# 手元のMacで、作業ツリーの直下から実行する。
#   train/formatter/convert_to_mlx.sh <HF形式の重みのdirかrepo> <出力dir>
# 例:
#   train/formatter/convert_to_mlx.sh /Users/marutyan/PrivateDev/voiceIME/models/formatter/<実験名>/hf \
#       /Users/marutyan/PrivateDev/voiceIME/models/formatter/<実験名>/mlx-4bit
set -euo pipefail

if [[ $# -ne 2 ]]; then
  echo "使い方: $0 <HF形式の重みのdirかrepo> <出力dir>" >&2
  exit 2
fi
hf_path=$1
mlx_path=$2

if [[ -e "$mlx_path" ]]; then
  echo "出力先が既にあります（上書きしません）: $mlx_path" >&2
  exit 1
fi

uv run python -m mlx_lm convert --hf-path "$hf_path" --mlx-path "$mlx_path" -q --q-bits 4 --q-group-size 64
echo "変換しました: $mlx_path"

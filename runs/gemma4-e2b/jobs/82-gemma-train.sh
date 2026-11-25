#!/usr/bin/env bash
# 本走：F3b-sub の音声つき 82,086行を1エポック（実効バッチ16、5,131ステップ）学習し、内部val（970行）の損失で best を選び、
# 評価5集合（val、test-novel、val-custom、novel-custom、add-custom）を推論する。行数とエポック数の決め方は docs の「本走の長さ」。
set -euo pipefail
G="$HOME/voiceime-work-gemma"
source "$HOME/voiceime-work-f3custom/gpu-check.sh"
source "$G/source/env.sh"
check_gpu
cd "$G"
run() { exec -a "$1" "${@:2}"; }
if [[ ! -s runs/main/train_summary.json ]]; then
  ( run voiceime-gemma-train "$PY" source/train_gemma.py --train data/train.jsonl --val data/internal-val.jsonl \
      --pool "$HOME/voiceime-work-f3custom/data/training-glossary-f3.jsonl" --output-dir runs/main \
      --epochs 1 --batch-size 8 --grad-accum 2 --eval-steps 250 --logging-steps 25 --seed 0 )
  echo "- $(date +%m-%d\ %H:%M) 本走の学習完了（runs/main/train_summary.json、LoRA の重み runs/main/best）" >> "$G/PROGRESS.md"
fi
( run voiceime-gemma-infer "$PY" source/infer_gemma.py --adapter runs/main/best --eval-dir data/eval \
    --splits val test-novel val-custom novel-custom add-custom --out-dir evaluation/main/inference --batch-size 16 )
echo "- $(date +%m-%d\ %H:%M) 本走の評価5集合の推論完了（evaluation/main/inference）" >> "$G/PROGRESS.md"

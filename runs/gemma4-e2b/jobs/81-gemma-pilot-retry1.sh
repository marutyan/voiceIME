#!/usr/bin/env bash
# 試走：2,000行・250ステップで損失が下がるか、1ステップの時間を測り、学習前（素の E2B）の val 先頭200行と試走後の推論が動くかを確かめる。
set -euo pipefail
G="$HOME/voiceime-work-gemma"
source "$HOME/voiceime-work-f3custom/gpu-check.sh"
source "$G/source/env.sh"
check_gpu
cd "$G"
run() { exec -a "$1" "${@:2}"; }
( run voiceime-gemma-train "$PY" source/train_gemma.py --train data/train.jsonl --val data/internal-val.jsonl \
    --pool "$HOME/voiceime-work-f3custom/data/training-glossary-f3.jsonl" --output-dir runs/pilot \
    --max-train-rows 2000 --max-val-rows 200 --epochs 2 --batch-size 8 --grad-accum 2 --eval-steps 50 --logging-steps 10 )
echo "- $(date +%m-%d\ %H:%M) 試走の学習完了（runs/pilot/train_summary.json）" >> "$G/PROGRESS.md"
( run voiceime-gemma-infer "$PY" source/infer_gemma.py --eval-dir data/eval --splits val --max-rows 200 \
    --out-dir evaluation/base/inference --batch-size 16 )
echo "- $(date +%m-%d\ %H:%M) 学習前（素の E2B）の val 先頭200行の推論完了（evaluation/base/inference）" >> "$G/PROGRESS.md"
( run voiceime-gemma-infer "$PY" source/infer_gemma.py --adapter runs/pilot/best --eval-dir data/eval --splits val \
    --max-rows 200 --out-dir evaluation/pilot/inference --batch-size 16 )
echo "- $(date +%m-%d\ %H:%M) 試走後の val 先頭200行の推論完了（evaluation/pilot/inference）" >> "$G/PROGRESS.md"

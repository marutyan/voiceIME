#!/usr/bin/env bash
# FULL-scratch（F2の formatter-job.sh と同じ）の学習環境と引数。データと用語集だけをF3-customのものにする。
source "$HOME/voiceime-work-asrft/f2/source/faculty-original.sh"
F2="$HOME/voiceime-work-asrft/f2"
F3="$HOME/voiceime-work-f3custom"
export PYTHONPATH="$F2/source:$PYTHONPATH:$WORK/fix2"
export HF_HOME="$F3/cache/hf" XDG_CACHE_HOME="$F3/cache"
export TORCH_HOME="$F3/cache/torch" TRITON_CACHE_DIR="$F3/cache/triton"
export OMP_NUM_THREADS=1 MKL_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1
data="$F3/data/train"
ARGS=(
  --model "$FR3/hf-cache/hub/models--Qwen--Qwen3.5-0.8B/snapshots/2fc06364715b967f1860aea9cf38778875588b17"
  --disable-cudnn-sdp
  --train "$data/train.jsonl" --augmentation "$data/augmentation.jsonl"
  --train-asr-run-nohint "$data/first-pass.jsonl"
  --train-asr-run-combined "$data/segment-merge.jsonl"
  --train-asr-run-qwen "$data/qwen06-hypothesis.jsonl"
  --train-glossary-run "$data/formatter-glossary.jsonl"
  --input-passes multiasr --allow-partial-asr --asr-noise-prob 1.0 --user-punct-prob 0.5
  --val "$FR3/inputs/val-select.jsonl"
  --val-asr-run-nohint "$D_INPUT/val-runs/first-pass.jsonl"
  --val-asr-run-combined "$D_INPUT/val-runs/segment-merge.jsonl"
  --val-asr-run-qwen "$D_INPUT/val-runs/qwen06-hypothesis.jsonl"
  --val-glossary-run "$D_INPUT/val-runs/formatter-glossary.jsonl"
  --glossary "$F3/data/training-glossary-f3.jsonl"
  --method full --epochs 2 --learning-rate 2e-5
  --batch-size 16 --grad-accum 2 --max-length 1024 --eval-steps 250
  --dataloader-workers 16 --gradient-checkpointing
  --glossary-drop-prob 0 --max-distractors 8 --seed 0 --max-glossary 20
)

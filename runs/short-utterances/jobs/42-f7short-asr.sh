#!/usr/bin/env bash
# 合成音声を Haas（1回目・ヒント付きの2回目・segment-merge）と Qwen3-ASR 0.6B で認識する（source/asr_short.py）。
# Python とモデルは第3弾の音声の追加認識と同じもの（~/voiceime-work-qwenasr の環境、~/voiceime-work-asr の Haas と main のコード）を読むだけで使う。
set -euo pipefail
F7="$HOME/voiceime-work-f7short"
source "$F7/gpu-guard.sh"
source "$HOME/voiceime-work-f3custom/gpu-check.sh"
check_gpu
echo "- $(date +%m-%d\ %H:%M) 合成音声の認識を開始（GPU $CUDA_VISIBLE_DEVICES）" >> "$F7/PROGRESS.md"
export PYTHONPATH="$HOME/voiceime-work-asr/r3-multiasr-train-20261123/main-code/src:$F7/source"
export HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 TOKENIZERS_PARALLELISM=false
export XDG_CACHE_HOME="$F7/cache" TORCH_HOME="$F7/cache/torch" TRITON_CACHE_DIR="$F7/cache/triton"
cd "$F7"
"$HOME/voiceime-work-qwenasr/exp-2026-11-21-qwen3asr-e2e/.venv/bin/python" "$F7/source/asr_short.py"
echo "- $(date +%m-%d\ %H:%M) 合成音声の認識を完了（$(wc -l < "$F7/asr/asr.jsonl") 行）" >> "$F7/PROGRESS.md"

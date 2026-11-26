#!/usr/bin/env bash
# val-short の候補と学習用の (a)(b) の語句（data/tts-input.jsonl）を合成音声にする。TTS は ~/voiceime-work-tts の環境・声・
# 重みを読むだけで使い、生成のコードは source/tts/synthesize.py（短い発話の長さの判定だけを変えた写し）。出力は tts/。
set -euo pipefail
F7="$HOME/voiceime-work-f7short"
T="$HOME/voiceime-work-tts"
source "$F7/gpu-guard.sh"
source "$HOME/voiceime-work-f3custom/gpu-check.sh"
check_gpu
echo "- $(date +%m-%d\ %H:%M) 合成音声の生成を開始（GPU $CUDA_VISIBLE_DEVICES）" >> "$F7/PROGRESS.md"
export HF_HOME="$T/cache/huggingface" HF_HUB_CACHE="$T/cache/huggingface/hub" HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1
export TMPDIR="$F7/tmp" XDG_CACHE_HOME="$F7/cache" TORCH_HOME="$F7/cache/torch" TRITON_CACHE_DIR="$F7/cache/triton"
export PATH="$T/tools/sox/bin:$PATH" PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
mkdir -p "$F7/tmp" "$F7/tts" "$F7/logs"
S="$F7/source/tts"
COMMON=(--input "$F7/data/tts-input.jsonl" --out "$F7/tts" --voices "$T/datagen/tts/voices.json" --voice-dir "$T/voices"
        --seed 0 --batch-size 32)
PYTHONPATH="$T/Irodori-TTS:$S" "$T/Irodori-TTS/.venv/bin/python" "$S/synthesize.py" run --engine ja "${COMMON[@]}" \
  > "$F7/logs/tts-ja.log" 2>&1
PYTHONPATH="$S" "$T/venv-qwen/bin/python" "$S/synthesize.py" run --engine multi "${COMMON[@]}" > "$F7/logs/tts-multi.log" 2>&1
PYTHONPATH="$T/Irodori-TTS:$S" "$T/Irodori-TTS/.venv/bin/python" "$S/synthesize.py" merge --input "$F7/data/tts-input.jsonl" \
  --out "$F7/tts" > "$F7/logs/tts-merge.log" 2>&1
n=$(wc -l < "$F7/tts/manifest.jsonl"); m=$(wc -l < "$F7/data/tts-input.jsonl")
echo "- $(date +%m-%d\ %H:%M) 合成音声の生成を完了（$n/$m 行、捨てた行 $(wc -l < "$F7/tts/discarded.jsonl")）" >> "$F7/PROGRESS.md"

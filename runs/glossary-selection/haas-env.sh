#!/usr/bin/env bash
# F3-customの 50-f3custom-haas.sh と同じHaasの実行環境。voiceimeのコードだけをこの作業のものに替える。
F3="$HOME/voiceime-work-f3custom"
SEL="$HOME/voiceime-work-select"
base="$HOME/voiceime-work-custom"
qwen="$HOME/voiceime-work-qwenasr/exp-2026-11-21-qwen3asr-e2e/.venv/bin/python"
title_site="$HOME/voiceime-work/.venv/lib/python3.12/site-packages"
export PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 TOKENIZERS_PARALLELISM=false
export HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 HF_HUB_DISABLE_TELEMETRY=1
export PYTHONPATH="$SEL/source:$F3/source:$base/round2:$base:$SEL/code/src:$base/code/datagen/text"

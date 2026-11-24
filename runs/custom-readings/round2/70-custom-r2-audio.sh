#!/usr/bin/env bash
# facultyのキューが割り当てたGPU 1枚で評価と学習材料の準備を順番に行う。
set -euo pipefail
stage="${1:?evalまたはtrainを指定してください}"
[[ "$stage" = eval || "$stage" = train ]] || exit 2
gpu="${CUDA_VISIBLE_DEVICES:?キューからGPUを割り当ててください}"
[[ "$gpu" =~ ^[1-3]$ ]] || exit 2
uuid=$(nvidia-smi -i "$gpu" --query-gpu=uuid --format=csv,noheader)
nvidia-smi -i "$gpu" --query-gpu=index,memory.used,utilization.gpu --format=csv,noheader
occupied=$(nvidia-smi -i "$gpu" --query-compute-apps=gpu_uuid --format=csv,noheader)
if grep -Fxq "$uuid" <<< "$occupied"; then
    echo "割り当てられたGPUに別の計算プロセスがあります" >&2
    exit 2
fi

base="$HOME/voiceime-work-custom"
work="$base/round2"
tts="$HOME/voiceime-work-tts"
fr3="$HOME/voiceime-work-fr3"
qwen="$HOME/voiceime-work-qwenasr/exp-2026-11-21-qwen3asr-e2e/.venv/bin/python"
formatter="$fr3/kernels-venv/bin/python"
title_site="$HOME/voiceime-work/.venv/lib/python3.12/site-packages"
export PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 TOKENIZERS_PARALLELISM=false
export HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 HF_HUB_DISABLE_TELEMETRY=1
export PYTHONPATH="$work:$base:$base/code/src:$base/code/datagen/text"
if [[ "$stage" = train && "${VOICEIME_CUSTOM_GUARDED:-}" != 1 ]]; then
    exec python3 "$work/gpu_guard.py" "$gpu" "$uuid" "$0" "$stage"
fi
cd "$work"

# 元のIrodori・Qwen TTSを順に読み込み、同じGPUを交互に使う。
run_tts() {
    local name="$1" out="$work/tts/$1" tts_batch=16
    if [[ "$name" = add-* ]]; then tts_batch=32; fi
    local tts_args=(--input "$work/$name-input.jsonl" --out "$out")
    if [[ ! -s "$out/manifest.jsonl" ]]; then
        mkdir -p "$out"
        export HF_HOME="$tts/cache/huggingface" HF_HUB_CACHE="$tts/cache/huggingface/hub"
        export PATH="$tts/tools/sox/bin:$PATH" TMPDIR="$tts/tmp"
        for engine in ja multi; do
            if [[ "$engine" = ja ]]; then
                tts_python="$tts/Irodori-TTS/.venv/bin/python"
                tts_path="$tts/datagen/tts:$tts/Irodori-TTS"
            else
                tts_python="$tts/venv-qwen/bin/python"
                tts_path="$tts/datagen/tts"
            fi
            PYTHONPATH="$tts_path" "$tts_python" "$base/voiceime-custom-tts.py" run \
                --engine "$engine" "${tts_args[@]}" --voices "$tts/datagen/tts/voices.json" \
                --voice-dir "$tts/voices" --batch-size "$tts_batch" --seed 0 --retries 4
        done
        PYTHONPATH="$tts/datagen/tts:$tts/Irodori-TTS" "$tts/Irodori-TTS/.venv/bin/python" \
            "$base/voiceime-custom-tts.py" merge "${tts_args[@]}"
    fi
}

# 利用するPython環境の本体を保って、起動後にASRのプロセス名を設定する。
run_asr() {
    "$qwen" -c '
import runpy, sys
site, script, mode = sys.argv[1:]
sys.path.append(site)
from setproctitle import setproctitle
sys.path.pop()
setproctitle("voiceime-custom-asr")
sys.argv = [script, mode]
runpy.run_path(script, run_name="__main__")
' "$title_site" "$work/audio_round2.py" "$1"
}

if [[ ! -s existing-plan.json ]]; then
    "$qwen" audio_round2.py plan
fi
if [[ "$stage" = eval && ! -f evaluation.complete ]]; then
    for name in val-custom novel-custom add-custom; do
        if [[ -s "$name-input.jsonl" ]]; then
            run_tts "$name"
            run_asr "$name"
        fi
    done
    PYTHONHOME="$HOME/.local/share/uv/python/cpython-3.12.0-linux-x86_64-gnu" \
    PYTHONPATH="$PYTHONPATH:$fr3/python-deps:$fr3/kernels-venv/lib/python3.12/site-packages:$HOME/voiceime-work-f2b/.venv/lib/python3.12/site-packages:$title_site" \
        "$formatter" audio_round2.py eval
    touch evaluation.complete
fi
if [[ "$stage" = train && ! -f train.complete ]]; then
    test -f evaluation.complete
    if [[ ! -f train-recovery.complete ]]; then
        bash "$work/70-custom-r2-fill.sh"
        touch train-recovery.complete
    fi
    for name in train-custom add-train; do
        run_tts "$name"
        run_asr "$name"
    done
    run_asr asrft
    run_asr material
    python3 audit_training.py
    touch train.complete
fi
nvidia-smi -i "$gpu" --query-gpu=index,memory.used,utilization.gpu --format=csv,noheader

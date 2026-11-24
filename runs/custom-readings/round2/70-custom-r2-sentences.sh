#!/usr/bin/env bash
# facultyのジョブキューで既存の教師モデルを起動し、用語集から別の読みを提案する。
set -euo pipefail
case "${CUDA_VISIBLE_DEVICES:-}" in
    1|2|3) ;;
    *) echo "キューからGPU1〜3のうち1枚を割り当ててください" >&2; exit 2 ;;
esac
gpu_uuid=$(nvidia-smi -i "$CUDA_VISIBLE_DEVICES" --query-gpu=uuid --format=csv,noheader)
occupied=$(nvidia-smi --query-compute-apps=gpu_uuid --format=csv,noheader)
if grep -Fxq "$gpu_uuid" <<< "$occupied"; then
    echo "割り当てられたGPUに別の計算プロセスがあります" >&2
    exit 2
fi

work="$HOME/voiceime-work-custom/round2"
teacher="$HOME/voiceime-work"
model="$teacher/hf/hub/models--google--gemma-4-31B-it/snapshots/842da3794eaa0b77d5f08bae87a17459d91ff475"
port=18771
cd "$work"
export PYTHONPATH="$work:$HOME/voiceime-work-custom:$HOME/voiceime-work-custom/code/datagen/text:$HOME/voiceime-work-custom/code/src"
export HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 VLLM_USE_FLASHINFER_SAMPLER=0
export VLLM_PROCESS_NAME_PREFIX=voiceime-custom-teacher VLLM_NO_USAGE_STATS=1
export HF_HOME="$teacher/hf"
export VLLM_CACHE_ROOT="$work/vllm-cache"
export PYTHONDONTWRITEBYTECODE=1
export NO_PROXY=127.0.0.1,localhost no_proxy=127.0.0.1,localhost

"$HOME/voiceime-work-asr/.venv/bin/python" assemble.py classify
if curl -fsS "http://127.0.0.1:$port/health" >/dev/null 2>&1; then
    echo "教師モデル用のポートが使用中です" >&2
    exit 2
fi
setsid "$teacher/.venv/bin/python" -c '
import sys
from setproctitle import setproctitle
from vllm.entrypoints.cli.main import main
setproctitle("voiceime-custom-teacher")
sys.argv[0] = "vllm"
main()
' serve "$model" \
    --served-model-name custom-teacher --host 127.0.0.1 --port "$port" \
    --dtype bfloat16 --quantization fp8 --kv-cache-dtype fp8 \
    --max-model-len 4096 --max-num-seqs 96 --gpu-memory-utilization 0.9 \
    --limit-mm-per-prompt '{"image":0,"audio":0}' --enable-prefix-caching \
    > sentence-server.log 2>&1 &
server=$!
trap 'kill -TERM -- "-$server" 2>/dev/null || true; wait "$server" || true' EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

for ((attempt=0; attempt<180; attempt++)); do
    if curl -fsS "http://127.0.0.1:$port/health" >/dev/null 2>&1; then
        break
    fi
    kill -0 "$server"
    sleep 2
done
curl -fsS "http://127.0.0.1:$port/health" >/dev/null
for step in domain sentences repair; do
    if [[ "$step" = sentences ]]; then
        "$HOME/voiceime-work-asr/.venv/bin/python" assemble.py assemble
        python3 sentences.py prepare
    elif [[ "$step" = repair ]]; then
        python3 sentences.py repair
        if [[ ! -s repair-requests.jsonl ]]; then
            continue
        fi
    fi
    "$teacher/.venv/bin/python" -c '
import asyncio
from pathlib import Path
import sys
from client import run
from setproctitle import setproctitle
setproctitle("voiceime-custom-client")
step, endpoint = sys.argv[1:]
asyncio.run(run(Path(step+"-requests.jsonl"), Path(step+"-responses.jsonl"), endpoint,
                "custom-teacher", concurrency=96, retries=2, timeout=240))
' "$step" "http://127.0.0.1:$port/v1"
done
python3 sentences.py finish
python3 -c 'import json; a=json.load(open("assembly-summary.json")); s=json.load(open("sentence-summary.json")); print(f"- 第2回 読み統合 {a["existing_surfaces"]}語・{a["existing_readings"]}読み、新規 {a["new_added"]}語。教師文 {s["valid_sentences"]}件。")' >> "$HOME/voiceime-work-custom/PROGRESS.md"

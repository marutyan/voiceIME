#!/usr/bin/env bash
# 学習材料の正解文を方針に合わせて直す行を、教師LLM（Gemma 4 31B-it、FP8、vLLM）で点検・修正する。キューが割り当てたGPU1枚で
# vLLMを起動し、依頼（source/llm_fix.py requests で作成済み）を送り終えたら停止する。
set -euo pipefail
F6="$HOME/voiceime-work-f6ref"
source "$F6/gpu-guard.sh"
source "$HOME/voiceime-work-f3custom/gpu-check.sh"
check_gpu
echo "- $(date +%m-%d\ %H:%M) 教師LLMで正解文の点検・修正を開始（GPU $CUDA_VISIBLE_DEVICES）" >> "$F6/PROGRESS.md"
cd "$HOME/voiceime-work"
export HF_HOME="$HOME/voiceime-work/hf" HF_HUB_OFFLINE=1 VLLM_USE_FLASHINFER_SAMPLER=0
PORT=8616
# 他の利用者の口と重ならない番号を使う。使用中なら止める。
! (exec 3<>"/dev/tcp/127.0.0.1/$PORT") 2>/dev/null || { echo "port $PORT は使用中" >&2; exit 1; }
setsid bash -c "exec -a voiceime-f6ref-vllm .venv/bin/vllm serve google/gemma-4-31B-it --served-model-name teacher \
  --dtype bfloat16 --quantization fp8 --kv-cache-dtype fp8 --max-model-len 12288 --max-num-seqs 256 \
  --gpu-memory-utilization 0.92 --limit-mm-per-prompt '{\"image\": 0, \"audio\": 0}' --enable-prefix-caching \
  --port $PORT" > "$F6/logs/vllm.log" 2>&1 < /dev/null &
pid=$!
stop_server() { kill -TERM -- "-$pid" 2>/dev/null || true; for _ in $(seq 1 60); do kill -0 "$pid" 2>/dev/null || break; sleep 2; done; kill -KILL -- "-$pid" 2>/dev/null || true; }
trap stop_server EXIT
for _ in $(seq 1 180); do
  curl -sf "http://127.0.0.1:$PORT/health" > /dev/null && break
  kill -0 "$pid" 2>/dev/null || { echo "vLLMが起動前に終了した" >&2; exit 1; }
  sleep 10
done
curl -sf "http://127.0.0.1:$PORT/health" > /dev/null
for attempt in 1 2 3; do
  .venv/bin/python "$F6/source/client.py" "$F6/data/llm/requests.jsonl" "$F6/data/llm/outputs.jsonl" --port "$PORT" --concurrency 128
done
n=$(wc -l < "$F6/data/llm/outputs.jsonl"); m=$(wc -l < "$F6/data/llm/requests.jsonl")
echo "- $(date +%m-%d\ %H:%M) 教師LLMの点検・修正を完了（出力 $n/$m 依頼）" >> "$F6/PROGRESS.md"
[[ "$n" -eq "$m" ]]

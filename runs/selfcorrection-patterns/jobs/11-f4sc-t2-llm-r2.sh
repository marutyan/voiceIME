#!/usr/bin/env bash
# 型2（長い言いかけの放棄）の行を、教師LLM（Gemma 4 31B-it、FP8、vLLM）で生成する。キューが割り当てたGPU1枚で、
# vLLMを起動し、依頼を送り終えたら停止する。依頼は source/llm_t2.py requests 2 で作成済み。
set -euo pipefail
F4="$HOME/voiceime-work-f4sc"
source "$HOME/voiceime-work-f3custom/gpu-check.sh"
check_gpu
echo "- $(date +%m-%d\ %H:%M) 型2の教師LLM生成（2回目、注意を足したプロンプト）を開始（GPU $CUDA_VISIBLE_DEVICES）" >> "$F4/PROGRESS.md"
cd "$HOME/voiceime-work"
export HF_HOME="$HOME/voiceime-work/hf" HF_HUB_OFFLINE=1 VLLM_USE_FLASHINFER_SAMPLER=0
PORT=8613
# 他の利用者の口と重ならない番号を使う。使用中なら止める。
! (exec 3<>"/dev/tcp/127.0.0.1/$PORT") 2>/dev/null || { echo "port $PORT は使用中" >&2; exit 1; }
setsid bash -c "exec -a voiceime-f4sc-vllm .venv/bin/vllm serve google/gemma-4-31B-it --served-model-name teacher \
  --dtype bfloat16 --quantization fp8 --kv-cache-dtype fp8 --max-model-len 12288 --max-num-seqs 256 \
  --gpu-memory-utilization 0.92 --limit-mm-per-prompt '{\"image\": 0, \"audio\": 0}' --enable-prefix-caching \
  --port $PORT" > "$F4/logs/vllm.log" 2>&1 < /dev/null &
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
  .venv/bin/python "$F4/source/client.py" "$F4/data/llm/requests-r2.jsonl" "$F4/data/llm/outputs-r2.jsonl" --port "$PORT" --concurrency 128
done
n=$(wc -l < "$F4/data/llm/outputs-r2.jsonl"); m=$(wc -l < "$F4/data/llm/requests-r2.jsonl")
echo "- $(date +%m-%d\ %H:%M) 型2の教師LLM生成（2回目、注意を足したプロンプト）を完了（出力 $n/$m 依頼）" >> "$F4/PROGRESS.md"
[[ "$n" -eq "$m" ]]

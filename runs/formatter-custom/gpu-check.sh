#!/usr/bin/env bash
# キューが割り当てた物理GPUに他の計算プロセスがないことを、GPUを使う処理の直前に確かめる。
check_gpu() {
  local gpu="${CUDA_VISIBLE_DEVICES:?キューからのGPU割り当てが必要}" busy
  [[ "$gpu" =~ ^[0-3]$ ]] || return 2
  nvidia-smi -i "$gpu" --query-gpu=index,memory.used,utilization.gpu --format=csv,noheader
  busy=$(nvidia-smi -i "$gpu" --query-compute-apps=pid --format=csv,noheader)
  [[ -z "$busy" ]] || { echo "GPU $gpu は使用中: $busy" >&2; return 2; }
}

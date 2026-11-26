#!/usr/bin/env bash
# F7-short の学習材料を、学習時の取り出しと同じ処理で全行1回ずつ取り出し、fix1の規則の不整合と一覧の上限違反を数える（CPU）。
# F4-sc と同じ監査（audit_f2.py）で、引数は train-f7short.sh と同じく F3b-sub の引数の --train だけを F7-short の材料に替える。
set -euo pipefail
F3B="$HOME/voiceime-work-f3b"
F7="$HOME/voiceime-work-f7short"
COND=F3b-sub
source "$F3B/train-env.sh"
export HF_HOME="$F7/cache/hf" XDG_CACHE_HOME="$F7/cache" TORCH_HOME="$F7/cache/torch" TRITON_CACHE_DIR="$F7/cache/triton"
n=0
for i in "${!ARGS[@]}"; do
  if [[ "${ARGS[$i]}" == --train ]]; then
    [[ "${ARGS[$((i + 1))]}" == "$data/train.jsonl" ]] || exit 1
    ARGS[$((i + 1))]="$F7/data/F7-short/train.jsonl"; n=$((n + 1))
  fi
done
[[ $n -eq 1 ]]
cd "$F7"
CUDA_VISIBLE_DEVICES="" PYTHONDONTWRITEBYTECODE=1 exec "$PY" "$F2/source/audit_f2.py" "$F7/data/F7-short/loader-audit.json" \
  --output-dir "$F7/logs/audit-model-unused" "${ARGS[@]}"

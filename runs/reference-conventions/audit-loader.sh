#!/usr/bin/env bash
# F6-ref の学習材料を、学習時の取り出しと同じ処理で全行1回ずつ取り出し、fix1の規則の不整合と一覧の上限違反を数える（CPU）。
# F4-sc と同じ監査（audit_f2.py）で、引数は train-f6ref.sh と同じく F3b-sub の引数の --train だけを F6-ref の材料に替える。
set -euo pipefail
F3B="$HOME/voiceime-work-f3b"
F6="$HOME/voiceime-work-f6ref"
COND=F3b-sub
source "$F3B/train-env.sh"
export HF_HOME="$F6/cache/hf" XDG_CACHE_HOME="$F6/cache" TORCH_HOME="$F6/cache/torch" TRITON_CACHE_DIR="$F6/cache/triton"
n=0
for i in "${!ARGS[@]}"; do
  if [[ "${ARGS[$i]}" == --train ]]; then
    [[ "${ARGS[$((i + 1))]}" == "$data/train.jsonl" ]] || exit 1
    ARGS[$((i + 1))]="$F6/data/F6-ref/train.jsonl"; n=$((n + 1))
  fi
done
[[ $n -eq 1 ]]
cd "$F6"
CUDA_VISIBLE_DEVICES="" exec -a voiceime-f6ref-audit "$PY" "$F2/source/audit_f2.py" "$F6/data/F6-ref/loader-audit.json" \
  --output-dir "$F6/logs/audit-model-unused" "${ARGS[@]}"

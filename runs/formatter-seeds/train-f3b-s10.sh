#!/usr/bin/env bash
# F3b-sub と同じ材料（data/F3b-sub）・同じ設定で、学習の seed だけを 0 から 10 に替えた F3b-sub-s10 を学習し、
# 続けて同じGPUで評価5集合を推論する。s1/train-f3b-s1.sh と同じやり方で、変えるのは seed と出力先だけ。キューのジョブから呼ぶ。
set -euo pipefail
F3B="$HOME/voiceime-work-f3b"
SEEDS="$F3B/seeds"
TAG=F3b-sub-s10
SEED=10
source "$HOME/voiceime-work-f3custom/gpu-check.sh"
COND=F3b-sub
source "$F3B/train-env.sh"
# train-env.sh の引数のうち、--seed の値だけを替える。--seed がちょうど1回で値が0であることを確かめる。
n=0
for i in "${!ARGS[@]}"; do
  if [[ "${ARGS[$i]}" == --seed ]]; then
    [[ "${ARGS[$((i + 1))]}" == 0 ]] || { echo "--seed の値が0ではない: ${ARGS[$((i + 1))]}" >&2; exit 1; }
    ARGS[$((i + 1))]=$SEED
    n=$((n + 1))
  fi
done
[[ $n -eq 1 ]] || { echo "--seed が $n 回ある" >&2; exit 1; }
output="$SEEDS/formatter-models/$TAG"
python3 - "$data/loader-audit.json" <<'PY'
import json, sys
d = json.load(open(sys.argv[1]))["total"]
assert all(d[k] == 0 for k in ("listed_but_target_reading", "merged_but_target_reading",
                               "target_surface_without_list_or_merge", "cap_violations"))
PY
if [[ ! -s "$output/train_summary.json" ]]; then
  test ! -e "$output"
  check_gpu
  echo "- $(date +%m-%d\ %H:%M) 学習開始 $TAG（材料 $COND、seed $SEED、GPU $CUDA_VISIBLE_DEVICES）" >> "$F3B/PROGRESS.md"
  (exec -a "voiceime-seeds-f3b-s10-train" "$PY" "$F2/source/train_fix.py" --output-dir "$output" "${ARGS[@]}")
  python3 -c 'import json,sys; d=json.load(open(sys.argv[1])); assert d["args"]["seed"] == int(sys.argv[4]); print("- %s 学習完了 %s best step %d・内部val loss %.4f、最終step %d" % (sys.argv[2], sys.argv[3], d["best_step"], d["best_eval_loss"], d["last_step"]))' "$output/train_summary.json" "$(date +%m-%d\ %H:%M)" "$TAG" "$SEED" >> "$F3B/PROGRESS.md"
fi
exec bash "$SEEDS/eval-seeds.sh" "$TAG" "$output/best"

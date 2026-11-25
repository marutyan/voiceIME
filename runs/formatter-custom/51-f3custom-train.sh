#!/usr/bin/env bash
# F3-customの整形モデルを学習し、続けて同じGPUで評価5集合を推論する。
set -euo pipefail
F3="$HOME/voiceime-work-f3custom"
source "$F3/gpu-check.sh"
source "$F3/train-env.sh"
output="$F3/formatter-models/F3-custom"
python3 - "$data/loader-audit.json" <<'PY'
import json, sys
d = json.load(open(sys.argv[1]))["total"]
assert all(d[k] == 0 for k in ("listed_but_target_reading", "merged_but_target_reading",
                               "target_surface_without_list_or_merge", "cap_violations"))
PY
if [[ ! -s "$output/train_summary.json" ]]; then
  test ! -e "$output"
  check_gpu
  echo "- $(date +%m-%d\ %H:%M) 学習開始（GPU $CUDA_VISIBLE_DEVICES）" >> "$F3/PROGRESS.md"
  (exec -a "voiceime-f3custom-train" "$PY" "$F2/source/train_fix.py" --output-dir "$output" "${ARGS[@]}")
  python3 -c 'import json,sys; d=json.load(open(sys.argv[1])); print("- %s 学習完了 best step %d・内部val loss %.4f、最終step %d" % (sys.argv[2], d["best_step"], d["best_eval_loss"], d["last_step"]))' "$output/train_summary.json" "$(date +%m-%d\ %H:%M)" >> "$F3/PROGRESS.md"
fi
exec bash "$F3/eval-f3.sh" F3-custom "$output/best"

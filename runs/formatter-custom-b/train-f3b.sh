#!/usr/bin/env bash
# 条件 $1（F3b-sub か F3b-bal）の整形モデルを学習し、続けて同じGPUで評価5集合を推論する。キューのジョブから呼ぶ。
set -euo pipefail
COND="${1:?条件名}"
F3B="$HOME/voiceime-work-f3b"
source "$HOME/voiceime-work-f3custom/gpu-check.sh"
source "$F3B/train-env.sh"
output="$F3B/formatter-models/$COND"
python3 - "$data/loader-audit.json" <<'PY'
import json, sys
d = json.load(open(sys.argv[1]))["total"]
assert all(d[k] == 0 for k in ("listed_but_target_reading", "merged_but_target_reading",
                               "target_surface_without_list_or_merge", "cap_violations"))
PY
if [[ ! -s "$output/train_summary.json" ]]; then
  test ! -e "$output"
  check_gpu
  echo "- $(date +%m-%d\ %H:%M) 学習開始 $COND（GPU $CUDA_VISIBLE_DEVICES）" >> "$F3B/PROGRESS.md"
  (exec -a "voiceime-f3b-train" "$PY" "$F2/source/train_fix.py" --output-dir "$output" "${ARGS[@]}")
  python3 -c 'import json,sys; d=json.load(open(sys.argv[1])); print("- %s 学習完了 %s best step %d・内部val loss %.4f、最終step %d" % (sys.argv[2], sys.argv[3], d["best_step"], d["best_eval_loss"], d["last_step"]))' "$output/train_summary.json" "$(date +%m-%d\ %H:%M)" "$COND" >> "$F3B/PROGRESS.md"
fi
exec bash "$F3B/eval-f3b.sh" "$COND" "$output/best"

#!/usr/bin/env bash
# F3b-subと同じ材料（data/F3b-sub）・同じ設定で、学習のseedだけを0から1に替えた F3b-sub-s1 を学習し、
# 続けて同じGPUで評価5集合を推論する。seedの比較で材料を作り直さないよう、材料はF3b-subのファイルを読むだけ。キューのジョブから呼ぶ。
set -euo pipefail
F3B="$HOME/voiceime-work-f3b"
TAG=F3b-sub-s1
source "$HOME/voiceime-work-f3custom/gpu-check.sh"
COND=F3b-sub
source "$F3B/train-env.sh"
# train-env.sh の引数のうち、--seed の値だけを替える。--seed がちょうど1回で値が0であることを確かめる。
n=0
for i in "${!ARGS[@]}"; do
  if [[ "${ARGS[$i]}" == --seed ]]; then
    [[ "${ARGS[$((i + 1))]}" == 0 ]] || { echo "--seed の値が0ではない: ${ARGS[$((i + 1))]}" >&2; exit 1; }
    ARGS[$((i + 1))]=1
    n=$((n + 1))
  fi
done
[[ $n -eq 1 ]] || { echo "--seed が $n 回ある" >&2; exit 1; }
output="$F3B/formatter-models/$TAG"
python3 - "$data/loader-audit.json" <<'PY'
import json, sys
d = json.load(open(sys.argv[1]))["total"]
assert all(d[k] == 0 for k in ("listed_but_target_reading", "merged_but_target_reading",
                               "target_surface_without_list_or_merge", "cap_violations"))
PY
if [[ ! -s "$output/train_summary.json" ]]; then
  test ! -e "$output"
  check_gpu
  echo "- $(date +%m-%d\ %H:%M) 学習開始 $TAG（材料 $COND、seed 1、GPU $CUDA_VISIBLE_DEVICES）" >> "$F3B/PROGRESS.md"
  (exec -a "voiceime-f3b-s1-train" "$PY" "$F2/source/train_fix.py" --output-dir "$output" "${ARGS[@]}")
  python3 -c 'import json,sys; d=json.load(open(sys.argv[1])); assert d["args"]["seed"] == 1; print("- %s 学習完了 %s best step %d・内部val loss %.4f、最終step %d" % (sys.argv[2], sys.argv[3], d["best_step"], d["best_eval_loss"], d["last_step"]))' "$output/train_summary.json" "$(date +%m-%d\ %H:%M)" "$TAG" >> "$F3B/PROGRESS.md"
fi
exec bash "$F3B/eval-f3b.sh" "$TAG" "$output/best"

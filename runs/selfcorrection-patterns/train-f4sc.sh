#!/usr/bin/env bash
# F4-sc（F3b-subの材料＋言い直しの型の追加行）の整形モデルを seed $1 で学習し、続けて同じGPUで評価6集合を推論する。
# 学習の設定は F3b-sub と同じ（~/voiceime-work-f3b/train-env.sh の引数）で、変えるのは --train の材料、--seed、出力先だけ。
# キューのジョブから呼ぶ。
set -euo pipefail
SEED="${1:?seed}"
F3B="$HOME/voiceime-work-f3b"
F4="$HOME/voiceime-work-f4sc"
TAG="F4-sc-s$SEED"
source "$HOME/voiceime-work-f3custom/gpu-check.sh"
COND=F3b-sub
source "$F3B/train-env.sh"
# キャッシュは F4 の作業場に置く（F3b の作業場へ書かない）。
export HF_HOME="$F4/cache/hf" XDG_CACHE_HOME="$F4/cache" TORCH_HOME="$F4/cache/torch" TRITON_CACHE_DIR="$F4/cache/triton"
# --train の値（F3b-sub の train.jsonl）と --seed の値（0）を、それぞれちょうど1回だけ置き換える。
n_train=0; n_seed=0
for i in "${!ARGS[@]}"; do
  case "${ARGS[$i]}" in
    --train)
      [[ "${ARGS[$((i + 1))]}" == "$data/train.jsonl" ]] || { echo "--train の値が想定と違う" >&2; exit 1; }
      ARGS[$((i + 1))]="$F4/data/F4-sc/train.jsonl"; n_train=$((n_train + 1));;
    --seed)
      [[ "${ARGS[$((i + 1))]}" == 0 ]] || { echo "--seed の値が0ではない" >&2; exit 1; }
      ARGS[$((i + 1))]="$SEED"; n_seed=$((n_seed + 1));;
  esac
done
[[ $n_train -eq 1 && $n_seed -eq 1 ]] || { echo "--train か --seed が1回ではない" >&2; exit 1; }
output="$F4/formatter-models/$TAG"
python3 - "$F4/data/F4-sc/loader-audit.json" <<'PY'
import json, sys
d = json.load(open(sys.argv[1]))["total"]
assert all(d[k] == 0 for k in ("listed_but_target_reading", "merged_but_target_reading",
                               "target_surface_without_list_or_merge", "cap_violations"))
PY
if [[ ! -s "$output/train_summary.json" ]]; then
  test ! -e "$output"
  check_gpu
  echo "- $(date +%m-%d\ %H:%M) 学習開始 $TAG（材料 F4-sc、seed $SEED、GPU $CUDA_VISIBLE_DEVICES）" >> "$F4/PROGRESS.md"
  (exec -a "voiceime-f4sc-train" "$PY" "$F2/source/train_fix.py" --output-dir "$output" "${ARGS[@]}")
  python3 -c 'import json,sys; d=json.load(open(sys.argv[1])); assert d["args"]["seed"] == int(sys.argv[4]); print("- %s 学習完了 %s best step %d・内部val loss %.4f、最終step %d" % (sys.argv[2], sys.argv[3], d["best_step"], d["best_eval_loss"], d["last_step"]))' "$output/train_summary.json" "$(date +%m-%d\ %H:%M)" "$TAG" "$SEED" >> "$F4/PROGRESS.md"
fi
exec bash "$F4/eval-f4sc.sh" "$TAG" "$output/best"

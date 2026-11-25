#!/usr/bin/env bash
# FULL-scratch（~/voiceime-work-wops/full1/train-and-eval.sh FULL-scratch）と同じ材料・学習コード・引数で、
# seed だけを 0 から 10 に替えた FULL-scratch-s10 を学習し、続けて同じGPUで評価5集合を F3 の辞書で推論する。
# 元の学習の引数（outputs/FULL-scratch/train_summary.json の args）と、seed と出力先を除いて全項目が一致することを学習前に確かめる。
# 元のジョブの容量評価と採点（wops の作業場に書く）は行わない。キューのジョブから呼ぶ。
set -euo pipefail
F3B="$HOME/voiceime-work-f3b"
SEEDS="$F3B/seeds"
TAG=FULL-scratch-s10
SEED=10
source "$HOME/voiceime-work-f3custom/gpu-check.sh"
# 元の FULL-scratch と同じ環境（train-and-eval.sh の冒頭と同じ）。
source "$HOME/voiceime-work-wops/rsi1/faculty-env.sh"
FULL="$WORK/full1"
FIX="$WORK/fix1"
export PYTHONPATH="$FIX:$PYTHONPATH:$WORK/fix2"
# キャッシュだけは seeds の作業場に置く（元の学習は wops の cache を使った）。
export XDG_CACHE_HOME="$SEEDS/cache" TORCH_HOME="$SEEDS/cache/torch" TRITON_CACHE_DIR="$SEEDS/cache/triton"
TRAIN_RUNS="$FULL/data/train-runs"
BASE_MODEL="$FR3/hf-cache/hub/models--Qwen--Qwen3.5-0.8B/snapshots/2fc06364715b967f1860aea9cf38778875588b17"
TRAIN_SCRIPT="$FIX/train_fix.py"
echo "b9a896d85574029b47061d0e31e039f160bed780b865830f4bde410811d3caef  $TRAIN_SCRIPT" | sha256sum -c -
output="$SEEDS/formatter-models/$TAG"
ARGS=(
  --model "$BASE_MODEL" --disable-cudnn-sdp
  --train "$FULL/data/train-fixed.jsonl" --augmentation "$FIX/data/augmentation-fixed.jsonl"
  --train-asr-run-nohint "$TRAIN_RUNS/first-pass.jsonl"
  --train-asr-run-combined "$TRAIN_RUNS/segment-merge.jsonl"
  --train-asr-run-qwen "$TRAIN_RUNS/qwen06-hypothesis.jsonl"
  --train-glossary-run "$TRAIN_RUNS/formatter-glossary.jsonl"
  --input-passes multiasr --allow-partial-asr --asr-noise-prob 1.0 --user-punct-prob 0.5
  --val "$FR3/inputs/val-select.jsonl"
  --val-asr-run-nohint "$D_INPUT/val-runs/first-pass.jsonl"
  --val-asr-run-combined "$D_INPUT/val-runs/segment-merge.jsonl"
  --val-asr-run-qwen "$D_INPUT/val-runs/qwen06-hypothesis.jsonl"
  --val-glossary-run "$D_INPUT/val-runs/formatter-glossary.jsonl"
  --glossary "$D_INPUT/legacy/training-glossary.jsonl"
  --method full --epochs 2 --learning-rate 2e-5
  --batch-size 16 --grad-accum 2 --max-length 1024 --eval-steps 250
  --dataloader-workers 16 --gradient-checkpointing
  --glossary-drop-prob 0 --max-distractors 8 --seed "$SEED"
)
# 学習前の確認：上の各引数の値が元の学習の args と同じで、違うのは seed だけであること。
"$PY" - "$FULL/outputs/FULL-scratch/train_summary.json" "${ARGS[@]}" <<'PY'
import json, sys
old = json.load(open(sys.argv[1]))["args"]
argv, given, i = sys.argv[2:], {}, 0
while i < len(argv):
    key = argv[i][2:].replace("-", "_")
    if i + 1 < len(argv) and not argv[i + 1].startswith("--"):
        given[key], i = argv[i + 1], i + 2
    else:
        given[key], i = True, i + 1
def same(a, b):
    if isinstance(a, bool) or isinstance(b, bool):
        return a is b or str(a) == str(b)
    if isinstance(a, (int, float)):
        return float(a) == float(b)
    return str(a) == str(b)
diff = sorted(k for k, v in given.items() if k not in old or not same(old[k], v))
assert diff == ["seed"], diff
PY
if [[ ! -s "$output/train_summary.json" ]]; then
  test ! -e "$output"
  check_gpu
  echo "- $(date +%m-%d\ %H:%M) 学習開始 $TAG（材料と設定は FULL-scratch、seed $SEED、GPU $CUDA_VISIBLE_DEVICES）" >> "$F3B/PROGRESS.md"
  (exec -a "voiceime-seeds-full-s10-train" "$PY" "$TRAIN_SCRIPT" --output-dir "$output" "${ARGS[@]}")
  "$PY" - "$FULL/outputs/FULL-scratch/train_summary.json" "$output/train_summary.json" "$SEED" <<'PY'
import json, sys
old, new = (json.load(open(p))["args"] for p in sys.argv[1:3])
diff = sorted(k for k in old.keys() | new.keys() if old.get(k) != new.get(k))
assert diff == ["output_dir", "seed"], diff
assert new["seed"] == int(sys.argv[3])
PY
  python3 -c 'import json,sys; d=json.load(open(sys.argv[1])); print("- %s 学習完了 %s best step %d・内部val loss %.4f、最終step %d（元のFULL-scratchとの引数の差は seed と出力先だけ）" % (sys.argv[2], sys.argv[3], d["best_step"], d["best_eval_loss"], d["last_step"]))' "$output/train_summary.json" "$(date +%m-%d\ %H:%M)" "$TAG" >> "$F3B/PROGRESS.md"
fi
exec bash "$SEEDS/eval-seeds.sh" "$TAG" "$output/best"

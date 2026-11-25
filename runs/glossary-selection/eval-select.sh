#!/usr/bin/env bash
# 整形モデル1本を、4つの選び方の一覧（上限48、F3の辞書、元のQwen）で評価5集合について推論する。
# 推論器と引数はF3-customの eval-f3.sh と同じで、一覧と専用評価の採否後の文だけを条件ごとに替える。
set -euo pipefail
F3="$HOME/voiceime-work-f3custom"
SEL="$HOME/voiceime-work-select"
source "$F3/gpu-check.sh"
source "$HOME/voiceime-work-asrft/f2/source/faculty-original.sh"
tag="${1:?モデル名}"
model="${2:?整形モデルの重み}"
test -s "$model/config.json"
novel="$FR3/inputs/test-novel-20261122"
check_gpu
# 本評価の条件と、通常文も再認識した参考の条件（<条件>-rerun、valとtest-novelだけ）。出力済みの集合は飛ばす。
for rule in current h hf hft g gf current-rerun h-rerun hf-rerun hft-rerun g-rerun gf-rerun; do
  jobs="$SEL/evaluation/inputs/$rule/jobs.json"
  [[ -s "$jobs" ]] || { echo "入力がない: $jobs" >&2; exit 1; }
  out="$SEL/evaluation/$tag/$rule/inference"
  ARGS=(--model "$model" --glossary "$novel/glossary-v1.jsonl" "$novel/glossary-v2.jsonl"
        "$F3/data/glossary-v3-additions-f3.jsonl" --batch-size 32 --max-glossary 48)
  mapfile -t splits < <(python3 -c 'import json,sys; print(*json.load(open(sys.argv[1])), sep="\n")' "$jobs")
  for split in "${splits[@]}"; do
    [[ -s "$out/$split.summary.json" ]] && continue
    mapfile -t f < <(python3 -c 'import json,sys; j=json.load(open(sys.argv[1]))[sys.argv[2]]; print(*(j[k] for k in ("glossary","manifest","first","combined","qwen","exclude")), sep="\n")' "$jobs" "$split")
    ARGS+=(--glossary-run "$split" "${f[0]}" --job-multiasr "$split" "${f[1]}" "${f[2]}" "${f[3]}" "${f[4]}" "${f[5]}")
  done
  [[ " ${ARGS[*]} " == *" --job-multiasr "* ]] || continue
  mkdir -p "$out"
  tmp=$(mktemp -d "$SEL/evaluation/$tag/batch-XXXX")
  repo="$FR3/repo"
  (
    cd "$repo"
    export PYTHONPATH="$repo/src:$FR3/python-deps:$FR3/kernels-venv/lib/python3.12/site-packages:$HOME/voiceime-work-f2b/.venv/lib/python3.12/site-packages"
    exec -a "voiceime-select-eval" "$PY" train/formatter/eval_transformers.py "${ARGS[@]}" --out-dir "$tmp"
  )
  mv "$tmp"/* "$out"/ && rmdir "$tmp"
  echo "- $(date +%m-%d\ %H:%M) 推論完了 $tag $rule" >> "$SEL/PROGRESS.md"
done

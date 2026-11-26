#!/usr/bin/env bash
# 整形モデル1本を、F4-sc と同じ評価6集合（5集合と val-selfcorr。eval-f4sc.sh と同じ入力）と、val-selfcorr の型6（100行）で推論する。
# 3つ目の引数に t6-only を渡すと型6だけを推論する（既存モデルの比較用）。出力は F5 の作業場。キューのジョブから呼ぶ。
set -euo pipefail
F3="$HOME/voiceime-work-f3custom"
F4="$HOME/voiceime-work-f4sc"
F5="$HOME/voiceime-work-f5sc"
source "$F5/gpu-guard.sh"
source "$F3/gpu-check.sh"
source "$HOME/voiceime-work-asrft/f2/source/faculty-original.sh"
tag="${1:?条件名}"
model="${2:?整形モデルの重み}"
only="${3:-}"
test -s "$model/config.json"
jobs="$F3/evaluation/inputs/jobs.json"
out="$F5/evaluation/$tag/inference"
novel="$FR3/inputs/test-novel-20261122"
sc="$F4/data/val-selfcorr"
t6="$F5/data/val-selfcorr-t6"
ARGS=(--model "$model" --glossary "$novel/glossary-v1.jsonl" "$novel/glossary-v2.jsonl"
      "$F3/data/glossary-v3-additions-f3.jsonl" --batch-size 32 --max-glossary 48)
if [[ "$only" != t6-only ]]; then
  for split in val test-novel val-custom novel-custom add-custom; do
    [[ -s "$out/$split.summary.json" ]] && continue
    mapfile -t f < <(python3 -c 'import json,sys; j=json.load(open(sys.argv[1]))[sys.argv[2]]; print(*(j[k] for k in ("glossary","manifest","first","combined","qwen","exclude")), sep="\n")' "$jobs" "$split")
    ARGS+=(--glossary-run "$split" "${f[0]}" --job-multiasr "$split" "${f[1]}" "${f[2]}" "${f[3]}" "${f[4]}" "${f[5]}")
  done
  if [[ ! -s "$out/val-selfcorr.summary.json" ]]; then
    ARGS+=(--glossary-run val-selfcorr "$sc/glossary.jsonl"
           --job-multiasr val-selfcorr "$sc/manifest.jsonl" "$sc/first-pass.jsonl" "$sc/segment-merge.jsonl" - -)
  fi
fi
if [[ ! -s "$out/val-selfcorr-t6.summary.json" ]]; then
  ARGS+=(--glossary-run val-selfcorr-t6 "$t6/glossary.jsonl"
         --job-multiasr val-selfcorr-t6 "$t6/manifest.jsonl" "$t6/first-pass.jsonl" "$t6/segment-merge.jsonl" - -)
fi
if [[ " ${ARGS[*]} " == *" --job-multiasr "* ]]; then
  check_gpu
  mkdir -p "$out"
  tmp=$(mktemp -d "$F5/evaluation/$tag/batch-XXXX")
  repo="$FR3/repo"
  (
    cd "$repo"
    export PYTHONPATH="$repo/src:$FR3/python-deps:$FR3/kernels-venv/lib/python3.12/site-packages:$HOME/voiceime-work-f2b/.venv/lib/python3.12/site-packages"
    exec -a "voiceime-f5sc-eval" "$PY" train/formatter/eval_transformers.py "${ARGS[@]}" --out-dir "$tmp"
  )
  mv "$tmp"/* "$out"/ && rmdir "$tmp"
fi
echo "- $(date +%m-%d\ %H:%M) 推論完了 $tag（$model${only:+、$only}）" >> "$F5/PROGRESS.md"

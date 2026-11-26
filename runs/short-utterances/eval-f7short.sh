#!/usr/bin/env bash
# 整形モデル1本を、F6-ref と同じ評価7集合（5集合、val-selfcorr、型6。eval-f6ref.sh と同じ入力）と val-short で推論する。
# 第3引数に val-short-only を渡すと val-short だけを推論する（既存の7集合の出力がある比較対象用）。
# val-r2 は val と入力が同じなので推論しない（採点で正解だけを替える）。出力は F7 の作業場。キューのジョブから呼ぶ。
set -euo pipefail
F3="$HOME/voiceime-work-f3custom"
F4="$HOME/voiceime-work-f4sc"
F5="$HOME/voiceime-work-f5sc"
F7="$HOME/voiceime-work-f7short"
source "$F7/gpu-guard.sh"
source "$F3/gpu-check.sh"
source "$HOME/voiceime-work-asrft/f2/source/faculty-original.sh"
tag="${1:?条件名}"
model="${2:?整形モデルの重み}"
only="${3:-}"
test -s "$model/config.json"
jobs="$F3/evaluation/inputs/jobs.json"
out="$F7/evaluation/$tag/inference"
novel="$FR3/inputs/test-novel-20261122"
sc="$F4/data/val-selfcorr"
t6="$F5/data/val-selfcorr-t6"
vs="$F7/data/val-short"
ARGS=(--model "$model" --glossary "$novel/glossary-v1.jsonl" "$novel/glossary-v2.jsonl"
      "$F3/data/glossary-v3-additions-f3.jsonl" --batch-size 32 --max-glossary 48)
if [[ "$only" != val-short-only ]]; then
  for split in val test-novel val-custom novel-custom add-custom; do
    [[ -s "$out/$split.summary.json" ]] && continue
    mapfile -t f < <(python3 -c 'import json,sys; j=json.load(open(sys.argv[1]))[sys.argv[2]]; print(*(j[k] for k in ("glossary","manifest","first","combined","qwen","exclude")), sep="\n")' "$jobs" "$split")
    ARGS+=(--glossary-run "$split" "${f[0]}" --job-multiasr "$split" "${f[1]}" "${f[2]}" "${f[3]}" "${f[4]}" "${f[5]}")
  done
  if [[ ! -s "$out/val-selfcorr.summary.json" ]]; then
    ARGS+=(--glossary-run val-selfcorr "$sc/glossary.jsonl"
           --job-multiasr val-selfcorr "$sc/manifest.jsonl" "$sc/first-pass.jsonl" "$sc/segment-merge.jsonl" - -)
  fi
  if [[ ! -s "$out/val-selfcorr-t6.summary.json" ]]; then
    ARGS+=(--glossary-run val-selfcorr-t6 "$t6/glossary.jsonl"
           --job-multiasr val-selfcorr-t6 "$t6/manifest.jsonl" "$t6/first-pass.jsonl" "$t6/segment-merge.jsonl" - -)
  fi
fi
if [[ ! -s "$out/val-short.summary.json" ]]; then
  ARGS+=(--glossary-run val-short "$vs/glossary.jsonl"
         --job-multiasr val-short "$vs/manifest.jsonl" "$vs/first-pass.jsonl" "$vs/segment-merge.jsonl"
         "$vs/qwen06-hypothesis.jsonl" -)
fi
if [[ " ${ARGS[*]} " == *" --job-multiasr "* ]]; then
  check_gpu
  mkdir -p "$out"
  tmp=$(mktemp -d "$F7/evaluation/$tag/batch-XXXX")
  repo="$FR3/repo"
  (
    cd "$repo"
    export PYTHONPATH="$repo/src:$FR3/python-deps:$FR3/kernels-venv/lib/python3.12/site-packages:$HOME/voiceime-work-f2b/.venv/lib/python3.12/site-packages"
    export PYTHONDONTWRITEBYTECODE=1
    "$PY" train/formatter/eval_transformers.py "${ARGS[@]}" --out-dir "$tmp"
  )
  mv "$tmp"/* "$out"/ && rmdir "$tmp"
fi
echo "- $(date +%m-%d\ %H:%M) 推論完了 $tag（$model${only:+、$only}）" >> "$F7/PROGRESS.md"

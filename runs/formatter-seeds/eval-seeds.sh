#!/usr/bin/env bash
# 整形モデル1本を、F3b-sub と同じ評価（eval-f3b.sh：F3の辞書で選んだ上限48の一覧、補助ASRは元のQwen）で評価5集合について推論する。
# 処理は ~/voiceime-work-f3b/eval-f3b.sh と同じで、出力先だけを seeds/evaluation/<名前>/inference にする。キューのジョブから呼ぶ。
set -euo pipefail
F3="$HOME/voiceime-work-f3custom"
F3B="$HOME/voiceime-work-f3b"
SEEDS="$F3B/seeds"
source "$F3/gpu-check.sh"
source "$HOME/voiceime-work-asrft/f2/source/faculty-original.sh"
tag="${1:?条件名}"
model="${2:?整形モデルの重み}"
test -s "$model/config.json"
jobs="$F3/evaluation/inputs/jobs.json"
out="$SEEDS/evaluation/$tag/inference"
novel="$FR3/inputs/test-novel-20261122"
ARGS=(--model "$model" --glossary "$novel/glossary-v1.jsonl" "$novel/glossary-v2.jsonl"
      "$F3/data/glossary-v3-additions-f3.jsonl" --batch-size 32 --max-glossary 48)
for split in val test-novel val-custom novel-custom add-custom; do
  [[ -s "$out/$split.summary.json" ]] && continue
  mapfile -t f < <(python3 -c 'import json,sys; j=json.load(open(sys.argv[1]))[sys.argv[2]]; print(*(j[k] for k in ("glossary","manifest","first","combined","qwen","exclude")), sep="\n")' "$jobs" "$split")
  ARGS+=(--glossary-run "$split" "${f[0]}" --job-multiasr "$split" "${f[1]}" "${f[2]}" "${f[3]}" "${f[4]}" "${f[5]}")
done
if [[ " ${ARGS[*]} " == *" --job-multiasr "* ]]; then
  check_gpu
  mkdir -p "$out"
  tmp=$(mktemp -d "$SEEDS/evaluation/$tag/batch-XXXX")
  repo="$FR3/repo"
  (
    cd "$repo"
    export PYTHONPATH="$repo/src:$FR3/python-deps:$FR3/kernels-venv/lib/python3.12/site-packages:$HOME/voiceime-work-f2b/.venv/lib/python3.12/site-packages"
    exec -a "voiceime-seeds-eval" "$PY" train/formatter/eval_transformers.py "${ARGS[@]}" --out-dir "$tmp"
  )
  mv "$tmp"/* "$out"/ && rmdir "$tmp"
fi
echo "- $(date +%m-%d\ %H:%M) 推論完了 $tag（$model）" >> "$F3B/PROGRESS.md"

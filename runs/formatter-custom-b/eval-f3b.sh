#!/usr/bin/env bash
# 整形モデル1本を、F3-customと同じ評価入力（F3の辞書で選んだ上限48の一覧、元のQwenの入力）で評価5集合について推論する。
# F3-customの eval-f3.sh と同じ処理で、出力先だけを ~/voiceime-work-f3b にする。
set -euo pipefail
F3="$HOME/voiceime-work-f3custom"
F3B="$HOME/voiceime-work-f3b"
source "$F3/gpu-check.sh"
source "$HOME/voiceime-work-asrft/f2/source/faculty-original.sh"
tag="${1:?条件名}"
model="${2:?整形モデルの重み}"
test -s "$model/config.json"
jobs="$F3/evaluation/inputs/jobs.json"
out="$F3B/evaluation/$tag/inference"
novel="$FR3/inputs/test-novel-20261122"
# 推論器は第2回と同じ（基準辞書v1・v2とF3の新規表記。一覧は全行で固定するため、ここは表記の補完にだけ使われる）。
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
  tmp=$(mktemp -d "$F3B/evaluation/$tag/batch-XXXX")
  repo="$FR3/repo"
  (
    cd "$repo"
    export PYTHONPATH="$repo/src:$FR3/python-deps:$FR3/kernels-venv/lib/python3.12/site-packages:$HOME/voiceime-work-f2b/.venv/lib/python3.12/site-packages"
    exec -a "voiceime-f3b-eval" "$PY" train/formatter/eval_transformers.py "${ARGS[@]}" --out-dir "$tmp"
  )
  mv "$tmp"/* "$out"/ && rmdir "$tmp"
fi
echo "- $(date +%m-%d\ %H:%M) 推論完了 $tag（$model）" >> "$F3B/PROGRESS.md"

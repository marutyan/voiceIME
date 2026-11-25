#!/usr/bin/env bash
# F3の辞書でヒントが変わった発話のHaas 2回目と区間の採否をやり直す（第2回の認識と同じ環境）。
set -euo pipefail
F3="$HOME/voiceime-work-f3custom"
source "$F3/gpu-check.sh"
base="$HOME/voiceime-work-custom"
qwen="$HOME/voiceime-work-qwenasr/exp-2026-11-21-qwen3asr-e2e/.venv/bin/python"
title_site="$HOME/voiceime-work/.venv/lib/python3.12/site-packages"
export PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 TOKENIZERS_PARALLELISM=false
export HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 HF_HUB_DISABLE_TELEMETRY=1
export PYTHONPATH="$F3/source:$base/round2:$base:$base/code/src:$base/code/datagen/text"
check_gpu
cd "$F3"
# 仮想環境のpythonはexec -aで名前を変えると環境を見失うため、第2回と同じく起動後にプロセス名を付ける。
"$qwen" -c '
import runpy, sys
site, script = sys.argv[1:]
sys.path.append(site)
from setproctitle import setproctitle
sys.path.pop()
setproctitle("voiceime-f3custom-haas")
sys.argv = [script]
runpy.run_path(script, run_name="__main__")
' "$title_site" "$F3/source/rerun_haas.py"
echo "- $(date +%m-%d\ %H:%M) Haas再認識完了 $(tr -d '\n ' < data/haas-rerun-summary.json)" >> "$F3/PROGRESS.md"

#!/usr/bin/env bash
# (1g)・(1g)+(2) を足した分。選び方を変えてヒントが変わった専用評価の発話だけ、Haasの2回目と区間の採否をやり直す（GPU）。
set -euo pipefail
SEL="$HOME/voiceime-work-select"
source "$HOME/voiceime-work-f3custom/gpu-check.sh"
source "$SEL/haas-env.sh"
check_gpu
cd "$SEL"
# 仮想環境のpythonはexec -aで名前を変えると環境を見失うため、F3-customと同じく起動後にプロセス名を付ける。
"$qwen" -c '
import runpy, sys
site, script = sys.argv[1:]
sys.path.append(site)
from setproctitle import setproctitle
sys.path.pop()
setproctitle("voiceime-select-haas")
sys.argv = [script]
runpy.run_path(script, run_name="__main__")
' "$title_site" "$SEL/source/rerun_select.py"
echo "- $(date +%m-%d\ %H:%M) Haas再認識完了 $(tr -d '\n ' < data/haas-rerun-summary.json)" >> "$SEL/PROGRESS.md"

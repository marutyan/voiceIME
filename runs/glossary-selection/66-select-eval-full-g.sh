#!/usr/bin/env bash
# (1g) を足した後、FULL-scratchを選び方の一覧で推論する（GPU）。
set -euo pipefail
exec bash "$HOME/voiceime-work-select/eval-select.sh" FULL-scratch "$HOME/voiceime-work-wops/full1/outputs/FULL-scratch/best"

#!/usr/bin/env bash
# FULL-scratchを4つの選び方の一覧で推論する（GPU）。
set -euo pipefail
exec bash "$HOME/voiceime-work-select/eval-select.sh" FULL-scratch "$HOME/voiceime-work-wops/full1/outputs/FULL-scratch/best"

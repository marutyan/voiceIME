#!/usr/bin/env bash
# 比較対象のFULL-scratchを、F3の辞書で選んだ一覧で評価5集合について推論し直す。
set -euo pipefail
exec bash "$HOME/voiceime-work-f3custom/eval-f3.sh" FULL-scratch "$HOME/voiceime-work-wops/full1/outputs/FULL-scratch/best"

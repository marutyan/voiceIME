#!/usr/bin/env bash
# F5-sc を seed 0 で学習し、続けて評価7集合を推論する。
set -euo pipefail
exec bash "$HOME/voiceime-work-f5sc/train-f5sc.sh" 0

#!/usr/bin/env bash
# F4-sc を seed 1 で学習し、続けて評価6集合を推論する。
set -euo pipefail
exec bash "$HOME/voiceime-work-f4sc/train-f4sc.sh" 1

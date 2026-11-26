#!/usr/bin/env bash
# F6-ref を seed 0 で学習し、続けて評価7集合を推論する。
set -euo pipefail
exec bash "$HOME/voiceime-work-f6ref/train-f6ref.sh" 0

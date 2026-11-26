#!/usr/bin/env bash
# F7-short を seed 0 で学習し、続けて評価8集合を推論する。
set -euo pipefail
exec bash "$HOME/voiceime-work-f7short/train-f7short.sh" 0

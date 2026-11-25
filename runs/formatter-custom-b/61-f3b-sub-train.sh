#!/usr/bin/env bash
# F3b-sub の整形モデルを学習し、続けて同じGPUで評価5集合を推論する。
set -euo pipefail
exec bash "$HOME/voiceime-work-f3b/train-f3b.sh" F3b-sub

#!/usr/bin/env bash
# F3b-sub と同じ材料・設定で seed だけを10にした整形モデルを学習し、続けて同じGPUで評価5集合を推論する。
set -euo pipefail
exec bash "$HOME/voiceime-work-f3b/seeds/train-f3b-s10.sh"

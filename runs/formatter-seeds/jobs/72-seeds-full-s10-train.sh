#!/usr/bin/env bash
# FULL-scratch と同じ材料・設定で seed だけを10にした整形モデルを学習し、続けて同じGPUで評価5集合を F3 の辞書で推論する。
set -euo pipefail
exec bash "$HOME/voiceime-work-f3b/seeds/train-full-s10.sh"

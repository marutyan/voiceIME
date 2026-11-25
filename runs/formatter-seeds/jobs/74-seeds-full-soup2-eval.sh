#!/usr/bin/env bash
# 重みを平均した整形モデル FULL-soup2 を、F3b-sub と同じ評価5集合で推論する（平均はCPUで作成済み）。
set -euo pipefail
exec bash "$HOME/voiceime-work-f3b/seeds/eval-seeds.sh" FULL-soup2 "$HOME/voiceime-work-f3b/seeds/formatter-models/FULL-soup2"

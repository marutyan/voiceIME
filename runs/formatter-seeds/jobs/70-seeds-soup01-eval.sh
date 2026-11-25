#!/usr/bin/env bash
# 重みを平均した整形モデル F3b-sub-soup01 を、F3b-sub と同じ評価5集合で推論する（平均はCPUで作成済み）。
set -euo pipefail
exec bash "$HOME/voiceime-work-f3b/seeds/eval-seeds.sh" F3b-sub-soup01 "$HOME/voiceime-work-f3b/seeds/formatter-models/F3b-sub-soup01"

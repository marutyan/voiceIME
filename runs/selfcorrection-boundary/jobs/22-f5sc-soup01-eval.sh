#!/usr/bin/env bash
# 重みを平均した F5-sc-soup01 を評価7集合で推論する（平均は CPU で作成済み）。
set -euo pipefail
exec bash "$HOME/voiceime-work-f5sc/eval-f5sc.sh" F5-sc-soup01 "$HOME/voiceime-work-f5sc/formatter-models/F5-sc-soup01"

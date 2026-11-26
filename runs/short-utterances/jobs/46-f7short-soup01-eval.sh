#!/usr/bin/env bash
# 重みを平均した F7-short-soup01 を評価8集合で推論する（平均は CPU で作成済み）。
set -euo pipefail
exec bash "$HOME/voiceime-work-f7short/eval-f7short.sh" F7-short-soup01 "$HOME/voiceime-work-f7short/formatter-models/F7-short-soup01"

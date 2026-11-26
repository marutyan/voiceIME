#!/usr/bin/env bash
# F5-sc-soup01 と F7-short-soup01 を0.5ずつ平均した F5F7-soup（4本の seed の best の等しい平均）を評価8集合で推論する（平均は CPU で作成済み）。
set -euo pipefail
exec bash "$HOME/voiceime-work-f7short/eval-f7short.sh" F5F7-soup "$HOME/voiceime-work-f7short/formatter-models/F5F7-soup"

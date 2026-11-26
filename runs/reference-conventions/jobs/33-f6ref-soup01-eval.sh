#!/usr/bin/env bash
# 重みを平均した F6-ref-soup01 を評価7集合で推論する（平均は CPU で作成済み）。
set -euo pipefail
exec bash "$HOME/voiceime-work-f6ref/eval-f6ref.sh" F6-ref-soup01 "$HOME/voiceime-work-f6ref/formatter-models/F6-ref-soup01"

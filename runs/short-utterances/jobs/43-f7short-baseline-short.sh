#!/usr/bin/env bash
# 比較対象の F5-sc-soup01（既定）と、ばらつきの目安の F5-sc-s0・s1 を val-short だけで推論する（ほかの7集合の出力は F5・F6 の作業場にある）。
set -euo pipefail
F5="$HOME/voiceime-work-f5sc"
F7="$HOME/voiceime-work-f7short"
bash "$F7/eval-f7short.sh" F5-sc-soup01 "$F5/formatter-models/F5-sc-soup01" val-short-only
bash "$F7/eval-f7short.sh" F5-sc-s0 "$F5/formatter-models/F5-sc-s0/best" val-short-only
bash "$F7/eval-f7short.sh" F5-sc-s1 "$F5/formatter-models/F5-sc-s1/best" val-short-only

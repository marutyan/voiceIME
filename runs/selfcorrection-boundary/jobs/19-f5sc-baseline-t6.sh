#!/usr/bin/env bash
# 既定の F4-sc-soup01 と、その前の F3b-sub-soup01 を val-selfcorr の型6だけで推論する（ほかの集合の出力は既存のものを読む）。
set -euo pipefail
F5="$HOME/voiceime-work-f5sc"
bash "$F5/eval-f5sc.sh" F4-sc-soup01 "$HOME/voiceime-work-f4sc/formatter-models/F4-sc-soup01" t6-only
bash "$F5/eval-f5sc.sh" F3b-sub-soup01 "$HOME/voiceime-work-f3b/seeds/formatter-models/F3b-sub-soup01" t6-only

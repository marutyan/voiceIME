#!/usr/bin/env bash
# 既定の F3b-sub-soup01 と、その元の2本（F3b-sub の seed 0・1）を val-selfcorr だけで推論する（評価5集合の出力は既存のものを読む）。
set -euo pipefail
F3B="$HOME/voiceime-work-f3b"
bash "$HOME/voiceime-work-f4sc/eval-f4sc.sh" F3b-sub-soup01 "$F3B/seeds/formatter-models/F3b-sub-soup01" selfcorr-only
bash "$HOME/voiceime-work-f4sc/eval-f4sc.sh" F3b-sub "$F3B/formatter-models/F3b-sub/best" selfcorr-only
bash "$HOME/voiceime-work-f4sc/eval-f4sc.sh" F3b-sub-s1 "$F3B/formatter-models/F3b-sub-s1/best" selfcorr-only

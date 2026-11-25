#!/usr/bin/env bash
# F3-customの score-env.sh（FULL-scratchの採点関数の環境）に、この作業とF3-customのスクリプトを足す。
source "$HOME/voiceime-work-f3custom/score-env.sh"
SEL="$HOME/voiceime-work-select"
export PYTHONPATH="$SEL/source:$F3/source:$PYTHONPATH"

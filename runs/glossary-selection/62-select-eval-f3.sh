#!/usr/bin/env bash
# F3-customを4つの選び方の一覧で推論する（GPU）。
set -euo pipefail
exec bash "$HOME/voiceime-work-select/eval-select.sh" F3-custom "$HOME/voiceime-work-f3custom/formatter-models/F3-custom/best"

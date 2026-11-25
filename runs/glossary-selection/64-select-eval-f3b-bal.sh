#!/usr/bin/env bash
# F3b-bal（F3bの担当が学習したbest）を4つの選び方の一覧で推論する（GPU）。
set -euo pipefail
exec bash "$HOME/voiceime-work-select/eval-select.sh" F3b-bal "$HOME/voiceime-work-f3b/formatter-models/F3b-bal/best"

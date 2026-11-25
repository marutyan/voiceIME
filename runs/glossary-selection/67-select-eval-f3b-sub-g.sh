#!/usr/bin/env bash
# (1g) を足した後、F3b-sub（F3bの担当が学習したbest）を4つの選び方の一覧で推論する（GPU）。
set -euo pipefail
exec bash "$HOME/voiceime-work-select/eval-select.sh" F3b-sub "$HOME/voiceime-work-f3b/formatter-models/F3b-sub/best"

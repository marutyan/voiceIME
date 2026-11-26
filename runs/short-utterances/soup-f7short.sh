#!/usr/bin/env bash
# 学習2本の引数を F5-sc-s0 と比べ（train・seed・output_dir 以外の差が無いこと）、最良・最終の重みの非有限値を数え、
# 2本の best を0.5ずつ平均した F7-short-soup01 を作る（CPU）。F6-ref と同じ手順と同じスクリプト（写し）。
set -euo pipefail
F7="$HOME/voiceime-work-f7short"
source "$HOME/voiceime-work-f3custom/score-env.sh"
cd "$F7/source"
export PYTHONDONTWRITEBYTECODE=1
"$PY" compare_args.py F7-short-s0 F7-short-s1
"$PY" audit_weights.py F7-short-s0 F7-short-s1
"$PY" soup.py "$F7/formatter-models/F7-short-soup01" "$F7/formatter-models/F7-short-s0/best" "$F7/formatter-models/F7-short-s1/best"

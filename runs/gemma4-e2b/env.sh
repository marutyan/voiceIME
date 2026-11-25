#!/usr/bin/env bash
# Gemma 4 E2B の作業で使う Python 環境と参照パス。プロジェクトと既存の faculty の環境は変えない。
G="$HOME/voiceime-work-gemma"
PY="$G/.venv/bin/python"
# exec -a でプロセス名を替えると venv の場所を実行ファイル名から探せなくなるため、元の Python と venv の site-packages を明示する。
export PYTHONHOME="$HOME/.local/share/uv/python/cpython-3.12.0-linux-x86_64-gnu"
# 用語集・プロンプトの共通処理は今の整形モデルの学習と同じソース（条件Dのrepo）、omitted語の判定は f2 のものを読む。
export PYTHONPATH="$G/source:$HOME/voiceime-work-wops/rsi1/source/src:$HOME/voiceime-work-asrft/f2/source:$G/.venv/lib/python3.12/site-packages"
export HF_HOME="$HOME/voiceime-work/hf" HF_HUB_OFFLINE=1 HF_HUB_DISABLE_TELEMETRY=1
export PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 TOKENIZERS_PARALLELISM=false
export PYTORCH_ALLOC_CONF=expandable_segments:True
export OMP_NUM_THREADS=4

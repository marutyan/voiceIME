#!/usr/bin/env bash
# 慣習読みの第2回と同じ実行環境（選択専用の読みに対応したvoiceimeのコード）をCPUで使う。
base="$HOME/voiceime-work-custom"
fr3="$HOME/voiceime-work-fr3"
F3="$HOME/voiceime-work-f3custom"
CPU_PY="$fr3/kernels-venv/bin/python"
export PYTHONHOME="$HOME/.local/share/uv/python/cpython-3.12.0-linux-x86_64-gnu"
export PYTHONPATH="$F3/source:$base/round2:$base:$base/code/src:$base/code/datagen/text:$fr3/python-deps:$fr3/kernels-venv/lib/python3.12/site-packages:$HOME/voiceime-work-f2b/.venv/lib/python3.12/site-packages"
export PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 CUDA_VISIBLE_DEVICES=""
export OMP_NUM_THREADS=4 MKL_NUM_THREADS=4 OPENBLAS_NUM_THREADS=4

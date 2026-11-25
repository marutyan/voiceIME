#!/usr/bin/env bash
# F3-customの cpu-env.sh と同じ環境で、voiceimeのコードだけをこの作業のもの（リポジトリの変更後のコード）に替えてCPUで使う。
base="$HOME/voiceime-work-custom"
fr3="$HOME/voiceime-work-fr3"
F3="$HOME/voiceime-work-f3custom"
SEL="$HOME/voiceime-work-select"
CPU_PY="$fr3/kernels-venv/bin/python"
export PYTHONHOME="$HOME/.local/share/uv/python/cpython-3.12.0-linux-x86_64-gnu"
export PYTHONPATH="$SEL/source:$F3/source:$base/round2:$base:$SEL/code/src:$base/code/datagen/text:$fr3/python-deps:$fr3/kernels-venv/lib/python3.12/site-packages:$HOME/voiceime-work-f2b/.venv/lib/python3.12/site-packages"
export PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 CUDA_VISIBLE_DEVICES=""
export OMP_NUM_THREADS=4 MKL_NUM_THREADS=4 OPENBLAS_NUM_THREADS=4

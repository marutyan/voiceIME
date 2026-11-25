#!/usr/bin/env bash
# F2・F2-mixの集計と同じ環境（FULL-scratchの採点関数）をCPUで使う。
source "$HOME/voiceime-work-asrft/f2/source/faculty-original.sh"
F2="$HOME/voiceime-work-asrft/f2"
F3="$HOME/voiceime-work-f3custom"
export PYTHONPATH="$F2/source:$PYTHONPATH:$WORK/fix2"
export CUDA_VISIBLE_DEVICES="" OMP_NUM_THREADS=4

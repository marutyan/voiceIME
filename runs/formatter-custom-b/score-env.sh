#!/usr/bin/env bash
# F3-customの採点と同じ環境（FULL-scratchの採点関数）をCPUで使い、F3-customの採点・区間のコードも読めるようにする。
source "$HOME/voiceime-work-asrft/f2/source/faculty-original.sh"
F2="$HOME/voiceime-work-asrft/f2"
F3B="$HOME/voiceime-work-f3b"
export PYTHONPATH="$F3B/source:$HOME/voiceime-work-f3custom/source:$F2/source:$PYTHONPATH:$WORK/fix2"
export CUDA_VISIBLE_DEVICES="" OMP_NUM_THREADS=4

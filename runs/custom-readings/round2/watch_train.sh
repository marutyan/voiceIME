#!/usr/bin/env bash
# 割り当て待ちと自ジョブの完了を見て、相乗り検出による停止だけを再登録する。
set -euo pipefail
q="$HOME/voiceime-queue"
work="$HOME/voiceime-work-custom/round2"
exec 9>"$work/train-watch.lock"
flock -n 9
name="${1:-70-custom-r2-train}"
retry=0

while :; do
    if [[ -e "$q/pending/$name.sh" || -e "$q/running/$name.sh" ]]; then
        sleep 30
        continue
    fi
    if [[ -s "$q/done/$name.util" ]]; then
        cat "$q/done/$name.util"
        test -f "$work/train.complete"
        nvidia-smi -i 1,2,3 --query-gpu=index,memory.used,utilization.gpu --format=csv
        if pgrep -af '^[^ ]*voiceime-custom-|^[^ ]*python[^ ]* [^ ]*voiceime-custom-' ; then
            echo "慣習読みジョブのプロセスが残っています" >&2
            exit 3
        fi
        exit 0
    fi
    if [[ -s "$q/failed/$name.util" ]]; then
        cat "$q/failed/$name.util"
        if grep -q 'rc=75 ' "$q/failed/$name.util" ||
           grep -Fq '割り当てられたGPUに別の計算プロセスがあります' "$q/failed/$name.log"; then
            retry=$((retry + 1))
            name="70-custom-r2-train-shared-$(date +%Y%m%d%H%M%S)-$retry"
            test ! -e "$q/STOP"
            nvidia-smi -i 1,2,3 --query-gpu=index,memory.used,utilization.gpu --format=csv
            install -m 755 "$work/70-custom-r2-train.sh" "$q/staging/$name.sh"
            mv "$q/staging/$name.sh" "$q/pending/$name.sh"
            printf '%s\n' "- 第2回 学習材料のジョブをGPUの相乗り検出で停止し、$name として再登録。" >> "$HOME/voiceime-work-custom/PROGRESS.md"
        else
            exit 1
        fi
    else
        sleep 30
    fi
done

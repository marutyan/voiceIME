#!/usr/bin/env bash
# 教師文の完了と資料の抜き取り確認を待ち、評価、学習材料を順にキューに置く。
set -euo pipefail
q="$HOME/voiceime-queue"
work="$HOME/voiceime-work-custom/round2"
exec 9>"$work/sequence.lock"
flock -n 9

wait_job() {
    local name="$1"
    while [[ ! -f "$q/done/$name.util" && ! -f "$q/failed/$name.util" ]]; do
        sleep 20
    done
    if [[ -f "$q/failed/$name.util" ]]; then
        cat "$q/failed/$name.util" >&2
        return 1
    fi
    cat "$q/done/$name.util"
}

submit() {
    local name="$1"
    if [[ ! -e "$q/pending/$name.sh" && ! -e "$q/running/$name.sh" &&
          ! -e "$q/done/$name.util" && ! -e "$q/failed/$name.util" ]]; then
        test ! -e "$q/STOP"
        nvidia-smi -i 1,2,3 --query-gpu=index,memory.used,utilization.gpu --format=csv
        install -m 755 "$work/$name.sh" "$q/staging/$name.sh"
        mv "$q/staging/$name.sh" "$q/pending/$name.sh"
    fi
    wait_job "$name"
}

wait_job "${1:-70-custom-r2-sentences}"
while [[ ! -s "$work/source-audit.json" ]]; do sleep 20; done
submit "${2:-70-custom-r2-eval}"
submit "${3:-70-custom-r2-train}"
nvidia-smi -i 1,2,3 --query-gpu=index,memory.used,utilization.gpu --format=csv
if pgrep -af '^[^ ]*voiceime-custom-|^[^ ]*python[^ ]* [^ ]*voiceime-custom-' ; then
    echo "実験のプロセスが残っています" >&2
    exit 3
fi

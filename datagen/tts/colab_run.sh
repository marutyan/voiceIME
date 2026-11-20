#!/bin/bash
# 手元のMacで実行する。ColabのGPUで参照音声と合成音声を作り、出力を少しずつ手元へ持ち帰る。
# 途中で止まった場合（手元のスクリプト、ColabのVMのどちらでも）は、同じ引数で再実行すると続きから作る。
# 手元に持ち帰った parts/*.jsonl をColabへ送り直し、記録済みの行を飛ばすため。
#
# 使い方: datagen/tts/colab_run.sh <入力JSONL> <出力先（手元）> [入力に split が無いときの値]
# 環境変数:
#   COLAB_CONFIG  colab CLI のセッション状態ファイル（担当ごとに分ける）
#   SESSION       セッション名（既定 tts-gen）
#   GPU           既定 L4
#   BATCH_SIZE    一括生成の件数（既定 16）
#   POLL_SEC      持ち帰りの間隔（秒、既定 300）
#   VOICE_DIR     参照音声の置き場所（既定 <出力先>/voices）。本番ではpilotで作った声を指定する
#   KEEP_SESSION  1 なら終了後もセッションを止めない
#   COLAB_TIMEOUT colab CLI の1回の呼び出しの上限（秒、既定 300）。CLIが接続の段階で止まることがあるため
set -euo pipefail

INPUT=$(cd "$(dirname "$1")" && pwd)/$(basename "$1")
mkdir -p "$2"
OUT=$(cd "$2" && pwd)
DEFAULT_SPLIT=${3:-}
HERE=$(cd "$(dirname "$0")" && pwd)
REPO=$(cd "$HERE/../.." && pwd)
SESSION=${SESSION:-tts-gen}
GPU=${GPU:-L4}
BATCH_SIZE=${BATCH_SIZE:-16}
POLL_SEC=${POLL_SEC:-300}
VOICE_DIR=${VOICE_DIR:-$OUT/voices}
# colab CLI は接続の段階で戻らなくなることがあるため、timeout があれば上限を付けて呼ぶ。
if command -v timeout > /dev/null; then
  COLAB=(timeout "${COLAB_TIMEOUT:-300}" colab ${COLAB_CONFIG:+--config "$COLAB_CONFIG"})
else
  COLAB=(colab ${COLAB_CONFIG:+--config "$COLAB_CONFIG"})
fi
R=/content/tts  # Colab上の作業場所
WORK=$(mktemp -d)
trap 'rm -rf "$WORK"' EXIT
SPLIT_ARG=${DEFAULT_SPLIT:+--default-split $DEFAULT_SPLIT}

# Colab上でシェルのコマンドを実行し、出力を表示する。
remote() {
  local q
  q=$(python3 -c 'import json,sys; print(json.dumps(sys.argv[1]))' "$1")
  printf '%s\n' "import subprocess; r = subprocess.run($q, shell=True, capture_output=True); print(r.stdout.decode(errors='replace')[-4000:]); print(r.stderr.decode(errors='replace')[-2000:])" \
    | "${COLAB[@]}" exec -s "$SESSION" 2>/dev/null
}

# 記録（parts）とログを持ち帰り、記録にあるのに手元に無い音声と参照音声だけを取ってくる。
# 時刻ではなく手元の不足分で決めるため、どこで止まっても取りこぼさない。
sync_back() {
  remote "cd $R/out && tar czf $R/sync_meta.tgz parts logs env 2>/dev/null; true" > /dev/null
  "${COLAB[@]}" download -s "$SESSION" "$R/sync_meta.tgz" "$WORK/sync_meta.tgz" > /dev/null 2>&1 || return 1
  tar xzf "$WORK/sync_meta.tgz" -C "$OUT"
  python3 - "$OUT" "$VOICE_DIR" "$HERE/voices.json" > "$WORK/need.txt" <<'PY'
import json, pathlib, sys
out, vdir, vjson = map(pathlib.Path, sys.argv[1:4])
for part in sorted((out / "parts").glob("*.jsonl")):
    if part.name.endswith(".failed.jsonl"):
        continue
    for line in part.read_text().splitlines():
        try:
            i = json.loads(line)["manifest"]["id"]
        except (ValueError, KeyError):
            continue
        if not (out / "audio" / f"{i}.wav").exists():
            print(f"out/audio/{i}.wav")
for v in json.loads(vjson.read_text()):
    if not (vdir / f"{v['speaker']}.wav").exists():
        print(f"voices/{v['speaker']}.wav")
PY
  if [ -s "$WORK/need.txt" ]; then
    "${COLAB[@]}" upload -s "$SESSION" "$WORK/need.txt" "$R/need.txt" > /dev/null 2>&1 || return 1
    remote "cd $R && while read f; do [ -f \"\$f\" ] && echo \"\$f\"; done < need.txt > need_ok.txt; tar czf sync_files.tgz -T need_ok.txt" > /dev/null
    "${COLAB[@]}" download -s "$SESSION" "$R/sync_files.tgz" "$WORK/sync_files.tgz" > /dev/null 2>&1 || return 1
    rm -rf "$WORK/x" && mkdir -p "$WORK/x" "$OUT/audio" "$VOICE_DIR"
    tar xzf "$WORK/sync_files.tgz" -C "$WORK/x"
    [ -d "$WORK/x/out/audio" ] && find "$WORK/x/out/audio" -name '*.wav' -exec mv {} "$OUT/audio/" \;
    [ -d "$WORK/x/voices" ] && find "$WORK/x/voices" -name '*.wav' -exec mv {} "$VOICE_DIR/" \;
  fi
  echo "[$(date +%H:%M:%S)] 持ち帰り: 音声 $(find "$OUT/audio" -name '*.wav' 2>/dev/null | wc -l | tr -d ' ')件"
}

# 1. セッションを用意する（既にあれば使う）。
if ! "${COLAB[@]}" sessions 2>/dev/null | grep -q "^\[$SESSION\]"; then
  "${COLAB[@]}" new -s "$SESSION" --gpu "$GPU"
fi
T0=$(date +%s)

# 前回の生成がまだColab上で動いていれば、送り直しと起動を飛ばして持ち帰りだけを続ける。
JOB_STATE=$(remote "pgrep -f 'bash $R/[j]ob.sh' > /dev/null && echo JOB_RUNNING || echo JOB_IDLE" || true)
if echo "$JOB_STATE" | grep -q JOB_RUNNING; then
  echo "Colab上で生成が動作中のため、持ち帰りだけを続ける"
elif ! echo "$JOB_STATE" | grep -q JOB_IDLE; then
  # 確認できないまま起動すると生成が二重に動くおそれがあるため、ここで止める。
  echo "Colab上の生成の状態を確認できなかった。時間をおいて再実行する" >&2
  exit 1
else
# 2. コード、入力、既存の参照音声と記録（再開用）をまとめて送る。
mkdir -p "$WORK/up/code" "$WORK/up/out/parts" "$WORK/up/voices"
cp "$HERE"/*.py "$HERE"/*.sh "$HERE/voices.json" "$WORK/up/code/"
cp "$INPUT" "$WORK/up/input.jsonl"
[ -d "$OUT/parts" ] && cp "$OUT"/parts/*.jsonl "$WORK/up/out/parts/" 2>/dev/null || true
[ -d "$VOICE_DIR" ] && cp "$VOICE_DIR"/tts-voice-*.wav "$WORK/up/voices/" 2>/dev/null || true
COPYFILE_DISABLE=1 tar --no-xattrs -czf "$WORK/up.tgz" -C "$WORK/up" .
"${COLAB[@]}" upload -s "$SESSION" "$WORK/up.tgz" /content/tts_up.tgz > /dev/null
remote "mkdir -p $R && tar xzf /content/tts_up.tgz -C $R"

# 3. Colab上で、環境の準備、参照音声の作成、二つのTTSでの生成を裏で動かす。
#    二つのTTSは同じGPUへ同時に載せる（L4の24GBに収まり、合計の処理が速くなるため）。
cat > "$WORK/job.sh" <<EOF
#!/bin/bash
set -uo pipefail
mkdir -p $R/out/logs $R/out/env
cd $R/code
bash setup_colab.sh >> $R/out/logs/setup.log 2>&1 || { echo JOB_FAIL setup > $R/status; exit 1; }
uv pip freeze --python /content/Irodori-TTS/.venv/bin/python > $R/out/env/irodori.txt
uv pip freeze --python /content/venv-qwen/bin/python > $R/out/env/qwen.txt
/content/venv-qwen/bin/python make_voices.py --voices voices.json --out $R/voices >> $R/out/logs/voices.log 2>&1 || { echo JOB_FAIL voices > $R/status; exit 1; }
COMMON="--input $R/input.jsonl --voices voices.json --voice-dir $R/voices --out $R/out --batch-size $BATCH_SIZE $SPLIT_ARG"
PYTHONPATH=/content/Irodori-TTS /content/Irodori-TTS/.venv/bin/python synthesize.py run --engine ja \$COMMON >> $R/out/logs/ja.log 2>&1 &
P1=\$!
/content/venv-qwen/bin/python synthesize.py run --engine multi \$COMMON >> $R/out/logs/multi.log 2>&1 &
P2=\$!
wait \$P1; S1=\$?; wait \$P2; S2=\$?
[ \$S1 -eq 0 ] && [ \$S2 -eq 0 ] && echo JOB_DONE > $R/status || echo "JOB_FAIL ja=\$S1 multi=\$S2" > $R/status
EOF
"${COLAB[@]}" upload -s "$SESSION" "$WORK/job.sh" "$R/job.sh" > /dev/null
remote "rm -f $R/status; nohup bash $R/job.sh > $R/job.out 2>&1 &"
echo "Colabで生成を開始した（セッション ${SESSION}）"
fi

# 4. 終わるまで、一定間隔で出力を持ち帰る。
while true; do
  sleep "$POLL_SEC"
  STATUS=$(remote "cat $R/status 2>/dev/null; tail -n 1 $R/out/logs/ja.log $R/out/logs/multi.log 2>/dev/null" || true)
  echo "$STATUS" | grep -E "^\[(ja|multi)\]" | tail -2 || true
  sync_back || echo "持ち帰りに失敗した。次の間隔でやり直す"
  if echo "$STATUS" | grep -q "JOB_DONE\|JOB_FAIL"; then
    echo "$STATUS" | grep "JOB_"
    break
  fi
done

# 5. 手元でmanifestをまとめ、セッションを止める。
uv run --project "$REPO" python "$HERE/synthesize.py" merge --input "$INPUT" --out "$OUT" $SPLIT_ARG
echo "Colabの使用時間: $(( ($(date +%s) - T0) / 60 ))分"
if [ "${KEEP_SESSION:-0}" != 1 ]; then
  "${COLAB[@]}" stop -s "$SESSION"
fi
echo "$STATUS" | grep -q JOB_DONE

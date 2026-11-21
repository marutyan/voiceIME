# 用語集v2の学習文と初見語評価文

`pipeline.py` は、第1版の文章生成と同じ用途・長さ・フィラー・言い直し・タグの条件を使い、用語集v2向けの学習データと `test-novel` を計画・検査します。第1版の検査処理は `datagen/text/checks.py` から再利用します。

このworktreeでは大きなデータは持たず、用語集、v1用語集、近音語ファイルは呼び出し時にパスで渡します。出力は指定した作業ディレクトリと出力ディレクトリだけに書きます。

## 入力

- `glossary-v2.jsonl`: `surface`、`readings`、`category`、`split` を持つ用語集。`style` が無い場合は表記から検査用の値を補います。
- `glossary-v2-confusables.jsonl`: `surface` と、最大5件の `confusables` 配列を持つ用語集。候補は文字列または `surface` を持つobjectです。
- v1の `glossary.jsonl`: v2とsurfaceを比較し、v1に無いheld-out語を選ぶために使います。

## 計画

手元のPCで実行します。用語集v2のtrain語は既定で各8文分を計画します（最低5回×1.5倍の予備）。行は第1版と同じく1〜4語を含み、学習用全体の約15%は用語なし、約10%は変更なしです。さらに学習行全体の約15%で、割り当てた語を1つ用語集から外します。近音候補は各正解語につき最大5件です。train用の辞書にはheld-out語を入れません。

```bash
VOICEIME_TEXT_DATA=/path/to/voiceIME/data/text
WORK=/private/tmp/voiceime-text-v3

uv run python datagen/text_v3/pipeline.py plan \
  --glossary-v2 "$VOICEIME_TEXT_DATA/glossary-v2.jsonl" \
  --confusables "$VOICEIME_TEXT_DATA/glossary-v2-confusables.jsonl" \
  --legacy-glossary "$VOICEIME_TEXT_DATA/glossary.jsonl" \
  --work "$WORK" \
  --minimum-repeats 5 \
  --overgeneration 1.5 \
  --novel-count 400
```

`requests-train.jsonl` と `requests-test-novel.jsonl` が教師LLMへの要求です。`specs-*.jsonl` は条件、辞書、用語の割り当てを記録します。初見語は完成時に300〜500文残るよう、既定では最大500件を依頼します。500語はv1にないheld-out語から重複なく選びます。

辞書抜け行では、教師プロンプトに正解surfaceの英字表記を渡しません。読みだけを示し、話されたカタカナを正解にも残すか、明白な崩れを読みの範囲で最小限に直すよう指示します。検査では英字surfaceがtargetや辞書へ漏れていないこと、読みがspokenとtargetに残ることを確かめます。

近音語ファイルに行が無い語は近音候補を作り足しません。現時点の計画結果ではv2本体とconfusablesの更新時刻が異なり、ファイル間に欠落と古い参照が見つかりました。計画レポートは候補が無い語数と、辞書内のtrain候補を持つtrain語数を記録します。完成版のconfusablesを受け取った後に再計画してください。

## 教師LLMへの送信と再開

vLLM OpenAI互換サーバーへ接続できる環境で実行します。base URLは `http://host:8000/v1` または `http://host:8000` の形で渡します。要求の成功行は完了ごとに出力へ追記し、再実行時は同じidを飛ばします。失敗は最大3回再試行し、最後まで失敗した要求は出力へ書かないため、同じコマンドを再実行すると再試行できます。

```bash
uv run python datagen/text_v3/client.py "$WORK/requests-train.jsonl" "$WORK/outputs-train.jsonl" \
  --base-url http://faculty:8000/v1 --concurrency 8 --retries 3
uv run python datagen/text_v3/client.py "$WORK/requests-test-novel.jsonl" "$WORK/outputs-test-novel.jsonl" \
  --base-url http://faculty:8000/v1 --concurrency 8 --retries 3
```

不足語の追加生成は、後述の `coverage-train.jsonl` を使って計画します。追加要求は元の `outputs-train.jsonl` へ追記するので、成功済みidは重複しません。

## 検査と書き出し

手元のPCで実行します。

```bash
uv run python datagen/text_v3/pipeline.py build \
  --glossary-v2 "$VOICEIME_TEXT_DATA/glossary-v2.jsonl" \
  --legacy-glossary "$VOICEIME_TEXT_DATA/glossary.jsonl" \
  --work "$WORK" \
  --train-outputs "$WORK/outputs-train.jsonl" \
  --novel-outputs "$WORK/outputs-test-novel.jsonl" \
  --out-dir "$WORK/built" \
  --minimum-repeats 5
```

`train.jsonl` は各train語の正解surfaceが `terms` に5回以上残り、held-out語がtarget、spoken、glossaryへ漏れず、辞書抜け語がカタカナのまま保持された場合だけ完成名で書き出します。条件を満たさない場合は `train.partial.jsonl` と `coverage-train.jsonl` を残して終了コード2を返します。coverageの `accepted` はtargetにsurfaceがある件数、`spoken_assignments` は割り当てた発話件数です。欠けた語だけ追加計画を作り、出力を追記した後に新しい出力先で再度buildします。

```bash
uv run python datagen/text_v3/pipeline.py plan \
  --glossary-v2 "$VOICEIME_TEXT_DATA/glossary-v2.jsonl" \
  --confusables "$VOICEIME_TEXT_DATA/glossary-v2-confusables.jsonl" \
  --legacy-glossary "$VOICEIME_TEXT_DATA/glossary.jsonl" \
  --work "$WORK" --minimum-repeats 5 --overgeneration 1.5 \
  --top-up-from "$WORK/coverage-train.jsonl"
```

`test-novel.jsonl` には `terms` と `novel_terms` を持たせます。両方に対象surfaceを記録し、推論時に `novel_terms` を `--exclude-terms` へ渡すことで、用語集に含める場合と除く場合を同じ行で比較できます。train語比率の検査対象は正解の `terms` です。音の近い候補としてglossaryに置かれたtrain語は正解語数に含めません。

### 現在の学習コードとの接続

生成した行の `glossary` は推論時の形式で正確に記録します。ただし現行の `train/formatter/train.py` は、行の辞書をそのまま学習入力にせず、本文を全体poolへ照合して再選択します（132行、144〜149行）。そのため、意図的に抜いた語が学習プロンプトへ再度入る場合があります。抜いた状態を確実に学習させるには、学習コードが行の辞書を優先する対応が別途必要です。

## 初回確認と生成量

実際の教師生成を始める前に、偽の小さな用語集と固定出力で割り当て、held-out分離、辞書抜け、近音候補、初見語の検査を確認します。v2の全件を使った計画では、`plan-summary-*.json` に要求数とprompt本文の文字数が出ます。promptのtoken数はサーバーのtokenizerに依存するため、要求ファイルにtoken数を捏造して記録しません。v1の教師出力で実測した平均を使った概算は作業報告に明記します。

合成音声の作成や6声での読み上げは、このスクリプトの対象外です。`test-novel` はテキスト生成後、評価専用の6声で別途読み上げます。

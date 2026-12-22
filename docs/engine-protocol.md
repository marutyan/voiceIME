# アプリと認識エンジンの通信形式

Swift製のアプリ（起動キー、録音、区切り、貼り付けを担う）と、Python製の認識エンジン（ASRと整形を担う）は、エンジンの標準入出力で1行1件のJSONをやり取りする。モデルを差し替えてもアプリを変えずに済むよう、この境界で分ける。

## 役割

| 担当 | 役割 |
| --- | --- |
| アプリ | 起動キーの監視、録音、無音での区切り、区間ごとのWAVの書き出し、宛先の照合、貼り付け、クリップボードの復元、状態の表示 |
| エンジン | モデルの読み込みとwarm-up、区間ごとの認識、用語集の適用、整形、出力の検査、履歴の記録 |

## 音声の受け渡し

- アプリは録音中、無音が600ms続いた時点、または区間が20秒に達した時点で区間を確定し、16kHz・モノラル・16bitのWAVを一時ディレクトリへ書き出して、そのパスを送る。
- 無音の判定に使う音量のしきい値は、録音開始直後の約300msから背景雑音を測って決める。
- 一時ファイルは、エンジンが結果を返した後にアプリが消す。ただし直前の発話の一時WAVは、直前の出力の訂正で保存できるよう、次の発話の`result`を受け取るまで（またはアプリ終了まで）残す。

## アプリからエンジンへ

```json
{"type": "prewarm"}
{"type": "start", "session_id": "s-0001", "app": {"bundle_id": "com.apple.dt.Xcode", "name": "Xcode"}}
{"type": "segment", "session_id": "s-0001", "seq": 0, "wav_path": "/tmp/voiceime/s-0001-0.wav"}
{"type": "finish", "session_id": "s-0001", "mode": "formatted"}
{"type": "cancel", "session_id": "s-0001"}
{"type": "correction_draft", "request_id": "q-0001", "session_id": "s-0007", "corrected_text": "Qwenで書き起こした文を確認しておいて。"}
{"type": "correction_commit", "request_id": "q-0002", "session_id": "s-0007", "corrected_text": "Qwenで書き起こした文を確認しておいて。", "glossary_additions": [{"surface": "Qwen", "readings": ["クイズ"]}]}
{"type": "shutdown"}
```

- `prewarm`：Mac本体または画面のスリープ復帰時に、アプリが待機中なら送る。最後のモデル使用から60秒以上たっていれば、認識と整形のモデルを読み戻す。音声やセッションIDは送らず、エンジンからの応答や履歴も作らない。復帰通知が重なっても読み戻しは一度だけ行う。
- `start`：録音を始めた時点で送る。エンジンはこれを受けて、整形用LLMの準備（KVキャッシュの用意など）を始めてよい。任意の欄`screen_text`（文字列、最大4,000字）に、録音開始時に前面ウィンドウを文字認識した結果を入れる。エンジンはこれを用語のヒントに使う（用語集の`surface`が画面に現れた語を優先してASRへ渡し、整形LLMへの参考にも加える）。画面の文字は履歴には保存しない。訂正を確定したときだけ`data/user/corrections.jsonl`に保存する。
  任意の欄`context_text`（文字列、最大4,000字。超えた分は末尾の4,000字を使う）に、入力欄のカーソルより前の文など、これから話す内容の文脈を入れる。評価のスクリプトもこの欄で文脈を渡す。`context_text`は履歴にも訂正の記録にも保存しない。ただし`--formatter-context`を1以上にした場合は、整形へ渡した文脈の文（`context_text`の末尾を含む）を履歴の`formatter_context`に残す。
  エンジンは、`result`を返した発話の整形後の文（`text`）を、`start`の`app`の`name`ごとにメモリだけに覚える（保存しない）。新しい`start`では、同じアプリへの直近`--context-utterances`件（既定0＝使わない。候補選びだけでは効果が無かったため）のうち、`--context-minutes`分（既定10）以内に返した発話の文を文脈に使う。アプリ名が無い場合と`--context-utterances 0`の場合は使わない。
  `context_text`と直前の発話の文（`context_text`を先に、発話は新しい順）から、画面の文字と同じ規則で辞書の語を選び、画面の文字から選んだ語の後ろに、重複を除いて最大8語まで足す。足した語は画面の語と同じく、ASRの2回目のヒントと整形LLMの候補へ優先して渡す。整形LLMへの入力の形式は変わらず、候補の一覧に語が加わるだけである。文脈は`start`の時点で決まるため、先読み整形の再利用の判定でも画面の語と同じ扱いになる。
  `--formatter-context N`（既定0＝渡さない。今の整形モデルは文脈を学習していないため）を1以上にし、`--formatter-input d`で整形へ複数のASR結果を渡す場合は、整形LLMへの入力の文脈の欄（`FormatterInput.context`）にも文脈の文を入れる。文脈の文は、同じアプリへ`--context-minutes`分以内に返した直近N件の発話の文を古い順に改行でつなぎ、続けて改行の後に`context_text`を置き、全体の末尾300字に切ったもの（整形の入力を長くしすぎず遅延を抑えるため）。文脈が空なら文脈の欄を作らず、従来と同じプロンプトになる。Nは`--context-utterances`（候補選びに使う件数）とは独立に決まり、エンジンは直前の発話をどちらか大きい方の件数まで覚える。文脈の文も`start`の時点で決まり、先読み整形と確定時の整形で同じ値を使うため、先読み整形の再利用の判定（`formatter_input`の一致）を妨げない。
- `segment`：区間を確定するたびに送る。`seq`は0から連番。エンジンは受け取った区間から順に認識を進める。
- `finish`：キーを離した時点で、最後の区間を送った直後に送る。`mode`は`formatted`（整形する）か`raw`（整形せず認識結果だけ返す）。
- `cancel`：録音を取り消した場合。エンジンはその`session_id`の処理を捨て、結果を返さない。
- `correction_draft`：直前の出力を本人が小窓で直したときに送る。エンジンは直す前の出力と`corrected_text`の差分から、ユーザー辞書に足す語の候補を返す。何も保存しない。
- `correction_commit`：訂正を確定したときに送る。エンジンは訂正の記録と音声を保存し、`glossary_additions`（空配列でもよい）を本人用の辞書へ足して読み直す。`readings`はカタカナ（`ァ`〜`ヺ`と`ー`）だけの文字列の配列で、空配列でもよい。アプリは元の欄の置き換えを先に試し、その結果と状況を任意の欄`replacement`（オブジェクト）に入れて送る。項目は`result`（`replaced`、`copied_to_clipboard`、`clipboard_write_failed`）、`reason`（置き換えられなかった理由。`not_inserted_into_field`、`target_changed`、`insertion_point_unknown`、`text_mismatch`、`write_failed`）、貼った先の`target_app_name`・`target_bundle_id`・`target_role`・`insertion_point`・`has_focused_element`、置き換えを試した時点の`current_app_name`・`current_bundle_id`、`pasted_length_utf16`、欄の同じ範囲から読めた`field_text`、元の結果を貼った方法の`paste_outcome`。
- `request_id`はアプリが付ける一意の文字列で、エンジンは応答に同じ値を入れて返す。

## エンジンからアプリへ

```json
{"type": "ready", "asr": "haas-ja-v1.0-q8_0", "formatter": "qwen3.5-0.8b-ft-4bit", "supports_prewarm": true}
{"type": "partial", "session_id": "s-0001", "seq": 0, "text": "えーと パイトーチの"}
{"type": "result", "session_id": "s-0001", "raw_text": "えーと パイトーチのデータローダーで", "text": "PyTorchのDataLoaderで", "format_ok": true, "asr_latency_s": 0.12, "format_latency_s": 0.18, "total_latency_s": 0.31}
{"type": "error", "session_id": "s-0001", "message": "..."}
{"type": "correction_draft", "request_id": "q-0001", "session_id": "s-0007", "suggestions": [{"surface": "Qwen", "readings": ["クイズ"], "in_glossary": false}]}
{"type": "correction_saved", "request_id": "q-0002", "session_id": "s-0007", "record_path": "/…/data/user/corrections.jsonl", "audio_path": "/…/data/user/corrections_audio/20261205T183000-s-0007.wav", "glossary_added": [{"surface": "Qwen", "readings": ["クイズ"]}], "glossary_reloaded": true}
{"type": "error", "request_id": "q-0002", "session_id": "s-0007", "message": "..."}
```

- `ready`：モデルの読み込みとwarm-upを終えた時点で一度だけ送る。アプリはこれを受けるまで録音を受け付けない。`supports_prewarm`が`true`のときだけ、アプリは復帰時に`prewarm`を送る。
- `partial`：区間ごとの認識結果（表示用、任意）。
- `result`：`finish`の後に一度だけ送る。`text`は貼り付ける文。整形に失敗した場合や出力の検査に落ちた場合は、`format_ok`を`false`にし、`text`には`raw_text`を入れる。
- `total_latency_s`：`finish`を受けてから`result`を送るまでの時間。
- `error`：処理を続けられない場合。アプリは`raw_text`があればそれを、無ければ何も貼らずに通知する。訂正の命令への`error`には`request_id`が付く。
- `correction_draft`：`correction_draft`への応答。`suggestions`は辞書に足す語の候補で、無ければ空配列。`in_glossary`は、今読み込んでいる辞書にその表記があれば`true`。
- `correction_saved`：`correction_commit`への応答。`audio_path`は、音声を保存できなかった場合（一時WAVが消えていた等）`null`になる。この場合も記録は保存する。`glossary_reloaded`は、辞書に足した語があり、読み直しに成功した場合だけ`true`。

### 直前の出力の訂正

エンジンは、`result`を送ったセッションのうち最後の1件（直前の発話）について、`session_id`、2回目の認識結果（`raw_text`）、主ASRの1回目の文、補助ASRの仮説、整形に渡した候補語、整形後の文（`text`）、`format_ok`、宛先のアプリ名、`start`で受け取った`screen_text`、区間WAVのパス（`seq`の順）をメモリに保持する。次の`result`を送った時点で置き換える。

- `session_id`が直前の発話と違う、直前の発話が無い、`corrected_text`が空、読みがカタカナでない、などの場合は`error`を返し、何も保存しない。
- 辞書の候補は、直す前（直前の発話の`text`）と直した後を文字単位で比べて作る。置き換え・挿入の箇所ごとに、前後に続く英字の語の文字（`[A-Za-z0-9._+-]`）まで広げた直した後の部分が英字を含む場合だけ候補にする（`Qwem`→`Qwen`は語全体の`Qwen`になる）。読みは、直す前の対応する部分がカタカナだけならそれを1つ入れ、そうでなければ空配列にする。
- 辞書に語を足した後、エンジンは起動時と同じ引数で辞書を読み直し、次の発話から使う。処理中の発話は古い辞書のまま終える。読み直しに失敗した場合は古い辞書のまま動き続け、追記した行は残す。

### 段ごとの所要時間

`result`の`timings`は、段の名前をキー、経過秒を値とする辞書。履歴とベンチマークのE2E出力行にも同じ辞書を記録する。

区間ごとの段には`all_segments.`（録音中に完了した区間を含む、全区間での合計）と、`last_segment.`（`finish`を受けた後に処理が完了した最後の区間の値）が付く。最後の区間が`finish`をまたいだ場合は、その区間で各段にかかった時間を全て含む。全区間が`finish`より前に完了した場合は`last_segment.`のキーを省く。実行されなかった段のキーも省く。

| 区間の段 | 計測する処理 |
| --- | --- |
| `audio_load` | 区間の音声読み込み |
| `asr_first_pass` | 主ASRの1回目の呼び出し |
| `asr_aux` | 補助ASRの呼び出し |
| `asr_parallel` | 主・補助ASRを実行するスレッドの起動準備から、両方の処理が終わるまでの経過時間 |
| `selection_text_merge` | 用語選択に使う主・補助ASRの文の結合 |
| `asr_glossary_selection` | 用語の選択、ヒントの組み立て、読みの近さによる再認識の判定 |
| `asr_second_pass` | ヒントを渡した主ASRの2回目の呼び出し |
| `asr_segment_merge` | `segment-merge`で1回目と2回目の認識結果の差分を結合 |
| `asr_second_pass_check` | `no-farther`で1回目と2回目の用語との一致度を計算 |
| `formatter_selection_text` | 補助仮説がないとき、1回目だけに現れた別名を整形の用語選択へ引き継ぐ処理 |

区間処理後の段には`finalize.`が付く。

| 最終処理の段 | 計測する処理 |
| --- | --- |
| `segment_join` | 区間の文を`seq`順に結合し、整形入力を組み立てる処理 |
| `format_input_prepare` | 整形入力と用語選択用の文に登録済みの別名を反映する処理 |
| `format_glossary_selection` | 整形モデルに渡す用語の選択 |
| `format_model` | 整形モデルの呼び出し（プロンプト作成、生成、整形器内での表記の復元を含む） |
| `format_rules` | ルールベースの整形 |
| `format_confirmed_replacements` | 整形出力への確定置換 |
| `format_output_check` | 整形出力を採用できるかの検査 |

`asr_parallel`には`asr_first_pass`と`asr_aux`の実行時間が重なって含まれる。既存の`asr_latency_s`、`format_latency_s`、`total_latency_s`は従来の計測範囲を保つ。

アイドル後の録音開始時にモデルの読み戻しを実行した場合は、段の名前に`prewarm.`が付く。補助ASRを使う構成では先に両方の重みのファイルを読み（`prewarm.asr_preload`）、続けて二つのASRを並列で1回ずつ動かす。`prewarm.asr_parallel`は両方が終わるまでの時間を示す。整形器は重みをファイルから読み直してから1回動かす（`prewarm.format_model`）。ASRが両方ともspeech.cppの構成では、整形器も同時に別スレッドで読み戻し、最初の整形はその完了を待つ（待ちは`finalize.format_model`に含まれる）。それ以外の構成では、音声の処理が待っている場合に整形器の読み戻しを省く。

## 設定と保存先

- 置き場所：`~/Library/Application Support/voiceIME/`
- 本人用の用語集：この置き場所か、リポジトリの`data/user/`に`glossary.jsonl`を置く。書き方は[記入例](../data/user/glossary.example.jsonl)を参照。
- 履歴：`history.jsonl`（整形前の文、整形後の文、遅延、宛先のアプリ名に加え、`timestamp`（ISO 8601、ローカル時刻のオフセット付き）、`session_id`、`audio_path`（`data/user/`からの相対パス。音声を保存しない、または保存に失敗した場合は`null`）、`asr_primary_first_pass`、`asr_aux`、`candidates`を記録する）。`asr_primary_first_pass`、`asr_aux`、`candidates`は訂正の記録と同じ値を使う。`context_terms`は、`context_text`と直前の発話から優先した語の表記の一覧（画面の文字から選んだ語は含めない。無ければ空配列）。`speculation_format_miss`は、先読みを受けた発話で整形の先読みを使えなかったときの理由（`none`は先読み整形が無かった、それ以外は確定時に違った入力の名前：`raw_text`、`glossary_selection_text`、`formatter_input`、`screen_glossary`（画面と文脈から優先した語）など）。使えた場合と先読みが無かった場合は`null`。`formatter_context`は、整形LLMへ実際に渡した文脈の文（`--formatter-context`の説明を参照。直前の発話と`context_text`の末尾を含む）。渡さなかった場合は`null`。画面の文字は履歴へ保存しない。ファイルの権限は本人だけが読み書きできる`0600`とする。
- 発話の音声：`data/user/utterances_audio/<YYYYmmddTHHMMSS>-<session_id>.wav`。結果を返した発話だけを保存し、区間WAVを`seq`順に1本へつなぐ（16kHz、モノラル、16bit）。ディレクトリの権限は`0700`、ファイルの権限は`0600`。アプリ起動時（`--history`を指定しない場合）の既定の保存先で、`--utterance-audio-dir <DIR>`で変更できる。`--utterance-audio-dir none`を指定すると保存しない。評価スクリプトなどが`--history`を指定して起動する場合は、音声を本人用フォルダへ混ぜないため既定で保存しない。
- 訂正の記録：リポジトリの`data/user/corrections.jsonl`（gitの管理外、権限`0600`）。訂正を確定するたびに1行を書く。項目は`timestamp`（ISO 8601、ローカル時刻のオフセット付き）、`session_id`、`audio_path`（`data/user/`からの相対パス。無ければ`null`）、`asr_primary`（`raw_text`）、`asr_primary_first_pass`、`asr_aux`、`candidates`、`screen_text`、`model_output`（直す前の`text`）、`user_corrected`、`format_ok`、`added_to_glossary`、`app_name`、`formatter`（整形モデルの名前）、`glossary_files`（読み込んでいる辞書ファイルの一覧）、`replacement`（アプリが送った置き換えの結果。無ければ`null`）。
- 訂正の音声：`data/user/corrections_audio/<YYYYmmddTHHMMSS>-<session_id>.wav`。直前の発話の区間WAVを`seq`順に1本へつないだもの（16kHz、モノラル、16bit）。ディレクトリの権限は`0700`。
- 訂正で足した語：`data/user/glossary.jsonl`へ1行ずつ`{"surface": …, "readings": […]}`で追記する。既存の行は書き換えない。
- エンジンの起動：アプリが`uv run --project <リポジトリ> python -m voiceime.engine`を子プロセスとして起動する。

本人用の用語集は1行に1語を書く。`surface`に出したい表記、`readings`に追加したい読みを書く。同じ`surface`が学習用の用語集にあれば、既存の読みとまとめて使う。変更はエンジンの再起動時に読み込む。ただし`correction_commit`で足した語は、その場で読み直して次の発話から使う。

実際の認識文に出る誤表記は、任意の`aliases`に文字列の配列で登録する。完全一致した箇所を整形の前に`surface`へ直す。ひらがなは助詞が続いても一致し、カタカナや英数字の語中では一致しない。同じ別名が複数の表記に登録されている場合は置換を見送る。

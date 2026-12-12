# voiceIME

Mac の中だけで動く、日本語と英語の技術用語が混ざった音声入力です。キーを押しながら話すと、フィラー（「えっと」など）と言い直しを取り除き、用語を正しい表記（例：パイトーチ → PyTorch、クロードコード → Claude Code）にした文が、いま入力しているアプリにそのまま入ります。

- 音声認識から文の整形まで、すべて手元の Mac（Apple Silicon）で動きます。音声を外部のサービスへ送りません。
- 話し終えてから文が入るまでを 1 秒以内にすることを目標にしています（本人の録音で中央値 約0.4〜0.9秒）。
- 本人がふだん使う AI 製品名・深層学習・CV の用語に合わせた辞書を持っています。

## 仕組み

```text
Control+Option を押している間だけ録音
  → 主の音声認識（Haas-ja）＋ 補助の音声認識（Cohere Transcribe 2.0）、どちらも speech.cpp
  → 辞書から候補の用語を選ぶ（読みと英字で照合、最大24語）
  → 整形モデル（Qwen3.5-0.8B を整形用に学習したもの、MLX 4bit）
  → 入力中のアプリへ貼り付け
```

- **メニューバー常駐アプリ**（Swift、`app/`）：録音、無音での区切り、貼り付け先の照合、録音中の表示を担当します。
- **認識エンジン**（Python、`src/voiceime/engine/`）：アプリの子プロセスとして動き、標準入出力の JSON Lines でやり取りします。通信の決まりは [docs/engine-protocol.md](docs/engine-protocol.md) にあります。
- **辞書**：用語の正しい表記と読みの一覧です。音声認識へのヒントと、整形モデルへの候補の両方に使います。
- **画面の文字**：録音を始めた時点で前面のウィンドウを文字認識し、画面に出ている用語を優先して候補にします。

## 使い方

| 操作 | 動き |
| --- | --- |
| Control+Option を押している間 | 録音。離すと認識・整形して貼り付ける |
| 録音中に Esc | 録音を取り消す |
| Control+Option を短く2回 | 直前の結果を直す小窓（Quick Fix）を開く |

**Quick Fix**：直前の結果を小窓で直して Enter を押すと、元の入力欄を直した文に置き換えます。置き換えられない場合はクリップボードに入れます。英字の語に直したときは、その語をユーザー辞書に足せます。足した語は再起動しなくても次の発話から効きます。直した記録と音声は手元の `data/user/` に保存され、今後の学習や評価に使います（git の管理外）。

## 今の性能（2026-12-05、本人の録音）

| 評価 | 用語の正答 | 文字誤り率 |
| --- | ---: | ---: |
| 頻用36語を含む台本 40発話 | 37/45 | 7.6% |
| 以前からの台本 144発話 | 129/175 | 2.4〜8.0% |

残っている主な誤りは、音声認識が用語を漢字や別の語に書いてしまうこと（ヨロ → 夜、ダイノ → 大の）と、一般語との区別（ディータ → データ）です。詳しくは [現状報告](docs/experiments/2026-12-05-status-report.md) にあります。

## 動かすには

今の作りは作者の Mac の配置に合わせてあり、そのままでは他の環境で動きません。必要なものは次のとおりです。

- Apple Silicon の Mac（macOS 14 以降）、Xcode Command Line Tools、[uv](https://docs.astral.sh/uv/)
- Python の依存：`uv sync`
- 主の音声認識：[speech.cpp](https://github.com/nyosegawa/speech.cpp)（commit 8d18924）をビルドして `models/asr/speech.cpp/` に置き、[Haas-ja-v1.0 の GGUF](https://huggingface.co/sakasegawa/Haas-ja-v1.0-GGUF)（Q8_0）を `models/asr/haas-ja-v1.0-gguf/` に置きます。実行ファイルのパスは `src/voiceime/asr/speechcpp_backend.py` に書かれています。
- 補助の音声認識：speech.cpp 0.17.0 のリリース版（`speech-0.17.0-macos-arm64-metal.zip`）を `models/asr/speech.cpp-0.17/` に展開し、[Cohere Transcribe 2.0 の GGUF](https://huggingface.co/sakasegawa/cohere-transcribe-2.0-GGUF)（Q8_0、2.3GB）を `models/asr/cohere-transcribe-2.0-gguf/` に置きます（`speech pull cohere-transcribe-2.0` で取得できます）。
- 整形モデル：`models/formatter/f1011-w33/mlx-4bit`。**学習済みの重みはリポジトリに含めていません。** 学習の手順は `train/formatter/` と `docs/experiments/` にあります。
- 辞書：`data/text/glossary.jsonl` は学習データの生成で作るもので、リポジトリには含めていません。`data/text/glossary-cv.jsonl`（深層学習・CV）、`data/text/glossary-frequent.jsonl`（頻用36語）、`data/text/glossary-models.jsonl`（よく口にするモデル名）は含まれています。

アプリのビルド、必要な macOS の権限（マイク、アクセシビリティ、入力監視、画面収録）、操作の詳細は [app/README.md](app/README.md) にあります。署名を保ってビルドするには次を実行します。

```bash
VOICEIME_SIGN_IDENTITY="Apple Development" ./app/scripts/build-app.sh
open app/build/VoiceIME.app
```

エンジン単体の試験：

```bash
PYTHONPATH=src .venv/bin/python -m pytest tests -q
swift test --package-path app
```

## リポジトリの構成

| 場所 | 中身 |
| --- | --- |
| `app/` | macOS のメニューバー常駐アプリ（Swift） |
| `src/voiceime/` | 認識エンジン、音声認識の呼び出し、辞書と候補選び、整形、評価の指標 |
| `train/`、`datagen/` | 整形モデルの学習、学習データと合成音声の生成 |
| `runs/` | 実験ごとのスクリプトと集計（本人の録音の認識結果は含めない） |
| `docs/` | 計画（`PLAN.md`）、作業状況（`STATUS.md`）、実験の記録（`experiments/`）、設計、UI の試作 |
| `tests/` | エンジンと評価の試験 |
| `data/`、`models/` | 録音、辞書、学習データ、モデルの重み（大半は git の管理外） |

## 開発の記録

- 計画と評価の決まり：[docs/PLAN.md](docs/PLAN.md)
- 作業の現状と次にやること：[docs/STATUS.md](docs/STATUS.md)
- 各実験の仮説・条件・結果：[docs/experiments/](docs/experiments/)

# voiceIME

技術用語が混ざった日本語を話すと、整った文が入力中のアプリへ貼り付けられる、Mac用の音声入力です。音声認識から文の整形まで手元のMacだけで動き、音声を外部へ送りません。

個人の研究開発で、作者のMacの配置に合わせてあります。学習済みの整形モデルを公開していないため、そのままでは他の環境で動きません。成績と残る課題は[現在の状態](docs/STATUS.md)にあります。

> 話した言葉の例：えーと、パイトーチのデータローダーで、いや、データセットクラスで読み込みます
>
> 入力される文：PyTorchのDatasetクラスで読み込みます。

## 主な機能

- 「えーと」などのフィラーと、言い直す前の言葉を取り除く。
- 辞書と画面に出ている文字を手がかりに、用語を正しい表記で書く（パイトーチ → PyTorch）。
- 直前の結果をその場で直し、直した語を辞書に登録する（Quick Fix）。

2つの音声認識で聞き取り、辞書から選んだ用語の候補を添えて、小さな言語モデルで文を整えます。

```mermaid
flowchart LR
    rec["録音"] --> haas1["主の音声認識<br/>Haas-ja v1.0"] & cohere["補助の音声認識<br/>Cohere Transcribe 2.0"]
    haas1 & cohere --> select["用語の候補を選ぶ"]
    dict[("用語の辞書")] & ocr["画面の文字認識"] --> select
    select --> haas2["候補をヒントに<br/>もう一度認識する"]
    haas2 & cohere & select --> format["文を整える<br/>追加学習したQwen3.5-0.8B"]
    format --> paste["アプリへ貼り付け"]
```

## 使い方

| 操作 | 動き |
| --- | --- |
| Control + Optionを押している間 | 録音する。離すと、整えた文を貼り付ける |
| 録音中にEsc | 録音を取り消す |
| Control + Optionを短く2回 | 直前の結果を直す小窓（Quick Fix）を開く |

## セットアップ

Apple SiliconのMac（macOS 14以降）、Xcode Command Line Tools、[uv](https://docs.astral.sh/uv/)が必要です。

1. `uv sync`でPythonの依存を入れます。
2. [仕様書の5.1節](docs/SPEC.md)の手順でspeech.cppをビルドします。ビルドしない場合は、[配布版](https://github.com/nyosegawa/speech.cpp)の`speech-0.17.0-macos-arm64-metal.zip`を`models/asr/speech.cpp-0.17/`に展開します。
3. 音声認識の重みを置きます。[Haas-ja-v1.0](https://huggingface.co/sakasegawa/Haas-ja-v1.0-GGUF)は`models/asr/haas-ja-v1.0-gguf/`、[Cohere Transcribe 2.0](https://huggingface.co/sakasegawa/cohere-transcribe-2.0-GGUF)は`models/asr/cohere-transcribe-2.0-gguf/`です（どちらもQ8_0）。
4. 整形モデルの重みを`models/formatter/f1013-w33/mlx-4bit`に置きます。作り方は[仕様書の5.3節](docs/SPEC.md)にあります。
5. アプリをビルドして起動します。署名と、macOSの権限の設定は[app/README.md](app/README.md)にあります。

```bash
VOICEIME_SIGN_IDENTITY="Apple Development" ./app/scripts/build-app.sh
open app/build/VoiceIME.app
```

## 開発と検証

```bash
PYTHONPATH=src .venv/bin/python -m pytest tests -q   # 認識エンジンとスクリプト
swift test --package-path app                        # アプリ
```

## フォルダ構成

| 場所 | 中身 |
| --- | --- |
| `app/` | メニューバーのアプリ（Swift） |
| `src/voiceime/` | 認識エンジン、辞書と候補選び、整形、評価の指標（Python） |
| `train/`、`datagen/` | 整形モデルの学習、学習データの生成 |
| `scripts/`、`tests/` | 評価などのスクリプト、テスト |
| `tools/` | speech.cppのパッチ、macOS標準の音声認識との比較用コマンド |
| `docs/` | 文書と実験の一覧 |
| `data/`、`models/` | 録音、辞書、モデルの重み（大半はGitの管理外） |

## 文書

- [仕様書](docs/SPEC.md)：目標、評価の決まり、設計、再現の手順
- [現在の状態](docs/STATUS.md)：成績、残る誤り、次の一手
- [実験の一覧](docs/results.csv)：条件、数値、採否
- [通信の決まり](docs/engine-protocol.md)：アプリと認識エンジンのやり取り

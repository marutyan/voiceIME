# voiceIME

技術用語が混ざった日本語を話すと、整った文がそのまま入力される、Mac用の音声入力です。音声認識から文の整形まで手元のMacだけで動き、音声を外部へ送りません。

> 話した言葉の例：えーと、パイトーチのデータローダーで、いや、データセットクラスで読み込みます
>
> 入力される文：PyTorchのDatasetクラスで読み込みます。

- 「えーと」などのフィラーと、言い直す前の言葉を取り除きます。
- 用語を正しい表記で書きます（パイトーチ → PyTorch、クロードコード → Claude Code）。
- 話し終えてから文が出るまでの時間は、中央値で0.54秒です。

個人の研究開発として作っています。作者のMacの配置に合わせてあり、学習済みの整形モデルも公開していないため、そのままでは他の環境で動きません。

## 仕組み

2つの音声認識で聞き取り、辞書から選んだ用語の候補を添えて、小さな言語モデルで文を整えます。

```mermaid
flowchart TB
    rec["録音<br/>Control + Option を押している間"]
    ocr["画面の文字認識"]
    dict[("用語の辞書")]
    haas1["主の音声認識<br/>Haas-ja v1.0"]
    cohere["補助の音声認識<br/>Cohere Transcribe 2.0"]
    select["用語の候補を選ぶ"]
    haas2["もう一度認識する<br/>候補がヒント"]
    format["文を整える<br/>追加学習したQwen3.5-0.8B"]
    paste["入力中のアプリへ貼り付け"]

    rec --> haas1 & cohere
    haas1 & cohere --> select
    dict & ocr --> select
    select --> haas2
    haas2 -->|認識文| format
    cohere -->|認識文| format
    select -->|候補 最大12語| format
    format --> paste

    classDef app fill:#ffe8cc,stroke:#d9822b,color:#222
    classDef engine fill:#dbeafe,stroke:#3b82f6,color:#222
    classDef data fill:#e7f5e9,stroke:#3a9a4b,color:#222
    class rec,ocr,paste app
    class haas1,cohere,select,haas2,format engine
    class dict data
```

橙はメニューバーのアプリ（Swift）、青は認識エンジン（Python）、緑はデータです。

## 技術構成

| 部分 | 使っている技術 | 役割 |
| --- | --- | --- |
| アプリ | Swift 6、macOSのVision | 録音、画面の文字の読み取り、貼り付け |
| アプリとエンジンの通信 | 標準入出力のJSON Lines | [通信の決まり](docs/engine-protocol.md) |
| 主の音声認識 | [Haas-ja-v1.0](https://huggingface.co/sakasegawa/Haas-ja-v1.0-GGUF)（Q8_0） | 用語のヒントを付けて2回認識する |
| 補助の音声認識 | [Cohere Transcribe 2.0](https://huggingface.co/sakasegawa/cohere-transcribe-2.0-GGUF)（Q8_0） | 用語選びと整形に、別の聞き取り結果を渡す |
| 音声認識の実行 | [speech.cpp](https://github.com/nyosegawa/speech.cpp) v0.17.0と独自の[パッチ](tools/speech-cpp-patches/) | 2つの認識をMetalで動かす |
| 整形 | Qwen3.5-0.8Bを追加学習したモデル、MLX（4bit） | フィラーと言い直しを除き、表記を整える |

## 性能

M3 Pro（メモリ18GB）で、作者の録音184発話を測った値です（2026-12-23）。

| 指標 | 結果 | 目標 |
| --- | ---: | ---: |
| 整形後の文字誤り率 | 4.76% | 5%以下 |
| 用語の正答率（既定の辞書だけ） | 78.6%（173/220） | 95%以上 |
| 話し終えてから文が出るまで（中央値） | 0.54秒 | 0.6秒以下 |
| 同（90パーセンタイル） | 0.82秒 | 1.0秒以下 |

用語の正答率は目標に届いていません。辞書に無い用語は、登録すると正しく出やすくなります（ある32発話では、42語中の正答が28語から42語に増えました）。

## 使い方

| 操作 | 動き |
| --- | --- |
| Control + Optionを押している間 | 録音する。離すと、整えた文を貼り付ける |
| 録音中にEsc | 録音を取り消す |
| Control + Optionを短く2回 | 直前の結果を直す小窓（Quick Fix）を開く |

Quick Fixで英字の語に直すと、その語を辞書に登録でき、次の発話から使われます。直した記録と音声は手元の`data/user/`にだけ保存します。

<details>
<summary>動かすために必要なもの</summary>

- Apple SiliconのMac（macOS 14以降）、Xcode Command Line Tools、[uv](https://docs.astral.sh/uv/)
- Pythonの依存：`uv sync`で入れます。
- speech.cpp：[仕様書の5.1節](docs/SPEC.md)の手順で、パッチを当ててビルドします。ビルドしない場合は、配布版の`speech-0.17.0-macos-arm64-metal.zip`を`models/asr/speech.cpp-0.17/`に展開します。
- 音声認識の重み：Haas-ja-v1.0を`models/asr/haas-ja-v1.0-gguf/`に、Cohere Transcribe 2.0を`models/asr/cohere-transcribe-2.0-gguf/`に置きます。
- 整形モデルの重み：`models/formatter/f1013-w33/mlx-4bit`に置きます。リポジトリには含めていません。作り方は[仕様書の5.3節](docs/SPEC.md)にあります。
- 辞書：`data/text/glossary.jsonl`はリポジトリに含めていません。深層学習・CV、頻用語、モデル名の辞書は`data/text/`に含めています。

アプリは次のコマンドでビルドして起動します。

```bash
VOICEIME_SIGN_IDENTITY="Apple Development" ./app/scripts/build-app.sh
open app/build/VoiceIME.app
```

macOSの権限の設定は[app/README.md](app/README.md)にあります。

テストは次のコマンドで実行します。

```bash
PYTHONPATH=src .venv/bin/python -m pytest tests -q
swift test --package-path app
```

</details>

## リポジトリの構成

| 場所 | 中身 |
| --- | --- |
| `app/` | メニューバーのアプリ |
| `src/voiceime/` | 認識エンジン、辞書と候補選び、整形、評価の指標 |
| `train/`、`datagen/` | 整形モデルの学習、学習データの生成 |
| `scripts/`、`tests/` | 評価などのスクリプト、テスト |
| `docs/` | 文書と実験の一覧 |
| `data/`、`models/` | 録音、辞書、モデルの重み（大半はGitの管理外） |

## 文書

- [仕様書](docs/SPEC.md)：目標、評価の決まり、設計
- [現在の状態](docs/STATUS.md)：成績、残る誤り、次の一手
- [実験の一覧](docs/results.csv)：条件、数値、採否

# voiceIME 作業状況（引き継ぎ用の唯一のファイル）

このファイルを最初に読む。作業を進めたら、その都度ここを書き換える（担当、状態、次の一手）。詳しい経緯は`docs/PROGRESS.md`、計画と評価の決まりは`docs/PLAN.md`、各実験は`docs/experiments/`にある。

最終更新：2026-11-21 16:20（PM）

## 目的

MacBook（M3 Pro、18GB）の手元だけで動く、Aqua Voiceのような音声入力を作る。押して話すと、フィラー除去と言い直しの処理を済ませ、技術用語を正しい英字表記（例：ハンガリアンマッチング→Hungarian Matching）にした文が、入力中のアプリに入る。無料で、話し終えてから1秒以内に文が入ることを目指す。

## 現在の構成（採用中）

| 部分 | 採用しているもの | 置き場所 |
| --- | --- | --- |
| ASR | Haas-ja-v1.0 Q8_0（speech.cpp、Metal）＋用語ヒントのtwo-pass | `src/voiceime/asr/`、`models/asr/` |
| 整形LLM | Qwen3.5-0.8B 第2弾（全パラメータ、MLX 4bit） | `models/formatter/sft2-qwen3.5-0.8b-full/mlx-4bit` |
| エンジン | 区間ごとの認識、用語集の3段の使い分け、出力の検査、履歴 | `src/voiceime/engine/`（引数なしで上の既定を使う） |
| アプリ | メニューバー常駐、fnキーで録音、無音で区切る、宛先照合つき貼り付け | `app/`（`app/scripts/build-app.sh`） |
| 評価 | CER、用語の正答率、フィラー残存、言い直し、無変更の保持、遅延 | `src/voiceime/eval/`、定義は`docs/PLAN.md` |

## 現在の成績（本人の読み上げ50件、Haas＋整形）

- 文字誤り率 7.3%（整形なし31.0%）、用語の正答率 83.6%、フィラー残存 0.0%、話し終えてから文が出るまで中央値 約0.45秒。
- 弱点：用語集（1,458語）に無い語を崩す、または音の近い無関係な用語に置き換える（ハンガリアマッチング→HellaSwag）。自由発話の50件中2件で生成が崩れる（句読点や語句の繰り返し）。

## 進行中と次にやること（上から優先）

| # | 作業 | 担当 | 状態 |
| --- | --- | --- | --- |
| 1 | 生成の崩れの検出と打ち切り（出力の検査の強化） | Codex | 完了（mainへ統合。自由発話50件で崩れ2件を打ち切り、誤検出なし） |
| 2 | A：用語集を3〜5万語へ増やす（教師LLMで研究手法名、ライブラリ名、製品名などの英字表記とカタカナ読みを作る）。出力は`data/text/glossary-v2.jsonl`と音の近い語の一覧 | Opus `glossary2`（facultyのH100） | 実行中 |
| 3 | B：Aの用語を広く含む学習データを作り、音の近い無関係な語を混ぜて第3弾を学習（2 epoch） | 未割り当て | 承認済み。下の3a〜3dでベースを決めてから行う |
| 3a | ベースの比較：Gemma 4 E2B（LoRA）を第2弾と同じデータで学習 | Codex（worktree `voiceIME-wt/gemma2`、faculty） | 実行中。評価はPMが手元で行う |
| 3b | ベースの比較：Qwen3-ASR-0.6Bを「音声→整形済みの文」の1段に学習 | Codex（worktree `voiceIME-wt/qwenasr1`、faculty） | 実行中。評価はPMが手元で行う |
| 3c | 整形の高速化：入力を下書きにする投機的デコーディング（prompt lookup） | 実装：Codex（worktree `voiceIME-wt/spec-decode`、commit c9740e4）。実機計測：Opus `metal-spec` | 実装済み、実機で計測中（mainへは計測後に統合） |
| 3d | 評価：用語集に無い語（見えない用語）の正答率（`--exclude-terms`、`--unseen-terms`、`data/eval/`） | Antigravity | 完了（mainへ統合） |
| 3e | 今の構成の見えない用語の正答率（基準値）と、ASR単体での比較 | Opus `metal-eval` | 完了（`docs/experiments/2026-11-21-unseen-terms-baseline.md`、`runs/base-compare/`）。見えない用語は本人の録音で90%→70%、valで86.6%→69.3%。ただし一覧の語はすべて整形LLMの学習データにある語で、本当に新しい語は未測定（PMの判断待ち） |
| 4 | C：話し始めに前面ウィンドウを文字認識し、画面の語をASRのヒントと整形の参考に使う（`screen_text`） | Antigravity（アプリ）、Codex（エンジン） | 完了（mainへ統合。実機の画面収録での速さと精度は本人の試用時に確認） |
| 5 | アプリを手元で動かし、本人に権限（マイク、アクセシビリティ、入力監視）を付けてもらって試す | 本人（手順はPMが提示済み） | `app/build/VoiceIME.app`をビルド済み。本人は今話せないため後回し |
| 6 | 本人による`data/dev-user/review.md`の確認（自由発話50件の正解と、本人用の用語の追加） | 本人 | 待ち |

AとBの評価：評価用データ（`data/tts/test-synth`、`data/dev-user`）と評価方法は変えない。第2弾と同じ条件で比べ、学習に出さない用語（held-out）の正答率も出す。

## 計算資源の規則

- **GPUサーバ `ssh faculty`（H100 96GB×4）を優先して使う。** 使う直前に毎回`nvidia-smi`で各GPUの使用者と空きを確かめ、`CUDA_VISIBLE_DEVICES`を明示する。他人のプロセスが載ったGPUは空きがあっても使わず、他人のプロセスを止めない。2026-11-21 08:00時点ではGPU0に他のプロセス、GPU1〜3が空き。空いているGPUは3枚まで使ってよい（2026-11-21 本人の許可）。自分たちの処理どうしを同じGPUに相乗りさせるのは、互いに遅くならない場合だけ許可されている（メモリと使用率を見て判断する）。
- facultyが使えない場合だけColabを使う。Colabは`colab` Skill（`~/.claude/skills/colab/SKILL.md`）に従い、すべての呼び出しに時間上限を付け、終わったら必ず止めて`colab sessions`で確かめる。2026-11-21までの使用は約76 CU、残高は約470 CU。
- 手元のMacの空きディスクは約130GB。

## 決まっていること

- 用語の表記：製品名、ライブラリ名、略語、手法の固有名は英字。「データ」「モデル」など普通カタカナで書く外来語はカタカナ。数字は算用数字。話し言葉の縮約（〜してる）はそのまま。
- 教師LLMはColabやfacultyで動かすオープンウェイトのモデル（今まではGemma 4 26B-A4B、Apache 2.0）。有料APIやサブスクリプションのLLMの出力は学習に使わない。PLaMoはライセンス上、教師に使わない。
- `dev-user`（本人の録音）は選択と比較にだけ使い、学習には使わない。`test-synth`は最終比較だけに使う。
- push、プルリクエストの作成、mergeは本人の許可を得てから行う。

## 担当への渡し方の注意

- 担当の振り分け（2026-11-21 本人の指示）：facultyやColabでの学習、Metalの要らない実装はCodex。手元のMacのMetal（MLX）が要る作業（MLXでの推論、評価、速さの測定、MLXへの変換）はClaudeの補助Agent（Opus）。Codex（`codex exec`のsandbox）とAntigravity（`--sandbox`）はMetalを使えない。

- 担当が裏の処理を待っている間は、SendMessageの指示が届かない。急ぐ作業は別の担当へ渡す。
- Colab CLIの`exec`は接続の段階で固まることがある（`~/.claude/projects/-Users-marutyan-PrivateDev-voiceIME/memory/colab-cli-exec-hangs.md`）。

## ベースの判断（2026-11-21）

- 量子化（3bit以下）は速さの伸びが小さく、用語の精度が落ちやすい。MoEは重み全体が18GBのMacに載らないため採らない。
- 比べる構成：(1) Haas＋Qwen3.5-0.8B（第2弾、基準）、(2) Haas＋Gemma 4 E2B（第2弾と同じデータ）＋入力を下書きにする投機的デコーディング、(3) Qwen3-ASR-0.6Bの1段（音声→整形済みの文）。指標は本人の読み上げ50件でのCER、用語の正答率、見えない用語の正答率、遅延。

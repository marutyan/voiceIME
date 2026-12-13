# voiceIME 推論ランタイム・高速化仕様書

2026-12-14 策定。Apple Silicon（M3 Pro）上で、精度を一切損なわずに音声入力の終了から文字入力までの遅延を最小化するための推論ランタイム構成と高速化仕様を定める。

---

## 1. 目的と目標

- **精度要件（絶対条件）**：現行既定（Haas-ja-v1.0 Q8_0 + Cohere Transcribe 2.0 Q8_0 + F1013-w33 MLX 4bit）に対し、本人録音 `real1-4`・訂正音声 `corrections`・一般会話 `general` のすべてで CER・用語正答数・完全一致数を維持または改善すること。出力を変える最適化は全411発話で検証し、等価な最適化は 411/411 完全一致を確認すること。
- **遅延目標**：話し終えてから貼り付けまでのエンジン処理時間を、本人録音で中央値 **0.6秒以内**・p90 **1.0秒以内** に収める。
- **ハードウェア前提と理論限界（M3 Pro、メモリ帯域 約 150 GB/s）**：
  - Cohere Transcribe 2.0 Q8_0（2.29 GB）と F1013-w33 MLX 4bit（約 0.50 GB）は Metal GPU 上の自己回帰デコードにおいてメモリ帯域律速となる。
  - 単体での実行時間の下限は、モデル重み読込と自己回帰ステップ数で決まる。そのため、プロセスの統合・キャッシュ・並列化・投機検証によって「計算と待機の重複」と「不要な再計算」を排除する設計を採る。

---

## 2. 全体アーキテクチャ

```text
音声入力（float32, 16kHz mono）
  │
  ├─[子スレッド]─▶ Haas-ja-v1.0 Q8_0（libspeech.dylib C API、Metal）
  │                  ├─ 1回目（ヒントなし）
  │                  └─ 先行2回目（1回目文のヒント、Encoder出力キャッシュ再利用・CPU実行）
  │
  └─[主スレッド]─▶ Cohere Transcribe 2.0 Q8_0（libspeech.dylib C API、Metal）
                     ├─ Encoder（Metal）
                     └─ Decoder（Encoder完了直後にコールバックでHaas 1回目文を受け取り、K=6 投機検証）
  │
  ▼ 両スレッド完了後、ヒント不一致時（約27%）のみ Haas 2回目を再実行（キャッシュ済のため ~8ms）
  │
  ▼ segment-merge → 用語選択（最大12語）→ F1013-w33（MLX 4bit、KVプレフィックスキャッシュ）
  │
  ▼ 整形文出力
```

### 2.1 インプロセス C API ランタイム（`SpeechCppDirectTranscriber`）
- 実装：`src/voiceime/asr/speechcpp_backend.py`、`src/voiceime/asr/systems.py`
- 仕様：
  - カスタムビルドした `models/runtime/speech.cpp/build/libspeech.dylib`（`speech.h` API v4.6 互換＋拡張）が存在する場合、`ctypes` 経由で同一プロセス内にモデルを読み込む。
  - 音声データは `np.ascontiguousarray(audio, dtype=np.float32)` の先頭ポインタを `speech_request_set_audio` へ直接渡し、従来の `speech worker` サブプロセス方式にあった int16 量子化・base64 変換・JSON Lines シリアライズ・パイプ I/O を完全に排除する。
  - 未ビルド環境では従来の `SpeechCppWorkerTranscriber`（`models/asr/speech.cpp-0.17/speech`）へ自動フォールバックする。
- スレッド安全性：`speech_model*` は Haas 用と Cohere 用で独立しているため、`libspeech.dylib` 内の別スレッドから安全に同時呼び出しできる。終了時は `close()` で `speech_model_free` を呼び出し、Metal リソースを解放する。

---

## 3. 採用した高速化仕様

### 3.1 Haas `speech.cpp 0.17.0` 統一
- 対象：`src/voiceime/asr/systems.py`
- 仕様：Haas-ja-v1.0（`speechcpp` backend）も `0.11.0` から `0.17.0` 系ランタイムへ統一する。`GLOSSARY_BACKENDS` と `asr_hint_format`（`surface-reading`）の契約は維持する。
- 効果：1回目認識が平均 126.2ms → 107.8ms へ短縮、`keywords` ヒント付き認識を含め出力完全一致を確認。

### 3.2 Haas 2回目の先行並列実行（`src/voiceime/engine/__init__.py`）
- 仕様：
  1. `_run_with_aux` の子スレッドで Haas 1回目を実行した後、Cohere の完了を待たずに `first_pass.text` と `screen_glossary` のみから2回目用ヒント `spec_hints` を選択する。
  2. `spec_hints` が空でなければ、そのまま子スレッド内で Haas 2回目を先行実行する。
  3. Cohere 完了後、`transcribe_two_pass` が `first_pass.text + aux_text` から最終ヒント `hints` を計算し、`hints == spec_hints`（全発話の約 73%）であれば先行結果をそのまま再利用する。不一致（約 27%）の場合のみ最終ヒントで再実行する。
- 効果：出力は 411/411 完全一致。ヒント一致時の待機時間を削減。

### 3.3 Haas 2回目 Encoder 出力キャッシュ（`FastConformerEngine`）
- 実装：`tools/speech-cpp-patches/0001-haas-encoder-cache-and-cohere-speculative.patch`（`src/engines/fastconformer-engine.cpp`）
- 仕様：
  - `FastConformerEngine` インスタンスに直近1発話の `(samples, has_streaming, chunk_frames, prompt_id, projected)` を保持する。
  - 2回目認識（`keywords` 指定）の呼び出し時、入力波形とストリーミング設定が完全一致すれば、特徴抽出（`features`）と Conformer Encoder（`encode`）を丸ごと省略し、キャッシュ済み `projected` を直接 `with_keywords()`（CPU 実行）へ渡す。
- 効果：Haas 2回目単体が平均 47.2ms → 4.1ms（E2E 計測の `asr_second_pass` は 83.5ms → 7.9〜9.2ms、約 -90%）に短縮。2回目の Metal GPU 使用がゼロになるため Cohere との GPU 競合も解消する。

### 3.4 Cohere Transcribe 2.0 への Haas 非同期ドラフト投機デコード
- 実装：`tools/speech-cpp-patches/0001-haas-encoder-cache-and-cohere-speculative.patch`、`src/voiceime/asr/speechcpp_backend.py`
- 仕様：
  1. `speech.h` に `speech_request_set_draft_callback` を追加し、Cohere の `Recognizer::recognize` が **Encoder 完了直後・Decoder 開始直前** にコールバックを呼び出す。
  2. Python 側の `SpeechCppDirectTranscriber.transcribe_with_draft` は `engine/__init__.py` の既存 `draft_provider`（Haas 1回目完了後に文を返す）をコールバックへ接続する。Haas 1回目（中央値約 80ms）は Cohere Encoder（約 130〜330ms）より先に完了するため、Encoder 中に並列生成された Haas の出力を待機なしで Decoder へ供給できる。
  3. `cohere_transcribe::Words::encode` で Haas の日本語文を Cohere の BPE トークン列へ変換し、`Decoder::generate` で先読み幅 `K = 6`（検証バッチ `rows = 7`）の投機検証を行う。
  4. 生成済み末尾の 2-gram / 1-gram 一致をカーソル近傍から探索して `K` トークンを提案し、一致したトークン列＋ボーナス 1 トークンを採用する。Cohere Decoder は標準 Self-Attention KV キャッシュ（`ggml_set_rows`）を持つため、不一致位置以降の KV キャッシュは次回ステップで自動上書きされ、巻き戻しコストはゼロとなる。
- 安全性・等価性：全ステップで greedy 選択（`std::max_element`）の結果と一致するか確認するため、出力は非投機実行と数学的に 100% 同一（全411発話で 411/411 完全一致を確認）。
- 注意：`ctypes` コールバックの戻り値型は `ctypes.c_void_p` とし、`ctypes.create_string_buffer` を呼び出し完了まで保持することでメモリリークおよび警告を防ぐ。

### 3.5 Cohere Encoder アロケータ再利用
- 実装：`src/families/cohere-transcribe/recognizer.h` / `recognizer.cpp`
- 仕様：`Recognizer` メンバに `encoder_allocator_` を保持し、発話ごとの `ggml_gallocr_new` 再生成を省略する。

### 3.6 整形候補用語上限の最適化（`DEFAULT_FORMATTER_MAX_GLOSSARY = 12`）
- 対象：`src/voiceime/engine/__main__.py`
- 仕様：整形モデル `f1013-w33` へ渡す候補用語数の既定上限を 24 語から 12 語へ絞る。
- 効果：`real1-4` の用語正答数（171/220）を維持したまま、全集合で CER が微改善（`real1-4` 4.91% → 4.81%、`corrections` 9.14% → 9.03%、`general` 2.19% → 2.08%）し、整形時間を平均 232.4ms → 212.6ms へ短縮した。

### 3.7 整形モデルのランタイム選定（MLX 4bit + プレフィックス KV キャッシュ維持）
- 対象：`src/voiceime/formatter/engine.py`
- 仕様：共通指示文＋見出し（約 245 token）のキャッシュを使い回す `MlxFormatter(..., use_prefix_cache=True)` を維持する。

---

## 4. 検証で見送った施策（根拠）

| 施策 | 見送り理由と実測値 |
| --- | --- |
| Haas 2回目認識の省略（`--asr-hint-mode none`） | 精度大幅悪化：`real1-4` CER 4.91% → 6.86%、用語正答 171 → 160/220、`corrections` 一致 24 → 14。 |
| 整形モデルの `llama.cpp`（GGUF Q4_K_M / Q4_0）移行 | 実遅延が悪化：20発話実測で MLX 4bit mean 169.0ms（p50 121.5ms）に対し `llama.cpp Q4_K_M` は mean 274.8ms（p50 212.4ms）、一致 14/20（`tg32` が MLX ~180 t/s に対し 141.9 t/s）。 |
| Cohere Decoder の GPU `ggml_argmax` 化 | 実遅延が悪化：`real1` 15発話で 396.5ms → 416.3ms（+19.8ms）。CPU 側 `std::max_element` の方が高速。 |
| Cohere Encoder Self-Attention の `ggml_flash_attn_ext` 化 | `ggml 0.27.0` の Metal バックエンドが F32 K/V・マスクなしの `FLASH_ATTN_EXT` に未対応で実行時エラー。 |
| 整形候補用語上限の 8 語化（`--formatter-max-glossary 8`） | 遅延短縮が 7.1ms と小さい一方、`corrections` CER が 9.03% → 9.33%、`real1-4` CER が 4.81% → 4.92% へわずかに悪化したため 12 語を維持。 |
| Cohere `transcript_mode="clean"` | `dev-user4` 20発話で 195.9ms → 193.3ms（差 2.6ms）とほぼ同速で、出力が 15/20 しか一致せず。 |
| `speech.cpp` `--threads` 配分変更 | `def/def` 443.8ms、`2/4` 442.1ms、`4/6` 440.6ms と Metal GPU 主体のため差なし。 |
| `MlxFormatter` の毎トークン正規表現・反復検査の省略 | 40発話で平均 2.88ms しか差がなく、異常出力打ち切りの安全性を優先して維持。 |

---

## 5. カスタムランタイムのビルドと再現手順

```bash
# 1. speech.cpp v0.17.0 を取得してパッチ適用
git clone --depth 1 --branch v0.17.0 https://github.com/nyosegawa/speech.cpp.git models/runtime/speech.cpp
git -C models/runtime/speech.cpp submodule update --init --depth 1
git -C models/runtime/speech.cpp apply ../../tools/speech-cpp-patches/0001-haas-encoder-cache-and-cohere-speculative.patch

# 2. Metal Release ビルド（libspeech.dylib と speech CLI）
cmake -S models/runtime/speech.cpp -B models/runtime/speech.cpp/build -DCMAKE_BUILD_TYPE=Release
cmake --build models/runtime/speech.cpp/build --target speech speech-cli -j 8
```

---

## 6. 評価プロトコルと実測推移

### 計測手順
- Metal GPU 競合による遅延の歪みを防ぐため、ベンチマークは必ず単一プロセス直列で実行する。
- コマンド：`PYTHONPATH=src .venv/bin/python runs/asr-kanaria-cohere/replay_corrections.py --label <ラベル>`
- 集計：`PYTHONPATH=src .venv/bin/python runs/asr-kanaria-cohere/summarize_e2e.py <ラベル...>`

### 各段階の実測推移（全411発話：本人録音 `real1-4` 184 + 訂正 `corrections` 77 + 一般会話 `general` 150）

| 構成 | `real1-4` CER / 用語 / 一致 / 遅延 p50(p90) | `corrections` 遅延 p50(p90) | `general` 遅延 p50(p90) | 全411発話 `total` mean / p50 / p90 |
| --- | --- | --- | --- | ---: |
| `opt-base`（最適化前） | 4.91% / 171/220 / 106 / 0.76s (1.11s) | 0.58s (1.40s) | 0.47s (0.53s) | 641.4 / 514.0 / 1061.9ms |
| `opt-stage1`（段階1） | **4.81%** / **171/220** / **108** / 0.68s (1.06s) | 0.55s (1.29s) | 0.42s (0.49s) | 596.3 / 474.0 / 1016.0ms |
| `opt-stage2a`（段階2A） | **4.81%** / **171/220** / **108** / 0.60s (0.90s) | 0.47s (1.17s) | 0.39s (0.45s) | 527.7 / 427.5 / 861.9ms |
| **`opt-stage2b`（最終）** | **4.81%** / **171/220** / **108** / **0.55s (0.83s)** | **0.44s (1.04s)** | **0.36s (0.41s)** | **485.9 / 396.8 / 786.5ms** |

- `opt-stage1`、`opt-stage2a`、`opt-stage2b` の出力は **全411発話で完全に一致**。
- 最適化前から最終構成まで、全体平均 **-155.5ms（-24.2%）**、中央値 **-117.2ms（-22.8%）**、p90 **-275.4ms（-25.9%）** を達成した。

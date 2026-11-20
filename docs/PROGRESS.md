# 進捗

| 日付 | 作業 | 状態 | 担当 | メモ |
| --- | --- | --- | --- | --- |
| 2026-11-20 | 計画とPython環境の作成 | 完了 | PM | `docs/PLAN.md` |
| 2026-11-20 | 評価指標モジュール（`src/voiceime/eval/`） | 完了 | Codex | mainへ統合 |
| 2026-11-20 | macOS標準ASRと録音のSwiftコマンド（`tools/apple-speech/`） | 完了 | Antigravity、修正はOpus | DictationTranscriberの空出力を修正、mainへ統合 |
| 2026-11-20 | 用語集と文章データの生成（教師LLM、Colab） | 実行中 | Opus `textgen` | 上限60 CU |
| 2026-11-20 | 合成音声の読み上げ基盤（Colab） | 実行中 | Opus `tts` | 上限30 CU |
| 2026-11-20 | 手元のASR候補の比較基盤 | 実行中 | Opus `asr` | |
| 2026-11-20 | 整形用LLMの推論基盤と学習スクリプト | 完了 | Opus `formatter` | 本番学習の候補はQwen3.5-0.8BとSarashina2.2-1B。記録は`docs/experiments/2026-11-20-formatter-zeroshot.md` |
| 2026-11-20 | 計画の批判的な確認 | 完了 | Fable | 指摘を`docs/PLAN.md`へ反映 |

## 未決の判断

- 誤認識で漢字になった用語（「CUDA」→「空打」）は、読みとの曖昧一致で用語集から拾えない（ASRの出力で取りこぼしが0%→22%）。ASRを選んだ後、漢字を読みに直して照合する方法を試す。
- 学習に渡す用語集は、held-out-termsを除いたtrain分だけにする。
- フィラーの一覧は、整形の系（`src/voiceime/formatter/rules.py`）と評価（`src/voiceime/eval/`）で別々に持つ。系を評価の定義へ合わせ込まないため。

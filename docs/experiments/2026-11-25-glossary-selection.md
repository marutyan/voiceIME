# 用語選択の規則を変えた評価（2026-11-25、途中）

**選び方の3つの変更を、個別に切り替えられる引数として実装した。整形モデルに依らない一覧の包含だけを測った段階で、val-customで対象語が一覧に入る行は 562→708→792→799/999 に増えた（現行→(1)→(1)+(2)→(1)+(2)+(3)）。通常のvalで一覧に入る正解用語は 1,304→1,307→1,310→1,327/1,427 で、正解でない語は1発話あたり 35.28→35.38→35.95→38.45 語。選択の時間は変わらない（MacのCPUで1発話の中央値 11.4ms）。整形モデル2つでの推論と採点は、facultyのGPUが空くのを待っていて未実施。** 用語・CERの差と区間はまだ無い。

- 変更：(1) 同音のため選択用から外した読みを選択専用の読みに戻す、(2) 選択専用の読みも通常の読みと同じあいまい照合にする、(3) しきい値 75→70。
- 選び方の判断に使ってよい集合は val、val-custom、add-custom。test-novel と novel-custom は評価専用で、下の表には参考として載せる。

## 一覧の包含（整形モデルに依らない）

F3の辞書、上限48、選択の入力は「Haas初回＋改行＋元のQwen」（F3-customの評価と同じ）。専用評価は「対象語が一覧に入った行」、通常文は「一覧に入った正解用語」。

| 集合 | 指標 | 現行 | (1) | (1)+(2) | (1)+(2)+(3) |
| --- | --- | ---: | ---: | ---: | ---: |
| val-custom | 対象語が入った行 /999 | 562 | 708 | 792 | 799 |
| add-custom | 対象語が入った行 /500 | 404 | 434 | 438 | 443 |
| novel-custom（評価専用） | 対象語が入った行 /63 | 22 | 40 | 46 | 46 |
| val | 正解用語 /1,427 | 1,304 | 1,307 | 1,310 | 1,327 |
| test-novel（評価専用） | 正解用語 /500 | 429 | 432 | 435 | 438 |
| val | 一覧の語数（1発話平均） | 36.58 | 36.68 | 37.26 | 39.78 |
| val | 正解でない語（1発話平均） | 35.28 | 35.38 | 35.95 | 38.45 |
| val-custom | 一覧の語数（1発話平均） | 29.58 | 29.83 | 30.46 | 34.49 |
| add-custom | 一覧の語数（1発話平均） | 33.33 | 33.44 | 34.68 | 39.69 |

| 集合 | 現行と表記の集合が違う行（(1) ・ (1)+(2) ・ (1)+(2)+(3)） | Haasのヒント（先頭16語）が変わる行 |
| --- | --- | --- |
| val /1,000 | 286 ・ 907 ・ 928 | 232 ・ 821 ・ 887 |
| test-novel /500 | 136 ・ 469 ・ 485 | 101 ・ 444 ・ 469 |
| val-custom /999 | 296 ・ 857 ・ 905 | 298 ・ 820 ・ 874 |
| add-custom /500 | 74 ・ 445 ・ 478 | 58 ・ 394 ・ 441 |

- (2) は正解でない語を0.6語しか増やさないが、valの9割の行で一覧の表記の組を入れ替える。上限48に近い行が多く、あいまい照合で増えた候補が他の語を押し出すため。整形の結果への影響は推論待ち。
- (1) は表記が変わらない行でも、一覧の読みが増える（評価の一覧は「通常の読み＋選択専用の読み」を整形モデルへ渡すため）。

[一覧の集計](../../runs/glossary-selection/selection-summary.json)

## 選択にかかる時間

手元のPC（Apple M3 Pro、`uv run`、Python 3.12）。通常のval 1,000発話で、エンジンと同じくヒント用（上限20）と整形用（上限48）の2回の選択を1発話の時間とし、各発話3回の中央値を集計した。

| 条件 | 中央値 | 平均 | 90%点 | 索引を作る時間（起動時1回） |
| --- | ---: | ---: | ---: | ---: |
| 現行 | 11.42ms | 16.27ms | 37.50ms | 0.62秒 |
| (1) | 11.17ms | 16.08ms | 37.34ms | 0.71秒 |
| (1)+(2) | 11.26ms | 16.15ms | 37.14ms | 0.69秒 |
| (1)+(2)+(3) | 11.44ms | 16.44ms | 37.97ms | 0.72秒 |

差は計測の揺れの範囲で、待ち時間の目標（中央値1.0秒以下、現状0.80秒）への影響は無い。[計測](../../runs/glossary-selection/selection-time.json)

## 実装

| 変更 | 引数（エンジン） | コード |
| --- | --- | --- |
| (1) 同音の読み | `--glossary-alt-readings` に同音の読みのファイルを追加で渡す（複数可、指定の順に足す） | `load_glossary(alt_readings_path=[...])` |
| (2) あいまい照合 | `--glossary-fuzzy-alt-readings` | `GlossaryIndex(fuzzy_alt_readings=True)` |
| (3) しきい値 | `--glossary-min-score 70` | `GlossaryIndex(min_score=70)` |

- しきい値と照合方法は索引（`GlossaryIndex`）が持ち、整形の一覧、ASRのヒント、画面の優先語の選択が同じ値を使う。既定値は `DEFAULT_MIN_SCORE` の1か所。
- 引数を付けなければ従来と同じ。faculty で、現行の選び方をこのコードで選び直すと、F3-customの評価の一覧とヒントが評価5集合の全3,062行で一致した。
- 第2回の辞書に当てると、分析の見積もり（val-custom 562・708・609・577・798、通常valの正解用語 1,304・1,307・1,307・1,323・1,327、正解でない語 35.27・35.37・35.33・38.03・38.44）をすべて同じ数で再現した。
- (1) の読みのファイルは第2回の `pronunciations.jsonl` から作った（3,304語・3,497読み。慣習読みのファイルに無い読みは1,714）。F3の辞書と同じく、頭字語の規則だけが根拠の読み85件を除き、通常の読みと同じ読みも除いた。[作成の記録](../../runs/glossary-selection/homophone-build.json)

## 未実施（GPU待ち）

- Haasの再認識：専用評価3集合でヒントが変わった行（val-custom 1,566組、novel-custom 115組、add-custom 750組）と、再認識の揺れを見る対照（各集合100行）。参考として、通常のvalとtest-novelも4条件すべての行を各条件のヒントで認識し直す（2,519組・1,345組）。[計画](../../runs/glossary-selection/haas-rerun-plan.json)
- 整形モデル2つ（FULL-scratch、F3-custom）× 4条件の推論、採点（用語、CER、言い直し・箇条書き行のCER、挿入、一覧の包含、一覧の語数）、現行との差の95%区間。

## 要確認

- 通常のvalとtest-novelの本評価は、F3-customと同じく保存済みの採否後の文を固定する。上の表のとおりヒントはvalで232〜887行変わるため、Haasの2回目への影響は本評価に入らない。参考の測定（通常文も再認識）で補う予定。
- エンジンの整形プロンプトは通常の読みだけを並べ、評価は通常の読みと選択専用の読みを並べる（既存の違い）。(1) をエンジンで有効にしても、整形モデルが見る読みは評価と同じにはならない。
- エンジンは `glossary-v2` で始まる名前のファイルだけを後回しにするため、`glossary-v3-additions-f3.jsonl` は後回しにならない（評価では後回し）。F3の辞書をエンジンで使う場合に揃える必要がある。

## 実行場所と再現手順

facultyの `~/voiceime-work-select/`。既存のデータ、予測、重みは読むだけ。スクリプトは [runs/glossary-selection/](../../runs/glossary-selection/) と同じもの。

```bash
# faculty で実行する
cd ~/voiceime-work-select
source cpu-env.sh                      # voiceimeのコードはリポジトリの変更後のもの（code/src）
$CPU_PY source/build_homophone.py      # (1) の読みのファイル（data/）
$CPU_PY source/select_variants.py      # 4条件の一覧とヒント、再現の確認（data/selection/）
$CPU_PY source/rerun_select.py --plan  # 再認識する組の数
cp jobs/60-select-haas.sh ~/voiceime-queue/pending/   # Haasの再認識（GPU）
$CPU_PY source/prepare_variants.py     # 条件ごとの評価入力（evaluation/inputs/）
cp jobs/61-select-eval-full.sh jobs/62-select-eval-f3.sh ~/voiceime-queue/pending/   # 推論（GPU）
source score-env.sh
"$PY" source/score_select.py           # 採点と区間（evaluation/scores.json、bootstrap.json）
```

```bash
# 手元のPCで実行する（辞書3つと基準辞書v1・v2、valのHaas初回・Qwenの文を1つのフォルダに置く）
uv run python runs/glossary-selection/time_selection.py <フォルダ> runs/glossary-selection/selection-time.json
```

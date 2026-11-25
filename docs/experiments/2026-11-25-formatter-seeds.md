# 整形モデルのseedのばらつきと重みの平均（2026-11-25）

**seedを替えた学習の重みを平均すると、通常のvalのCERは各seedの1本より下がった。F3b-subの3本の平均F3b-sub-soup3はval 2.48%で、各seed（2.65〜3.13%）より低かった。FULL-scratchの2本の平均FULL-soup2もval 2.51%で、各seed（2.66%、3.00%）より低かった。** 平均どうしで比べると、通常のvalではF3b-sub-soup3とFULL-soup2の差は −0.04ポイント（95%区間 −0.26〜+0.18）で区別できない。慣習読みのval-customでは −4.31ポイント（−5.11〜−3.57）で、F3b-subがはっきり良い。

- 次の既定の候補は **F3b-sub-soup3**。valとval-customだけで比べると、soup01との差はval −0.10ポイント（−0.29〜+0.09）・用語+2、val-custom 0.00（−0.35〜+0.34）・対象語+2だった。どちらも区間が0をまたいでおり、soup01との違いは示せない。このため、点推定がわずかに良いことと、1本のseedへの依存が小さいこと（3本の平均）を理由に選ぶ。
- 条件の差とseedの範囲：通常のvalでは、F3b-sub（3本）とFULL-scratch（2本）のseedの範囲が重なった（CER 2.65〜3.13%と2.66〜3.00%、用語1,341〜1,357と1,340〜1,350）。valで条件の差（平均で +0.10ポイント）は、seedによる範囲（0.48、0.34）を超えない。val-customでは範囲が重ならず、差（CER −4.76ポイント、対象語+174.5）は範囲（CER 0.54・0.24、対象語23・11）を大きく超えた。
- 区間は、評価行の復元抽出（2,000回、seed 0、`bootstrap_f3.interval`）で求めた。評価行のばらつきだけを表し、学習のばらつきは含まない。
- test-novelとnovel-customは評価専用で、表に載せるだけにし、選択には使っていない。本人の録音は扱っていない。

## 結果

### 全モデルの評価

評価はF3b-subと同じ：上限48、補助ASRは元のQwen、F3-customと同じ辞書と評価入力。FULL-scratchもF3の辞書で評価したので、seed 0の値は既報の「FULL-scratch＋今回の辞書」（1,350・2.66%）と同じ。挿入は、発話に表記も読みも無い用語が出力に現れた回数。soupは重みの単純平均。

| 集合 | 指標 | F3b-sub s0 | s1 | s10 | soup01 | soup3 | FULL-scratch s0 | s10 | FULL-soup2 |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| val | 用語 /1,427 | 1,357 | 1,341 | 1,344 | 1,356 | **1,358** | 1,350 | 1,340 | 1,351 |
| val | CER | 2.65% | 3.02% | 3.13% | 2.57% | **2.48%** | 2.66% | 3.00% | 2.51% |
| val | 言い直し行CER（203行） | **6.20%** | 6.72% | 7.70% | 6.34% | 6.31% | 6.30% | 7.33% | 6.36% |
| val | 箇条書き行CER（84行） | 5.19% | 5.97% | 5.52% | **4.80%** | 5.21% | 4.90% | 5.80% | 4.84% |
| val | 挿入 | **47** | 53 | 52 | 49 | 48 | 49 | 49 | 48 |
| val-custom | 対象語 /999 | 739 | 729 | **752** | 735 | 737 | 571 | 560 | 581 |
| 　 | うち一覧あり／なし | 528／211 | 525／204 | 533／219 | 531／204 | 535／202 | 486／85 | 483／77 | 496／85 |
| val-custom | CER | 6.67% | 6.81% | **6.27%** | 6.53% | 6.53% | 11.23% | 11.47% | 10.85% |
| add-custom | 対象語 /500 | 474 | 476 | 474 | **481** | 476 | 362 | 354 | 371 |
| add-custom | CER | 1.77% | **1.47%** | 1.54% | 1.53% | 1.61% | 8.82% | 8.60% | 8.10% |
| test-novel（評価専用） | 用語 /500 | 413 | 410 | 401 | 428 | 432 | 412 | 406 | 427 |
| test-novel（評価専用） | CER | 3.35% | 3.82% | 3.87% | 3.13% | 2.99% | 3.36% | 3.50% | 3.13% |
| test-novel（評価専用） | 言い直し行CER（111行） | 5.62% | 6.65% | 5.71% | 5.74% | 5.35% | 6.06% | 5.79% | 5.62% |
| test-novel（評価専用） | 箇条書き行CER（50行） | 6.42% | 7.49% | 7.12% | 6.76% | 6.73% | 6.06% | 6.27% | 6.21% |
| test-novel（評価専用） | 挿入 | 44 | 45 | 48 | 41 | 37 | 40 | 39 | 42 |
| novel-custom（評価専用） | 対象語 /63 | 20 | 20 | 19 | 22 | 20 | 19 | 18 | 20 |
| novel-custom（評価専用） | CER | 9.74% | 10.56% | 10.05% | 9.64% | 9.45% | 11.94% | 10.27% | 11.09% |

太字は、test-novelとnovel-customを除く各行の最良値。

### 条件ごとのseedの平均と範囲

単独の学習（F3b-subはseed 0・1・10、FULL-scratchはseed 0・10）の平均。範囲は最大−最小。「重なり」は、2条件の[最小, 最大]が重なるかどうか。

| 指標 | F3b-sub 平均（範囲） | FULL-scratch 平均（範囲） | 平均の差 F3b-sub − FULL | 重なり |
| --- | --- | --- | ---: | --- |
| val 用語 | 1,347.3（16） | 1,345.0（10） | +2.3 | 重なる |
| val CER | 2.93%（0.48） | 2.83%（0.34） | +0.10 | 重なる |
| val 言い直し行CER | 6.87%（1.50） | 6.81%（1.03） | +0.06 | 重なる |
| val 箇条書き行CER | 5.56%（0.78） | 5.35%（0.90） | +0.20 | 重なる |
| val 挿入 | 50.7（6） | 49.0（0） | +1.7 | 重なる |
| val-custom 対象語 | 740.0（23） | 565.5（11） | +174.5 | 重ならない |
| val-custom CER | 6.59%（0.54） | 11.35%（0.24） | −4.76 | 重ならない |
| add-custom 対象語 | 474.7（2） | 358.0（8） | +116.7 | 重ならない |
| add-custom CER | 1.59%（0.30） | 8.71%（0.22） | −7.12 | 重ならない |
| test-novel CER（評価専用） | 3.68%（0.52） | 3.43%（0.14） | +0.25 | 重なる |
| test-novel 箇条書き行CER（評価専用） | 7.01%（1.07） | 6.16%（0.21） | +0.85 | 重ならない |
| test-novel 挿入（評価専用） | 45.7（4） | 39.5（1） | +6.2 | 重ならない |

- 事実：通常のvalでは、F3b-subとFULL-scratchの差はseedの範囲の中にある。これまでの1本ずつの比較で出た「F3-custom・F3b-balはvalを悪くする」という差（0.3〜0.4ポイント）も、この範囲と同じ大きさ。
- 事実：慣習読み（val-custom、add-custom）の伸びは、seedの範囲よりはるかに大きい。
- 評価専用のtest-novelでは、箇条書き行のCERと挿入で範囲が重ならず、F3b-subが悪かった（+0.85ポイント、+6.2回）。選択には使わないが、箇条書きの扱いを見るときの注意点として残す。FULL-scratchは2本しかないため、範囲は小さく出やすい。

### 平均モデルどうしのCER差

差は 左 − 右（ポイント、負なら左が良い）。括弧内は95%区間。用語・対象語は、同じ入力で片方だけが正答した数（左だけ・右だけ）。

| 集合・区分 | soup3 − soup01 | soup3 − FULL-soup2 | soup01 − FULL-soup2 |
| --- | --- | --- | --- |
| val 全体 | −0.10（−0.29〜+0.09） | −0.04（−0.26〜+0.18） | +0.06（−0.20〜+0.32） |
| val 言い直し | −0.03（−0.78〜+0.64） | −0.05（−0.86〜+0.73） | −0.03（−0.88〜+0.91） |
| val 箇条書き | +0.41（−0.36〜+1.24） | +0.37（−0.32〜+1.05） | −0.04（−0.93〜+0.82） |
| val-custom | 0.00（−0.35〜+0.34） | −4.31（−5.11〜−3.57） | −4.31（−5.12〜−3.56） |
| add-custom | +0.08（−0.02〜+0.22） | −6.49（−7.81〜−5.23） | −6.57（−7.90〜−5.32） |
| test-novel 全体（評価専用） | −0.14（−0.40〜+0.14） | −0.14（−0.43〜+0.17） | +0.00（−0.30〜+0.32） |
| test-novel 言い直し（評価専用） | −0.39（−0.97〜+0.16） | −0.27（−1.07〜+0.44） | +0.12（−0.72〜+0.88） |
| test-novel 箇条書き（評価専用） | −0.03（−0.74〜+0.71） | +0.52（−0.09〜+1.22） | +0.55（−0.06〜+1.22） |
| novel-custom（評価専用） | −0.19（−0.81〜+0.30） | −1.64（−4.12〜0.00） | −1.45（−3.97〜+0.26） |
| val 用語の入れ替わり | 12・10 | 16・9 | 19・14 |
| val-custom 対象語の入れ替わり | 17・15 | 168・12 | 169・15 |
| add-custom 対象語の入れ替わり | 1・6 | 105・0 | 110・0 |

- soup3とsoup01は、valとval-customのどの区分でも区間が0をまたいだ。入れ替わりも少ない（val 22語、val-custom 32語）。add-customはsoup01の方が5語多い（入れ替わり1・6）が、区間は0をまたいだ。
- F3b-subの平均とFULL-scratchの平均は、通常のvalでは区別できず、慣習読みではF3b-subがはっきり良い。

### 平均と各seedのCER差

差は 平均 − 各seed（ポイント）。valとval-customのほか、参考にadd-customも載せた。

| 集合 | soup01 − s0 | soup01 − s1 | soup3 − s0 | soup3 − s1 | soup3 − s10 | FULL-soup2 − s0 | FULL-soup2 − s10 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| val | −0.08（−0.29〜+0.14） | −0.44（−0.71〜−0.19） | −0.18（−0.43〜+0.08） | −0.54（−0.84〜−0.25） | −0.65（−0.98〜−0.36） | −0.15（−0.34〜+0.04） | −0.49（−0.71〜−0.28） |
| val 言い直し | +0.14（−0.62〜+0.98） | −0.39（−1.41〜+0.66） | +0.12（−0.72〜+0.96） | −0.41（−1.57〜+0.69） | −1.39（−2.76〜−0.21） | +0.06（−0.76〜+0.93） | −0.96（−1.80〜−0.21） |
| val 箇条書き | −0.39（−1.17〜+0.35） | −1.17（−1.93〜−0.43） | +0.02（−0.68〜+0.81） | −0.76（−1.85〜+0.27） | −0.31（−1.03〜+0.40） | −0.06（−0.61〜+0.65） | −0.96（−1.62〜−0.40） |
| val-custom | −0.14（−0.57〜+0.32） | −0.28（−0.74〜+0.23） | −0.14（−0.63〜+0.35） | −0.28（−0.77〜+0.25） | +0.26（−0.24〜+0.79） | −0.38（−0.76〜−0.05） | −0.62（−1.07〜−0.21） |
| add-custom | −0.24（−0.51〜−0.03） | +0.06（−0.28〜+0.42） | −0.15（−0.45〜+0.10） | +0.15（−0.19〜+0.50） | +0.08（−0.30〜+0.43） | −0.72（−1.31〜−0.15） | −0.50（−0.95〜−0.06） |

- 事実：平均は、valのCERで全組とも点推定が各seedより低い。区間が0をまたがないのは、悪い側のseed（F3b-subのs1・s10、FULL-scratchのs10）との比較だけ。良い側のseed 0との差は0をまたいだ。
- 推測：平均は、悪いseedに当たる危険を除き、良いseedと同じかやや良い水準に寄せる。学習を1本だけして使うより、平均を既定にする方が安定する。

## 条件

| 項目 | F3b-sub（seed 10） | FULL-scratch（seed 10） |
| --- | --- | --- |
| 材料と設定 | F3b-subと同じ（faculty `~/voiceime-work-f3b/data/F3b-sub/`、`train-env.sh`） | 元のFULL-scratchと同じ（`~/voiceime-work-wops/full1/data/`、`train-and-eval.sh FULL-scratch` の引数） |
| 学習コード | `asrft/f2/source/train_fix.py` | `wops/fix1/train_fix.py`（SHA-256 `b9a896d8…`、記録と一致） |
| 元との引数の差 | `seed`、`output_dir` だけ | `seed`、`output_dir` だけ（学習の前と後に検査） |
| best（内部val loss） | step 9,250（0.1093）、最終 9,270 | step 8,000（0.1068）、最終 8,296 |
| 参考：seed 0のbest | step 8,000（0.1095） | step 7,750（0.1054） |

- seedは10にした。学習コードの行の並びは、周回ごとに `data_seed + 周回番号` で決まる（[seed 1 の記録](2026-11-25-formatter-custom-b.md#seedが変えるもの)）。このため、10はseed 0・1と並びを共有しない。
- FULL-scratch-s10は、元のジョブの容量評価と採点（wopsの作業場に書く処理）を行わず、F3の辞書でF3b-subと同じ評価5集合を推論した。
- 重みの平均：同じ事前学習の重みから全層学習したbestどうしで、全320テンソル（752,393,024要素、全部float32）をfloat32で足し、本数で割った。元と同じdtypeとsafetensorsの形式（元のメタデータ）で保存した。設定とtokenizerが全本でバイト単位で同じことを確かめてから、seed 0のものを写した（FULL-soup2ではFULL-scratchのseed 0）。コードはwopsの2本の補間（`~/voiceime-work-wops/interpolate.py`）と同じ手順をN本へ広げたもの（[soup.py](../../runs/formatter-seeds/soup.py)）。

### 監査

- 非有限値は全部0件だった。平均3本（soup01、soup3、FULL-soup2）は保存後に読み直して検査した。学習2本（F3b-sub-s10、FULL-scratch-s10）は、bestとfinalの両方を検査した。[soup01](../../runs/formatter-seeds/soup-audit-F3b-sub-soup01.json) · [soup3](../../runs/formatter-seeds/soup-audit-F3b-sub-soup3.json) · [FULL-soup2](../../runs/formatter-seeds/soup-audit-FULL-soup2.json) · [F3b-sub-s10](../../runs/formatter-seeds/checkpoint-audit-F3b-sub-s10.json) · [FULL-scratch-s10](../../runs/formatter-seeds/checkpoint-audit-FULL-scratch-s10.json)
- 推論は、新しい5モデルとも5集合で、出力の長さの上限で打ち切られた行が0行だった。
- 採点は、FULL-scratch・F3b-sub・F3b-sub-s1を同じ関数で採点し直し、記録（`evaluation/scores.json`、`s1/scores.json`）と全項目で一致することを確かめてから行った。区間は、F3b-sub − FULL-scratchとF3b-sub-s1 − F3b-subの記録を全9区分で再現してから計算した。

[採点](../../runs/formatter-seeds/scores.json) · [区間](../../runs/formatter-seeds/bootstrap.json) · [学習の記録 F3b-sub-s10](../../runs/formatter-seeds/train_summary-F3b-sub-s10.json) · [学習の記録 FULL-scratch-s10](../../runs/formatter-seeds/train_summary-FULL-scratch-s10.json)

## モデルのパス（faculty）

| モデル | パス |
| --- | --- |
| F3b-sub-soup01 | `~/voiceime-work-f3b/seeds/formatter-models/F3b-sub-soup01` |
| F3b-sub-soup3 | `~/voiceime-work-f3b/seeds/formatter-models/F3b-sub-soup3` |
| FULL-soup2 | `~/voiceime-work-f3b/seeds/formatter-models/FULL-soup2` |
| F3b-sub-s10 | `~/voiceime-work-f3b/seeds/formatter-models/F3b-sub-s10/best` |
| FULL-scratch-s10 | `~/voiceime-work-f3b/seeds/formatter-models/FULL-scratch-s10/best` |
| 既存（読むだけ） | F3b-sub `~/voiceime-work-f3b/formatter-models/F3b-sub/best`、s1 `.../F3b-sub-s1/best`、FULL-scratch `~/voiceime-work-wops/full1/outputs/FULL-scratch/best` |

推論出力は `~/voiceime-work-f3b/seeds/evaluation/<モデル>/inference/`。

## 要確認

- 既定をF3b-sub-soup3にするか。valとval-customではsoup01との違いを示せず、選ぶ理由は点推定のわずかな差と、3本を平均していることだけ。add-customではsoup01が5語多い（区間は0をまたぐ）。
- 平均の効果はFULL-scratchでも出た（val 2.66%・3.00% → 2.51%）。今後の条件比較を、1本ずつの学習ではなく、seedを替えた複数本の平均で行うか。1本あたり約2.5〜3時間のGPU時間がかかる。
- FULL-scratchのseedは2本で、範囲の見積もりとしては小さい。評価専用のtest-novelの箇条書き行で範囲が重ならなかった（F3b-subが0.85ポイント悪い）点を、seedを足して確かめるか。

## 実行場所と再現手順

facultyの `~/voiceime-work-f3b/seeds/`。GPUはキューが割り当てた1枚ずつで、soup01の推論とF3b-sub-s10はGPU1、FULL-scratch-s10・soup3・FULL-soup2の推論はGPU2を使った。重みの平均と採点はCPUで行った。既存のデータ、予測、重みは読むだけで書き換えていない。コードと小さい集計は [runs/formatter-seeds/](../../runs/formatter-seeds/) に同じものを置いた。進捗は [PROGRESS.md](../../runs/formatter-seeds/PROGRESS.md)。

```bash
# faculty で実行する
cd ~/voiceime-work-f3b/seeds
source ~/voiceime-work-asrft/f2/source/faculty-original.sh
M=~/voiceime-work-f3b/formatter-models
CUDA_VISIBLE_DEVICES="" "$PY" soup.py $PWD/formatter-models/F3b-sub-soup01 $M/F3b-sub/best $M/F3b-sub-s1/best   # 平均（CPU）
cp jobs/70-seeds-soup01-eval.sh jobs/71-seeds-f3b-sub-s10-train.sh jobs/72-seeds-full-s10-train.sh ~/voiceime-queue/pending/   # 推論と学習（GPU、キュー経由）
# 71 の完了後
CUDA_VISIBLE_DEVICES="" "$PY" soup.py $PWD/formatter-models/F3b-sub-soup3 $M/F3b-sub/best $M/F3b-sub-s1/best $PWD/formatter-models/F3b-sub-s10/best
cp jobs/73-seeds-soup3-eval.sh ~/voiceime-queue/pending/
# 72 の完了後
CUDA_VISIBLE_DEVICES="" "$PY" soup.py $PWD/formatter-models/FULL-soup2 ~/voiceime-work-wops/full1/outputs/FULL-scratch/best $PWD/formatter-models/FULL-scratch-s10/best
cp jobs/74-seeds-full-soup2-eval.sh ~/voiceime-queue/pending/
# 73・74 の完了後
cd .. && source score-env.sh && export PYTHONPATH="$F3B/seeds:$PYTHONPATH"
"$PY" seeds/audit_weights.py F3b-sub-s10 FULL-scratch-s10   # 重みの検査
"$PY" seeds/score_seeds.py       # 採点、入れ替わり、条件ごとのseedの平均と範囲（seeds/scores.json）
"$PY" seeds/bootstrap_seeds.py   # CER差の95%区間（seeds/bootstrap.json）
```

| ファイル | 役割 |
| --- | --- |
| [soup.py](../../runs/formatter-seeds/soup.py) | N本の重みの単純平均（float32で計算、元のdtypeと形式で保存、非有限値の検査） |
| [eval-seeds.sh](../../runs/formatter-seeds/eval-seeds.sh) | 評価5集合の推論（`eval-f3b.sh` と同じ処理で、出力先だけ seeds） |
| [train-f3b-s10.sh](../../runs/formatter-seeds/train-f3b-s10.sh) | B。`s1/train-f3b-s1.sh` と同じで、seedを10に |
| [train-full-s10.sh](../../runs/formatter-seeds/train-full-s10.sh) | C。元のFULL-scratchの引数でseedを10に。学習前後に引数の一致を検査 |
| [score_seeds.py](../../runs/formatter-seeds/score_seeds.py) | 採点（既存3本の記録を再現してから）、入れ替わり、条件ごとのseedの平均と範囲 |
| [bootstrap_seeds.py](../../runs/formatter-seeds/bootstrap_seeds.py) | CER差の95%区間（F3bとs1の記録の区間を再現してから） |
| [audit_weights.py](../../runs/formatter-seeds/audit_weights.py) | 学習した重みの最良・最終の非有限値の検査 |
| [jobs/](../../runs/formatter-seeds/jobs/) | キューに置いたジョブ（70〜74） |

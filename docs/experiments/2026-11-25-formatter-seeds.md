# 整形モデルのseedのばらつきと重みの平均（2026-11-25）

**途中報告（AとBまで）。F3b-subのseed 0と1の重みを単純平均したF3b-sub-soup01は、valで用語1,356/1,427・CER 2.57%となり、CERは2本のどちらより低かった。** seed 1との差は −0.44ポイント（95%区間 −0.71〜−0.19）で区間が0をまたがず、seed 0との差は −0.08（−0.29〜+0.14）で0をまたいだ。val-customは対象語735/999・CER 6.53%で、seed 0（739・6.67%）、seed 1（729・6.81%）との差はどちらも区間が0をまたいだ。F3b-subをseed 10で学習した3本目は、valがCER 3.13%で、3本のvalのCERは2.65〜3.13%（平均2.93%）だった。

- 未完了：C（FULL-scratchのseed 10）はGPUの空きが22:03まで出ず、待機の上限（4時間、23:30）の時点で学習の56%。F3b-sub-soup3（seed 0・1・10の平均）は作成済みで、推論がGPUの空き待ち。このため、条件の差がseedの範囲を超えるかの判定と、F3b-sub-soup3対FULL-soup2の比較はまだ出ていない。残りの手順は末尾の「残りの手順」に書いた。
- 区間は評価行の復元抽出によるもので、学習のばらつきを含まない。
- test-novelとnovel-customは評価専用で、選択には使っていない。本人の録音は扱っていない。

## A. 重みの平均 F3b-sub-soup01

### 通常の評価

上限48、補助ASRは元のQwen、F3-customと同じ辞書と評価入力（F3b-subと同じ評価）。挿入は、発話に表記も読みも無い用語が出力に現れた回数。

| 集合 | 指標 | FULL-scratch | F3b-sub（seed 0） | F3b-sub-s1（seed 1） | F3b-sub-soup01（平均） |
| --- | --- | ---: | ---: | ---: | ---: |
| val | 用語 /1,427 | 1,350 | **1,357** | 1,341 | 1,356 |
| val | CER | 2.66% | 2.65% | 3.02% | **2.57%** |
| val | 言い直し行CER（203行） | 6.30% | **6.20%** | 6.72% | 6.34% |
| val | 箇条書き行CER（84行） | 4.90% | 5.19% | 5.97% | **4.80%** |
| val | 挿入 | 49 | **47** | 53 | 49 |
| test-novel | 用語 /500 | 412 | 413 | 410 | **428** |
| test-novel | CER | 3.36% | 3.35% | 3.82% | **3.13%** |
| test-novel | 言い直し行CER（111行） | 6.06% | **5.62%** | 6.65% | 5.74% |
| test-novel | 箇条書き行CER（50行） | **6.06%** | 6.42% | 7.49% | 6.76% |
| test-novel | 挿入 | **40** | 44 | 45 | 41 |

### 慣習読みの専用評価

| 集合 | FULL-scratch | F3b-sub（seed 0） | F3b-sub-s1（seed 1） | F3b-sub-soup01（平均） |
| --- | ---: | ---: | ---: | ---: |
| val-custom 対象語 /999 | 571 | **739** | 729 | 735 |
| 　うち一覧あり／なし | 486／85 | 528／211 | 525／204 | 531／204 |
| novel-custom 対象語 /63 | 19 | 20 | 20 | **22** |
| add-custom 対象語 /500 | 362 | 474 | 476 | **481** |
| val-custom CER | 11.23% | 6.67% | 6.81% | **6.53%** |
| novel-custom CER | 11.94% | 9.74% | 10.56% | **9.64%** |
| add-custom CER | 8.82% | 1.77% | **1.47%** | 1.53% |

### 平均と各seedのCER差

差は 平均 − 各seed（ポイント、負なら平均が良い）。括弧内は、これまでと同じ行の復元抽出（2,000回、seed 0、`bootstrap_f3.interval`）による95%区間。

| 集合・区分 | soup01 − seed 0 | soup01 − seed 1 |
| --- | --- | --- |
| val 全体 | −0.08（−0.29〜+0.14） | −0.44（−0.71〜−0.19） |
| val 言い直し | +0.14（−0.62〜+0.98） | −0.39（−1.41〜+0.66） |
| val 箇条書き | −0.39（−1.17〜+0.35） | −1.17（−1.93〜−0.43） |
| val-custom | −0.14（−0.57〜+0.32） | −0.28（−0.74〜+0.23） |
| test-novel 全体 | −0.22（−0.49〜+0.06） | −0.69（−1.15〜−0.26） |
| novel-custom | −0.10（−1.05〜+0.81） | −0.91（−2.09〜+0.13） |
| add-custom | −0.24（−0.51〜−0.03） | +0.06（−0.28〜+0.42） |

用語の入れ替わり（同じ入力で片方だけが正答した数、平均だけ・seedだけ）：valはseed 0に対して15・16、seed 1に対して25・10。val-customの対象語はseed 0に対して35・39、seed 1に対して40・34。

- 事実：valとval-customでは、平均はCERで2本のどちらとも同じか良く、用語・対象語は2本の間（seed 0とほぼ同じ）だった。平均がはっきり良い（区間が0をまたがない）のは、valでseed 1に対してだけ。
- 事実：評価専用のtest-novelでは、用語が413・410から428に増え、CERも2本より低かった。選択には使っていない。
- 推測：平均はseed 1の悪さを打ち消し、seed 0と同じかやや良い水準になる。2本の平均なので、seed 0が良い方に偏った1本だったのか、平均自体に上乗せがあるのかは、この1組では分けられない。

### 重みの平均の作り方と検査

- seed 0（`~/voiceime-work-f3b/formatter-models/F3b-sub/best`、step 8,000）とseed 1（`.../F3b-sub-s1/best`、step 8,000）の全320テンソル（752,393,024要素、全部浮動小数点）を、float32で足して2で割った。元の重みもfloat32で、同じ形式（safetensors、元のメタデータ）で保存した。
- 2本の `config.json`・`generation_config.json`・tokenizer・chat templateはバイト単位で同じで、seed 0のものを写した。テンソルのキー・形・dtype・メタデータの一致を確かめてから平均した。
- 保存後に読み直して全要素を検査し、非有限値は0件だった。[検査](../../runs/formatter-seeds/soup-audit-F3b-sub-soup01.json)
- 推論は5集合とも、出力の長さの上限で打ち切られた行が0行だった。
- 平均のコードは、wopsの2本の補間（`~/voiceime-work-wops/interpolate.py`）と同じ手順をN本へ広げたもの（[soup.py](../../runs/formatter-seeds/soup.py)）。
- 採点は、FULL-scratch・F3b-sub・F3b-sub-s1を同じ関数で採点し直して記録と全項目で一致することを、区間はF3b-sub − FULL-scratchとF3b-sub-s1 − F3b-subの記録を全9区分で再現してから行った。

重み：faculty `~/voiceime-work-f3b/seeds/formatter-models/F3b-sub-soup01`。推論出力は `~/voiceime-work-f3b/seeds/evaluation/F3b-sub-soup01/inference/`。

[採点](../../runs/formatter-seeds/scores.json) · [区間](../../runs/formatter-seeds/bootstrap.json)

## B. F3b-subのseed 10（途中報告）

F3b-subと同じ材料（faculty `~/voiceime-work-f3b/data/F3b-sub/`）と設定で、seedだけを10にした（`train_summary.json` の引数の差は `seed` と `output_dir` だけ）。bestはstep 9,250（内部val loss 0.1093、最終step 9,270）。重みはfaculty `~/voiceime-work-f3b/seeds/formatter-models/F3b-sub-s10/best`。最良と最終の重みに非有限値は0件、推論は5集合とも長さの上限での打ち切りが0行。

| 集合 | 指標 | seed 0 | seed 1 | seed 10 | 平均 | 範囲（最大−最小） |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| val | 用語 /1,427 | 1,357 | 1,341 | 1,344 | 1,347.3 | 16 |
| val | CER | 2.65% | 3.02% | 3.13% | 2.93% | 0.48 |
| val | 言い直し行CER | 6.20% | 6.72% | 7.70% | 6.87% | 1.50 |
| val | 箇条書き行CER | 5.19% | 5.97% | 5.52% | 5.56% | 0.78 |
| val | 挿入 | 47 | 53 | 52 | 50.7 | 6 |
| test-novel | 用語 /500 | 413 | 410 | 401 | 408.0 | 12 |
| test-novel | CER | 3.35% | 3.82% | 3.87% | 3.68% | 0.52 |
| val-custom | 対象語 /999 | 739 | 729 | 752 | 740.0 | 23 |
| val-custom | CER | 6.67% | 6.81% | 6.27% | 6.59% | 0.54 |
| novel-custom | 対象語 /63 | 20 | 20 | 19 | 19.7 | 1 |
| add-custom | 対象語 /500 | 474 | 476 | 474 | 474.7 | 2 |
| add-custom | CER | 1.77% | 1.47% | 1.54% | 1.59% | 0.30 |

- 事実：seed 10のvalはCER 3.13%で、seed 1（3.02%）に近かった。3本のvalのCERは2.65〜3.13%（範囲0.48ポイント）で、seed 0がいちばん良い。
- 事実：val-customの対象語は729〜752（範囲23語）で、FULL-scratch（571）との差（+158以上）より十分小さい。
- 推測：seed 0のvalの良さ（2.65%）は3本の中で外れた側にある。F3b-subの通常の評価の水準は、seed 0の1本よりseedの平均（2.93%）で見る方がよい。

## C. FULL-scratchのseed 10（未完了）

材料・学習コード・引数は元のFULL-scratch（faculty `~/voiceime-work-wops/full1/train-and-eval.sh FULL-scratch`）と同じで、seedだけを10にした。学習コード `wops/fix1/train_fix.py` のSHA-256が記録（`b9a896d8…`）と一致すること、指定した引数が元の `train_summary.json` の `args` と seed 以外で一致することを学習前に確かめ、学習後に全引数の差が `seed` と `output_dir` だけであることを確かめる（[train-full-s10.sh](../../runs/formatter-seeds/train-full-s10.sh)）。元のジョブにある容量評価と採点（wopsの作業場に書く）は行わず、F3の辞書でF3b-subと同じ評価5集合を推論する。これで既報の「FULL-scratch＋今回の辞書」（val 1,350・2.66%）と同じ評価になる。

GPU2で22:03に学習を始め、23:30の時点でstep 4,608/8,296。学習と推論の終わりは00:35ごろの見込み。出力先はfaculty `~/voiceime-work-f3b/seeds/formatter-models/FULL-scratch-s10`。

## 残りの手順

Cの完了後に、facultyで次を実行する。`score_seeds.py` と `bootstrap_seeds.py` は、評価出力が5集合そろったモデルと組だけを計算するので、同じコマンドで最終の表になる。

```bash
# faculty で実行する。1) Cの完了（~/voiceime-queue/done/72-seeds-full-s10-train.log）を確かめてから
cd ~/voiceime-work-f3b && source score-env.sh
"$PY" seeds/audit_weights.py FULL-scratch-s10            # 最良・最終の重みの非有限値の検査（CPU）
(source ~/voiceime-work-asrft/f2/source/faculty-original.sh; cd seeds; CUDA_VISIBLE_DEVICES="" \
  "$PY" soup.py $PWD/formatter-models/FULL-soup2 \
  ~/voiceime-work-wops/full1/outputs/FULL-scratch/best $PWD/formatter-models/FULL-scratch-s10/best)   # 平均（CPU）
cp seeds/jobs/74-seeds-full-soup2-eval.sh ~/voiceime-queue/pending/   # 推論（GPU、キュー経由）
# 2) 73（F3b-sub-soup3）と74（FULL-soup2）の推論が done に移ってから
export PYTHONPATH="$F3B/seeds:$PYTHONPATH"
"$PY" seeds/score_seeds.py       # 採点、条件ごとのseedの平均と範囲（seeds/scores.json の conditions）
"$PY" seeds/bootstrap_seeds.py   # CER差の区間（seeds/bootstrap.json。FULL-soup2 − F3b-sub-soup3 の組を含む）
```

## 実行場所と再現手順

facultyの `~/voiceime-work-f3b/seeds/`。GPUはキューが割り当てた1枚ずつ（soup01の推論とF3b-sub-s10はGPU1、FULL-scratch-s10はGPU2）。重みの平均はCPUで行った。既存のデータ、予測、重みは読むだけで書き換えていない。コードと小さい集計は [runs/formatter-seeds/](../../runs/formatter-seeds/) に同じものを置いた。進捗は [PROGRESS.md](../../runs/formatter-seeds/PROGRESS.md)。

```bash
# faculty で実行する
cd ~/voiceime-work-f3b/seeds
source ~/voiceime-work-asrft/f2/source/faculty-original.sh
M=~/voiceime-work-f3b/formatter-models
CUDA_VISIBLE_DEVICES="" "$PY" soup.py $PWD/formatter-models/F3b-sub-soup01 $M/F3b-sub/best $M/F3b-sub-s1/best   # A の平均（CPU）
cp jobs/70-seeds-soup01-eval.sh jobs/71-seeds-f3b-sub-s10-train.sh jobs/72-seeds-full-s10-train.sh ~/voiceime-queue/pending/
# 71 の完了後
CUDA_VISIBLE_DEVICES="" "$PY" soup.py $PWD/formatter-models/F3b-sub-soup3 $M/F3b-sub/best $M/F3b-sub-s1/best $PWD/formatter-models/F3b-sub-s10/best
cp jobs/73-seeds-soup3-eval.sh ~/voiceime-queue/pending/
cd .. && source score-env.sh && export PYTHONPATH="$F3B/seeds:$PYTHONPATH"
"$PY" seeds/audit_weights.py F3b-sub-s10
"$PY" seeds/score_seeds.py && "$PY" seeds/bootstrap_seeds.py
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

## 要確認

- 平均（soup01）はvalでseed 1よりはっきり良く、seed 0と同じ程度だった。F3b-subの基準の重みを、1本のseedではなく平均にするか。3本の平均（soup3）の結果を見てから決めるのがよい。
- 「F3b-subとFULL-scratchの差がseedの範囲を超えるか」は、FULL-scratchが1本しかない今は判定できない。F3b-subの3本のvalのCERは2.65〜3.13%で、FULL-scratch seed 0の2.66%はこの範囲の下端にある。
- 判定にはFULL-scratchのseedが2本しかない（0と10）。範囲の見積もりとしては小さく、seedを増やすかは結果を見て決める。

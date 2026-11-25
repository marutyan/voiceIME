# 整形モデルの学習材料の配合を直す F3b-sub・F3b-bal（2026-11-25）

**add-trainを語ごとに2行へ間引いたF3b-subは、通常のvalとtest-novelをFULL-scratchと同じ水準へ戻し、慣習読みの伸びの大部分を保った。** valは用語1,357/1,427・CER 2.65%（FULL-scratchとの差 −0.01ポイント、95%区間 −0.30〜+0.29）、test-novelは413/500・3.35%（−0.01、−0.38〜+0.35）。val-customは739/999（F3-custom 714）、add-customは474/500（F3-custom 487）。一方、add-trainを全行残したまま言い直し・箇条書きの割合をFULL-scratchと同じに戻したF3b-balは、valがCER 3.00%で直らず、箇条書きの行はF3-customより悪かった（val 6.91%、FULL-scratchとの差 +2.00、+0.54〜+3.77）。

- F3-customの悪化の原因として推測していた「言い直し・箇条書きの割合の低下」は、この1回の学習では支持されなかった。割合を戻しても悪化が残り、割合を戻さず（言い直し21.9%・箇条書き9.1%）add-trainの行数を減らすと悪化が消えた。
- 推測：悪化は、短い教師文のadd-trainが学習の更新に占める量（29,993行）に結びついている。ただし、行数を減らした条件は総step数も短い（9,270 vs 10,568）ため、量とstep数の影響は分けられていない。
- 3条件とも seed 0 の1回の学習。これまでの判定に使ってきたばらつきの幅は用語6語・CER 0.30ポイント。

bestはF3b-sub（faculty `~/voiceime-work-f3b/formatter-models/F3b-sub/best`、step 8,000）。valとval-customで選び、test-novelとnovel-customは選択に使っていない。本人の録音は扱っていない。

## 結果

### 通常の評価

上限48、補助ASRは元のQwen、F3-customと同じ辞書と評価入力。括弧内は、F3-customの記録と同じ行の復元抽出（2,000回、seed 0）によるCER差の95%区間（ポイント）。挿入は、発話に表記も読みも無い用語が出力に現れた回数。

| 集合 | 指標 | FULL-scratch | F3-custom | F3b-sub | F3b-bal |
| --- | --- | ---: | ---: | ---: | ---: |
| val | 用語 /1,427 | 1,350 | 1,341 | **1,357** | 1,343 |
| val | CER | 2.66% | 3.06% | **2.65%** | 3.00% |
| val | 言い直し行CER（203行） | 6.30% | 7.46% | **6.20%** | 6.88% |
| val | 箇条書き行CER（84行） | **4.90%** | 6.54% | 5.19% | 6.91% |
| val | 挿入 | 49 | 52 | **47** | 56 |
| test-novel | 用語 /500 | 412 | 405 | **413** | 403 |
| test-novel | CER | 3.36% | 3.85% | **3.35%** | 3.80% |
| test-novel | 言い直し行CER（111行） | 6.06% | 6.49% | **5.62%** | 6.31% |
| test-novel | 箇条書き行CER（50行） | **6.06%** | 7.70% | 6.42% | 7.88% |
| test-novel | 挿入 | **40** | 42 | 44 | 44 |

CER差（ポイント）と95%区間：

| 集合・区分 | F3b-sub − FULL-scratch | F3b-bal − FULL-scratch | F3b-sub − F3-custom | F3b-bal − F3-custom |
| --- | --- | --- | --- | --- |
| val 全体 | −0.01（−0.30〜+0.29） | +0.33（−0.07〜+0.73） | −0.41（−0.73〜−0.09） | −0.06（−0.46〜+0.34） |
| val 言い直し | −0.10（−1.21〜+1.00） | +0.58（−1.32〜+2.50） | −1.26（−2.56〜−0.03） | −0.58（−2.48〜+1.16） |
| val 箇条書き | +0.29（−0.56〜+1.25） | +2.00（+0.54〜+3.77） | −1.35（−2.38〜−0.38） | +0.37（−1.13〜+2.01） |
| test-novel 全体 | −0.01（−0.38〜+0.35） | +0.44（+0.02〜+0.90） | −0.51（−0.91〜−0.13） | −0.05（−0.47〜+0.39） |
| test-novel 言い直し | −0.44（−1.51〜+0.62） | +0.25（−0.63〜+1.16） | −0.87（−1.94〜+0.17） | −0.18（−1.19〜+0.80） |
| test-novel 箇条書き | +0.36（−1.08〜+1.89） | +1.83（+0.24〜+3.68） | −1.28（−2.91〜+0.26） | +0.18（−1.25〜+1.78） |

![通常の評価でのCER差](../../figures/formatter-custom-b/cer-diff/regular-cer-diff.png)

図：各条件とFULL-scratch（同じ辞書）のCER差。点は差、線は行の復元抽出（2,000回、seed 0）による95%区間で、右ほど悪い。F3b-subだけが全区分で0をまたぎ、F3b-balはF3-customとほぼ同じ位置に残った。seed 0の1回の学習。

行ごとの比較（良・悪・同じ、FULL-scratchに対して）は、F3b-subがvalで77・80・843、test-novelで61・58・381、F3b-balがvalで78・87・835、test-novelで56・59・385。内部val loss（元のQwenの文、970件）のbestは、FULL-scratch 0.1054（step 7,750）、F3-custom 0.1110（10,250）、F3b-sub 0.1095（8,000）、F3b-bal 0.1108（9,000）。

### 慣習読みの専用評価

「対象語」は読みを替えて発音させた語の厳密一致、「一覧」は対象語が上限48の用語一覧に入った行数（整形モデルに依らない）。

| 集合 | 行 | 一覧 | FULL-scratch | F3-custom | F3b-sub | F3b-bal |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| val-custom 対象語 | 999 | 562 | 571 | 714 | **739** | 718 |
| 　うち一覧あり／なし | | | 486／85 | 522／192 | 528／211 | 525／193 |
| novel-custom 対象語 | 63 | 22 | 19 | 19 | 20 | **22** |
| add-custom 対象語 | 500 | 404 | 362 | **487** | 474 | 486 |
| 　うち一覧あり／なし | | | 354／8 | 396／91 | 394／80 | 399／87 |
| val-custom CER | | | 11.23% | 7.26% | **6.67%** | 7.50% |
| novel-custom CER | | | 11.94% | 11.22% | 9.74% | **9.42%** |
| add-custom CER | | | 8.82% | 1.29% | 1.77% | **1.07%** |

| 集合 | F3b-sub − F3-custom | F3b-bal − F3-custom |
| --- | --- | --- |
| val-custom CER | −0.59（−1.25〜+0.08） | +0.25（−0.46〜+0.94） |
| novel-custom CER | −1.48（−2.78〜−0.40） | −1.80（−3.27〜−0.51） |
| add-custom CER | +0.48（+0.08〜+0.93） | −0.21（−0.54〜+0.07） |
| val-custom 対象語の入れ替わり（新だけ正答・F3-customだけ正答） | 70・45 | 62・58 |
| add-custom 対象語の入れ替わり | 3・16 | 4・5 |

- F3b-subはadd-customで13語減った（F3-customだけ正答16、F3b-subだけ正答3）。add-trainの各語を6〜12行から2行にした分の後退で、一覧に無い行（91→80）で大きい。
- val-customの対象語はtrain-customで学んだ語で、train-customは3条件で同じ。F3b-subで739に増えた理由は調べていない。
- novel-customの差（19→20・22）は63行の小さい集合での2〜3語。

[採点](../../runs/formatter-custom-b/scores.json) · [区間](../../runs/formatter-custom-b/bootstrap.json)

## 条件

| 項目 | F3b-sub | F3b-bal |
| --- | --- | --- |
| 学習行 | 111,528 | 145,847 |
| 　FULL-scratch | 95,931 | 95,931＋複製13,566 |
| 　train-custom | 6,357 | 6,357 |
| 　add-train | 9,240（29,993から語ごとに2行） | 29,993 |
| 言い直しの行（割合） | 24,402（21.88%） | 34,928（23.95%） |
| 箇条書きの行（割合） | 10,200（9.15%） | 14,177（9.72%） |
| 教師文の平均文字数 | 55.8 | 51.6 |
| 実ASRのある行 | 82,086 | 112,657 |
| step数（best／最終） | 8,000／9,270 | 9,000／11,416 |

比較対象は、FULL-scratch 95,931行（言い直し23.95%・箇条書き9.72%、平均57.6文字）とF3-custom 132,281行（18.45%・7.71%、51.2文字）。割合はF3-customの記録と同じ定義で、学習行（train.jsonl）のうち `tags` に `self_correction`・`list` を持つ行の割合。用語差し替えの拡張36,778行（3条件で同じファイル）は分母に入れていない。

学習材料の行の構成以外はF3-customと同じ：Qwen3.5-0.8Bから全層、学習率2e-5、2 epoch、batch 16×勾配蓄積2、最大長1,024、一覧の上限20・drop 0・混ぜる語最大8、補助ASRのノイズ1.0・句読点の加工0.5、seed 0、内部val 970件のlossで250 stepごとにbestを選ぶ。辞書はF3-customの3ファイル（faculty `~/voiceime-work-f3custom/data/`）、学習コードは `asrft/f2/source/train_fix.py`、評価入力はF3-customの `evaluation/inputs/`。

### F3b-subの間引き方

- add-trainの29,993行は全行が音声つき（TTSの音声に対するHaasと元のQwenの仮説がある）なので、音声の有無で優先は付けなかった。
- 語（`custom.surface`、4,620語）ごとに2行を残す。慣習読み（`form: custom`）と通常の読み（`regular`）の両方を持つ475語は各1行、それ以外の4,145語（`shared` のみ）は2行を無作為に選んだ。乱数は `random.Random(0)`、語は表記の昇順に処理した。
- 残った形は shared 8,290行、custom 475行、regular 475行。全4,620語が2行ずつ残った。

### F3b-balの複製の仕方

- FULL-scratchの行を区分の組ごとに重複なしで無作為に選び（`random.Random(0)`）、IDに `~dup1` を付けた複製を末尾に足した。各行は高々1回の複製。
- 言い直しの行はFULL-scratchの言い直し行全体から一様に選んだことになるよう、箇条書きを兼ねる行を元の比率（2,046/22,974）で含め、足りない箇条書きを箇条書きだけの行で補った。内訳は、言い直しのみ9,589行、両方937行、箇条書きのみ3,040行。2つの割合の誤差が最小の整数解で、23.948%・9.720%（FULL-scratchは23.948%・9.721%）。
- 学習コードは各runファイルの行をIDで引き、重複IDを拒むため、複製には別のIDと、元の行と同じrunの行（実ASRのある9,818行）を付けた。
- 学習時の加工の乱数：学習コード（`FormatterDataset.__getitem__`）は、行を取り出すたびにtorchの乱数から `sample_seed` を引き、補助ASRのノイズ・句読点の加工・混ぜる語をその値から作る。複製と元の行は別々に取り出されるので、別の乱数になる。ただし実ASRのある行では補助ASRの文そのものは同じで、違うのは句読点の加工（確率0.5）と混ぜる語だけ。音声の無い行（3,748行）は、ASRに似せる加工も別になる。

### 監査

- 学習時の取り出しを全行で監査し（F3-customと同じ `audit_f2.py`）、fix1の規則の不整合と一覧の上限違反は両条件とも0件だった。F3b-subは148,306行、F3b-balは182,625行（拡張を含む）。[材料の監査](../../runs/formatter-custom-b/material-audit.json) · [取り出し F3b-sub](../../runs/formatter-custom-b/loader-audit-F3b-sub.json) · [取り出し F3b-bal](../../runs/formatter-custom-b/loader-audit-F3b-bal.json)
- 採点は、第2回の保存済み出力から既報値（1,349・2.68%、412・3.36%、571・19・362、一覧562・22・404）を再現し、続けてF3-customの記録（FULL-scratch＋F3の辞書、F3-custom）の採点を全項目で、CER差の区間を全9区分で再現してから行った。
- 最良と最終の重み（各752,393,024要素）をCPUで検査し、両条件とも非有限値は0件だった。[F3b-sub](../../runs/formatter-custom-b/checkpoint-audit-F3b-sub.json) · [F3b-bal](../../runs/formatter-custom-b/checkpoint-audit-F3b-bal.json)

## F3-customで悪化したvalの行の型

F3-customでFULL-scratch（同じ辞書）より行の編集数が増えたvalの行（箇条書き19行・言い直し25行）から、各10行を `random.Random(0)` で選んで読み、主な型を1つずつ付けた。区分は評価データの `tags` で、両方を持つ行がある。

| 型 | 行 | 例 |
| --- | ---: | --- |
| 用語の誤り | 7 | `RAM` → `Datadog RUM`、`SIGGRAPH` → `SiggleEF`、`grep` → `unwrapping`、`Tensor Core` → `Tensor Cores` |
| 言い直し前の語句・合図の残り | 6 | 「Azure App Service、Amazon RDSの…」、「EMDじゃなくて、…」、「やっぱりUbuntuに…」 |
| 箇条書きの構成 | 3 | 項目末の「について」「を実施。」「とする。」を箇条書きの外や別の行に置いた |
| 脱落 | 2 | 箇条書きの後ろの「を修正して。」、文頭の「Fragmentの設計変更。」を落とした |
| その他 | 2 | つなぎ語「さらに」の残り、読点を「の」に変えた |
| 箇条書き記号の崩れ | 0 | |

- 言い直しと箇条書きの扱いの誤りは計11/20行で、残りの7行は用語の表記の誤りだった。箇条書きの行でも、記号の崩れはなく、項目の後ろの語の置き場所と用語の誤りが中心。
- 用語の誤りには、F3-customが箇条書き自体はFULL-scratchより正しく作れた行（`RAM` の行、`grep` の行）も含まれる。

[抽出した行](../../runs/formatter-custom-b/val-worse-sample.json) · [型の記録](../../runs/formatter-custom-b/val-worse-types.json)

## 要確認

- F3b-subを次の基準にするか。valとtest-novelはFULL-scratchと同水準、慣習読みはF3-customの伸びの大部分（val-custom +168、add-custom +112、FULL-scratch比）を保つ。add-customはF3-customより13語少ない。
- 原因の切り分けは1回の学習による。add-trainの量と総step数の影響を分けるには、F3b-subと同じstep数でadd-trainを全行使う条件か、別のseedが要る。
- F3b-balで箇条書きの行がかえって悪くなった理由は調べていない。複製した行の7割（9,818/13,566行）は実ASRの文が元の行と同じで、句読点の加工と混ぜる語を除けば同じ入力と正解の組を2回学ぶ。

## 実行場所と再現手順

facultyの `~/voiceime-work-f3b/`。GPUはキューが割り当てた1枚ずつ（F3b-subはGPU1、F3b-balはGPU2）で、学習の後に同じGPUで評価5集合を推論した。F3-customの作業場のデータ、予測、重みは読むだけで書き換えていない。コードと小さい集計は [runs/formatter-custom-b/](../../runs/formatter-custom-b/) に同じものを置いた。進捗は [PROGRESS.md](../../runs/formatter-custom-b/PROGRESS.md)。

```bash
# faculty で実行する
cd ~/voiceime-work-f3b
source ~/voiceime-work-asrft/f2/source/faculty-original.sh
"$PY" source/build_f3b.py                     # 2条件の学習材料と監査（data/F3b-sub/、data/F3b-bal/）
for c in F3b-sub F3b-bal; do (COND=$c; source train-env.sh
  CUDA_VISIBLE_DEVICES="" "$PY" "$F2/source/audit_f2.py" "$data/loader-audit.json" --output-dir logs/audit-model-unused-$c "${ARGS[@]}"); done
cp jobs/61-f3b-sub-train.sh jobs/62-f3b-bal-train.sh ~/voiceime-queue/pending/   # 学習と推論（GPU、キュー経由）
source score-env.sh
"$PY" source/score_f3b.py                     # 採点（evaluation/scores.json）。既報値とF3-customの記録を再現してから集計
"$PY" source/bootstrap_f3b.py                 # CER差の区間（evaluation/bootstrap.json）
"$PY" source/audit_weights.py                 # 重みの検査（formatter-models/*/checkpoint-audit.json）
"$PY" source/sample_val_worse.py              # 悪化したvalの行の抽出（data/analysis/）
```

図は [figures/.work/formatter-custom-b/cer-diff/plot.py](../../figures/.work/formatter-custom-b/cer-diff/plot.py) で、`runs/formatter-custom-b/bootstrap.json` から描いた（手元にmatplotlibが無いため、facultyにある既存の環境 `~/voiceime-work-tts/Irodori-TTS/.venv` のmatplotlib 3.10.8で実行した。新しいインストールはしていない）。

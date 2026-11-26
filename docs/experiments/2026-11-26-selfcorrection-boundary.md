# 置き換えのある言い直しと型3の対の追加 F5-sc（2026-11-26）

**F5-sc-soup01 が F4-sc-soup01（今の既定）より良いとは言えない。悪くなったとも言えない。** 判断に使う集合の差（F5-sc − F4-sc、2本の重みの平均どうし、括弧は95%区間）は、val 全体 −0.01（−0.26〜+0.23）、val の言い直し行 −0.23（−1.20〜+0.65）、箇条書き行 +0.02（−1.00〜+0.93）、val-custom −0.45（−0.97〜+0.07）、add-custom +0.09（−0.20〜+0.39）、val-selfcorr 型1〜5 −0.22（−0.58〜+0.14）。区間が0をまたがないのは、val-selfcorr の型4（−1.16、−2.17〜−0.39）と新しい型6（−2.83、−8.19〜−0.08）だけ。型6の差の大半は、F4-sc-soup01 が1行（valsc-t6-00085）で「CUDAの環境構築で」を繰り返し続けた135編集による。型6で合図の前の X を出力に残した行は、F4-sc でも0行だった（F3b-sub は1行）。

- 事実：F4-sc の利点は保った。val-selfcorr 型1〜5 は F3b-sub-soup01 との差が −7.77（−8.61〜−7.01）で、F4-sc の −7.55 と同じ程度。
- 事実：悪化行を数えると、(a)（置き換えのある合図で前を残す）は通常の val の悪化23行のうち4行（編集数の増分124のうち20）で、主な原因ではなかった。増分が最も大きいのは消し過ぎ（6行、48）で、(b) 箇条書きは6行（21）、(c) 書き足しは0行。F5-sc はこの (a) の4行のうち2行（synth-val-000103・000611）を直したが、残る2行は直らなかった（000388 は「EMDじゃなくて、」を残したまま、000872 は「やっぱり」を残したまま）。
- 推測：合成の型6では F4-sc も X を残さないため、(a) は合成データの表面の形（用語＋助詞＋合図＋用語）では起きにくく、通常の val の (a) の行（「EMDじゃなくて、ミーンを」のように置き換え先が用語でない、文をまたぐ）とは形が違う。今回の型6は通常の val の (a) を直す決め手にならなかった。
- test-novel と novel-custom は評価専用で、判断に使っていない（test-novel +0.01、novel-custom +0.38、どちらも区間は0をまたぐ）。本人の録音は扱っていない。

## 目的

F4-sc（[selfcorrection-patterns](2026-11-26-selfcorrection-patterns.md)）は val-selfcorr を 9.41% → 1.86% に良くしたが、通常の val の言い直し行（6.34% → 6.92%）、箇条書き行（4.80% → 5.44%）、挿入（49 → 53）が点推定で悪くなった（どれも区間は0をまたぐ）。原因の候補は (a) 型3の学び過ぎ（置き換えのある「AじゃなくてB」でも合図の前のAを残す）、(b) 箇条書きの前後の語句の省く・残すの揺れ、(c) 直さなくてよい文への読点や語の書き足し、の3つだった。

F5-sc は、F4-sc の利点を保ったまま (a) を直すことを狙い、置き換えのある合図つきの言い直し（型6）を、F4-sc の型3（置き換えなし）と同じ元の文・同じ位置から対にして足した。

## 1. 悪化した行の内訳

F4-sc-soup01 と F3b-sub-soup01 の通常の val の出力を、言い直し行（203行）と箇条書き行（84行）について全行比べた（[dump_worse.py](../../runs/selfcorrection-boundary/dump_worse.py)）。行の編集数が増えたのは言い直し行16行・箇条書き行10行（両方の印を持つ3行を含め、重なりを除いて23行）、減ったのは11行・3行だった。増えた23行をすべて読み、1行に1つの区分を付けた（[classify.json](../../runs/selfcorrection-boundary/classify.json)、行ごとの話し言葉・正解・両方の出力は [changed-rows.jsonl](../../runs/selfcorrection-boundary/changed-rows.jsonl)）。

| 区分 | 行 | 編集数の増分 | うち言い直し行 | うち箇条書き行 | 例 |
| --- | ---: | ---: | ---: | ---: | --- |
| 消し過ぎ（残すべき語句まで消した。文ごとの言い直しを含む） | 6 | 48 | 6 | 1 | synth-val-001465「ELK Stackを使って…書いて。いや、もっとシンプルに」で ELK Stack を消した |
| 用語の表記の誤り（言い直しの扱いは既定と同じ） | 5 | 25 | 4 | 1 | synth-val-001709 output_logits → autoregressive |
| (b) 箇条書きの前後の語句 | 6 | 21 | 1 | 6 | synth-val-001373「項目は、」「の3点です。」を残した |
| (a) 置き換えのある合図で前を残した | 4 | 20 | 4 | 1 | synth-val-000388「EMDじゃなくて、ミーンを」で「EMDじゃなくて、」を残した |
| 型2の決まりと正解文の食い違い | 1 | 8 | 1 | 0 | synth-val-001723 RoBERTa を残した（型2の決まりには合う） |
| 正解文に残したフィラーを消した | 1 | 2 | 0 | 1 | synth-val-001869「まあ」 |
| (c) 直さなくてよい所への書き足し | 0 | 0 | 0 | 0 | — |
| 計 | 23 | 124 | 16 | 10 | |

- 事実：(a) は4行（編集数の増分20）で、主な原因ではなかった。最も多いのは消し過ぎ（6行、48）で、うち3行（synth-val-000792・000157・001465）は文ごとの言い直し、2行（001966・001997）は合図の近くで合図より前の語句まで消した行、1行（000471）は「その」を消した行。
- 事実：言い直し行と箇条書き行には、読点や語の書き足しが主な誤りになった行は無かった（(c) は0行）。
- 事実：(b) の6行は、正解文の書き方自体が行ごとに揺れている（001373 は導入「項目は、」と締め「の3点です」を省き、000142・001952 は締めの「を実施」「をやる」を残し、001869 は導入「比較対象は、」を残して締め「の3つ」を省く）。
- 推測：用語の誤り5行は言い直しの扱いと関係がなく、seed のばらつき（既報で val CER 0.37ポイント）の範囲と考える。

### 作る学習例を変えた点と理由

(a) が主ではなかったため、作る学習例を次のように決めた。

- 型6（置き換えあり）は予定どおり作る。ただし正解は「合図の前の X と合図だけを消し、それ以外（X より前の文脈、ほかの用語）はすべて残す」とし、合図の近くの消し過ぎ（001966・001997 の型）にも効く形にした。型6の正解文は元の文のままなので、X の前の語句を消す例は1行も無い。
- 新しい型3の行は足さない。型3の行は F4-sc の1,000行をそのまま対の片方として使い、型6をその元の文・位置から作った。消し過ぎが (a) より多かったため、合図の前を残す型3をさらに増やすと (a) が強まり、減らすと消し過ぎが強まる恐れがある。このため型3と型6を1対1にした。
- (b) 箇条書きの前後の語句は作らない。正解文の書き方が揺れていて、規則で決めると評価の正解文と食い違う行を作ることになる（要確認）。
- 文ごとの言い直し（「…締め切りが迫っておりまして。あ、ごめん、間違えた、PaLMの論文の方でした」）は作らない。正解文の作り方が2通りある行で、F4-sc の記録でも保留にした種類。

## 2. 追加した学習例（型6）

### 作り方

規則で作った（教師LLMは使っていない）。コードは [build_pairs.py](../../runs/selfcorrection-boundary/build_pairs.py)。

| 項目 | 内容 |
| --- | --- |
| 対にした元 | F4-sc の学習用の型3（1,000行）。各行の元の文と、合図を差し込んだ位置（用語Tと助詞の直後）を、元の文との比較から取り出した |
| 型3（既存、置き換えなし） | 話し言葉「…[[T]]を、合図、続き…」、正解「…Tを続き…」（Tを残す） |
| 型6（追加、置き換えあり） | 話し言葉「…[[X]]を、合図、[[T]]を続き…」、正解「…Tを続き…」（Xと合図だけを消し、ほかはすべて残す）。正解文は元の文のままで、対の型3と同じ |
| 合図 | 対の型3と同じ語（訂正で、じゃなくて、いや、あ、違う、ごめん、間違えた、っていうか、あ、いや）。6行に1行は「やっぱり」か「いや、やっぱり」に替えた（置き換えの後の「やっぱり」は訂正の意味に決まるため。型3は「やっぱり」を使っていない）。「じゃなくて」は「[[X]]じゃなくて、[[T]]を」の形。合図の後のフィラーは対の型3と同じ |
| X | 元の文と同じ分野で学習材料に現れる、使ってよい学習用の語（F4-sc の型5のAと同じ選び方）。元の文で話した語、正解文にある語、話した語と包含関係にある語は除く |
| 使わない位置 | 同じ用語の繰り返しの中（「Tの、Tの、合図」「T、Tの」など、差し込み位置の直前40文字に同じ用語がある）。121行が当たり、879行が残った |
| 用語 | 学習用の辞書の語だけ。held-out、test-novel、novel-custom の語を除く（F4-sc と同じ `Vocabulary` と `check_rows`。違反0） |

| 合図 | 行 |
| --- | ---: |
| あ、違う | 121 |
| じゃなくて | 122 |
| あ、いや | 112 |
| いや | 111 |
| っていうか | 95 |
| ごめん、間違えた | 95 |
| 訂正で | 92 |
| いや、やっぱり | 67 |
| やっぱり | 64 |
| 計 | 879 |

F5-sc の材料は 116,293行（F4-sc の 115,414行＋型6の879行。train.jsonl の SHA-256 `802bd69b…`）。型2〜6の追加行は 686・1,000・1,200・1,000・879行、言い直しの印を持つ行は 24.22%（F4-sc は 23.64%）。実ASR・一覧・用語差し替え拡張のファイルは F4-sc と同じ。取り出しの監査（`audit_f2.py`、全153,071件）で、規則の不整合と一覧の上限違反は0件（[loader-audit.json](../../runs/selfcorrection-boundary/loader-audit.json)、[material-audit.json](../../runs/selfcorrection-boundary/material-audit.json)）。

### 品質（読んだ結果）

最終版の学習用100行（`random.Random(0)`）と評価用100行（全行）を読んだ。記録は [review.json](../../runs/selfcorrection-boundary/review.json)、見本は [added-examples.json](../../runs/selfcorrection-boundary/added-examples.json)。

| 版 | 集合 | 決まりに反する | 繰り返しと混ざる | 対応 |
| --- | --- | ---: | ---: | --- |
| 最初の版 | 学習用100行 | 0 | 4 | 繰り返しの中の位置を除く規則（直前40文字に同じ用語）と、直前に「やっぱり」がある文では合図を「やっぱり」に替えない規則を足して作り直した |
| 最初の版 | 評価用100行 | 0 | 6（ほかに「やっぱり」の重なり1） | 同上 |
| 最終版 | 学習用100行 | 0 | 0 | — |
| 最終版 | 評価用100行 | 0 | 0 | — |

- 5%を超えた型は無い。
- X は同じ分野の語を無作為に選ぶので、X と T の意味のつながりは弱い（例「データベースを.bash_profileに、っていうか、Auroraに移行することにしました」）。ほぼ全行がこの種類で、決まりには反しないので数えていない。
- 例（学習用）：「{えーと}、[[go generate\|ゴージェネレート]]の、いや、{えー}、[[WidgetKit\|ウィジェットキット]]の使い方、これ、ちょっと教えて。」→「WidgetKitの使い方、これちょっと教えて。」

## 3. 評価用 val-selfcorr の型6

- 100行。74行は val-selfcorr の型3と同じ元の文・同じ位置・同じ正解文から作った対（型3が置き換えなしで T を残すのに対し、型6は X を消す）。26行は、型3の対が繰り返しの中で使えなかった分を、val-selfcorr に使っていない val の文（評価のvalに使っていない行）から型3と同じ規則で位置を選んで作った。
- 既存の型1〜5の500行は変えず、型6は別の集合 `val-selfcorr-t6` にした（[val-selfcorr-t6-audit.json](../../runs/selfcorrection-boundary/val-selfcorr-t6-audit.json)）。
- 学習材料（F5-sc の116,293行）と正解文・話し言葉が一致する行は0。既存の val-selfcorr と話し言葉が一致する行も0（正解文は対の74行で型3と同じ）。
- 入力の作り方は val-selfcorr と同じ（`simulate_asr_noise` を行のidから決まる乱数で1回、補助ASRの文は無し、F3の辞書で上限48の一覧）。対象の用語がすべて一覧に入った行は97/100。
- F3b-sub-soup01 と F4-sc-soup01 も同じ入力で推論した。

## 4. 学習と比較

### 条件

| 項目 | 内容 |
| --- | --- |
| 材料 | F5-sc（F4-sc の train.jsonl 115,414行＋型6の879行。ほかのファイルは F4-sc と同じ） |
| 設定 | F4-sc・F3b-sub と同じ（`~/voiceime-work-f3b/train-env.sh` の引数で、`--train` と `--seed` だけを置き換え）。学習の記録（`train_summary.json`）の引数を F4-sc-s0 と比べ、違いは seed 0 が `train`・`output_dir`、seed 1 が `train`・`seed`・`output_dir` だけ（[args-diff.json](../../runs/selfcorrection-boundary/args-diff.json)） |
| seed | 0 と 1。キューの GPU1 で順に（seed 0 は 08:25〜11:26、seed 1 は 11:26〜14:22。GPU2 は本人の別プロジェクトが使っていたので使っていない） |
| best（内部val loss） | seed 0：step 9,568（0.1082、最終 step と同じ）、seed 1：step 8,750（0.1081）。最終 step 9,568（F4-sc は 9,512） |
| 平均 | 2本の best を0.5ずつ（`soup.py`、float32で計算、F4-sc-soup01 と同じ float32 で保存）→ F5-sc-soup01 |
| 比較 | 平均どうし：F5-sc-soup01 対 F4-sc-soup01（既定）対 F3b-sub-soup01。型6は旧2モデルも同じ入力で推論した |
| 採点 | これまでと同じ関数。先に F4-sc の記録（scores.json の F4-sc-soup01・F3b-sub-soup01 の全項目、bootstrap.json の F4-sc-soup01 − F3b-sub-soup01 の15区分すべて）をそのまま再現した。区間は行の復元抽出（2,000回、seed 0） |

推論で出力の長さの上限に達した行は、F5-sc-soup01 は全集合で0行。F4-sc-soup01 の型6で1行（valsc-t6-00085）、F5-sc-s0 と s1 の型6で各1行、F5-sc-s1 の add-custom で1行あった。

### 結果

| 集合 | 指標 | F3b-sub-soup01 | F4-sc-soup01（既定） | F5-sc-s0 | F5-sc-s1 | F5-sc-soup01 |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| val | 用語 /1,427 | 1,356 | 1,355 | 1,346 | 1,346 | 1,356 |
| val | CER | 2.57% | 2.68% | 2.87% | 3.05% | 2.66% |
| val | 言い直し行CER（203行） | 6.34% | 6.92% | 6.79% | 7.78% | 6.69% |
| val | 箇条書き行CER（84行） | 4.80% | 5.44% | 6.19% | 5.01% | 5.46% |
| val | 挿入 | 49 | 53 | 56 | 49 | 51 |
| val-custom | 対象語 /999 | 735 | 742 | 750 | 753 | 748 |
| val-custom | CER | 6.53% | 6.77% | 6.54% | 6.10% | 6.32% |
| add-custom | 対象語 /500 | 481 | 480 | 476 | 475 | 475 |
| add-custom | CER | 1.53% | 1.48% | 1.50% | 3.77% | 1.58% |
| val-selfcorr 型1〜5 | CER（500行） | 9.41% | 1.86% | 1.74% | 1.62% | 1.65% |
| val-selfcorr 型1〜5 | 完全一致 /500 | 168 | 406 | 404 | 404 | 417 |
| val-selfcorr 型6 | CER（100行） | 2.00% | 3.56% | 3.29% | 3.35% | 0.73% |
| val-selfcorr 型6 | 完全一致 /100 | 80 | 84 | 87 | 85 | 89 |
| test-novel（評価専用） | 用語 /500 | 428 | 428 | 404 | 416 | 424 |
| test-novel（評価専用） | CER | 3.13% | 3.05% | 3.89% | 3.38% | 3.06% |
| test-novel（評価専用） | 言い直し行CER（111行） | 5.74% | 5.17% | 6.13% | 5.90% | 5.26% |
| test-novel（評価専用） | 箇条書き行CER（50行） | 6.76% | 6.76% | 7.09% | 6.73% | 6.39% |
| test-novel（評価専用） | 挿入 | 41 | 43 | 52 | 44 | 46 |
| novel-custom（評価専用） | 対象語 /63 | 22 | 20 | 21 | 18 | 22 |
| novel-custom（評価専用） | CER | 9.64% | 9.90% | 10.43% | 10.37% | 10.27% |

F3b-sub-soup01 と F4-sc-soup01 の値は F4-sc の記録と同じ。F5-sc-s1 の add-custom 3.77% は、出力の長さの上限に達した1行による。

#### val-selfcorr の型ごと

値は CER ／ 完全一致 ／ 用語の回数の一致（正解文の各用語が出力に同じ回数だけある行）。各100行。

| 型 | F3b-sub-soup01 | F4-sc-soup01（既定） | F5-sc-s0 | F5-sc-s1 | F5-sc-soup01 |
| --- | --- | --- | --- | --- | --- |
| 1 語句の繰り返し | 1.12% / 91 / 99 | 0.93% / 93 / 99 | 1.05% / 92 / 99 | 1.27% / 89 / 99 | 0.93% / 92 / 99 |
| 2 言いかけの放棄 | 19.33% / 11 / 72 | 6.23% / 59 / 92 | 5.73% / 56 / 90 | 5.14% / 58 / 92 | 6.65% / 58 / 90 |
| 3 合図の後に続行（置き換えなし） | 9.24% / 38 / 48 | 1.53% / 78 / 93 | 1.80% / 76 / 92 | 1.39% / 80 / 95 | 1.26% / 82 / 95 |
| 4 フィラーに挟まれた言い直し | 8.37% / 28 / 78 | 1.67% / 85 / 99 | 1.01% / 90 / 97 | 1.07% / 88 / 97 | 0.51% / 94 / 99 |
| 5 言い直しに見える並列 | 9.39% / 0 / 0 | 0.37% / 91 / 100 | 0.37% / 90 / 97 | 0.41% / 89 / 97 | 0.32% / 91 / 99 |
| 6 置き換えのある合図（今回追加） | 2.00% / 80 / 92 | 3.56% / 84 / 96 | 3.29% / 87 / 96 | 3.35% / 85 / 97 | 0.73% / 89 / 98 |

型6の誤りの中身（[t6-and-classified.json](../../runs/selfcorrection-boundary/t6-and-classified.json)、[inspect_t6.py](../../runs/selfcorrection-boundary/inspect_t6.py)）：

| モデル | X を残した行 | 合図の語を残した行 | 編集数の合計 | 最大の1行 |
| --- | ---: | ---: | ---: | --- |
| F3b-sub-soup01 | 1 | 3 | 104 | 13 |
| F4-sc-soup01 | 0 | 1 | 185 | 135（valsc-t6-00085、「CUDAの環境構築で」を繰り返し続けた） |
| F5-sc-soup01 | 0 | 0 | 38 | 10（同じ valsc-t6-00085 で「CUDAの環境構築で」を2回書いた） |

- 事実：型6で X を残した行は3モデルとも0〜1行で、合成の型6では (a) の誤りはほとんど起きない。F4-sc − F3b-sub の型6の差は +1.56（−1.75〜+7.26）で、区間は0をまたぐ。
- 事実：valsc-t6-00085 を除くと、型6の編集数は F4-sc 50、F5-sc 28（参考。この除外は判断に使っていない）。

### CER差と95%区間

差はポイント（負なら左のモデルが良い）。どれも2本の重みの平均どうし。区間は評価行のばらつきだけを表し、学習のばらつきを含まない。「良・悪」は行ごとの編集数が減った・増えた行数。

| 集合・区分 | F5-sc − F4-sc | 良・悪 | F5-sc − F3b-sub | 良・悪 | 参考：F4-sc − F3b-sub | 良・悪 |
| --- | --- | ---: | --- | ---: | --- | ---: |
| val 全体 | −0.01（−0.26〜+0.23） | 61・57 | +0.09（−0.19〜+0.37） | 54・58 | +0.10（−0.13〜+0.33） | 56・60 |
| val 言い直し行 | −0.23（−1.20〜+0.65） | 20・15 | +0.35（−0.80〜+1.47） | 15・15 | +0.58（−0.25〜+1.38） | 11・16 |
| val 箇条書き行 | +0.02（−1.00〜+0.93） | 11・8 | +0.65（−0.26〜+1.65） | 7・9 | +0.63（−0.22〜+1.56） | 3・10 |
| val-custom | −0.45（−0.97〜+0.07） | 73・63 | −0.21（−0.68〜+0.28） | 82・64 | +0.24（−0.28〜+0.72） | 69・70 |
| add-custom | +0.09（−0.20〜+0.39） | 5・9 | +0.05（−0.27〜+0.37） | 8・11 | −0.05（−0.24〜+0.14） | 6・8 |
| val-selfcorr 型1〜5 | −0.22（−0.58〜+0.14） | 30・22 | −7.77（−8.61〜−7.01） | 292・6 | −7.55（−8.37〜−6.75） | 285・5 |
| 　型1 | 0.00（−0.19〜+0.17） | 1・2 | −0.20（−0.57〜+0.11） | 4・2 | −0.20（−0.50〜+0.07） | 4・1 |
| 　型2 | +0.42（−1.35〜+2.07） | 10・13 | −12.68（−15.47〜−10.20） | 69・0 | −13.10（−16.01〜−10.43） | 69・1 |
| 　型3 | −0.27（−1.01〜+0.42） | 7・4 | −7.98（−10.08〜−6.07） | 51・3 | −7.71（−9.81〜−5.83） | 49・0 |
| 　型4 | −1.16（−2.17〜−0.39） | 10・1 | −7.85（−9.72〜−6.31） | 68・1 | −6.69（−8.46〜−5.21） | 63・3 |
| 　型5 | −0.05（−0.26〜+0.12） | 2・2 | −9.07（−10.22〜−8.04） | 100・0 | −9.01（−10.14〜−7.96） | 100・0 |
| 　型6（今回追加） | −2.83（−8.19〜−0.08） | 7・2 | −1.27（−2.37〜−0.32） | 13・3 | +1.56（−1.75〜+7.26） | 9・4 |
| val-selfcorr 型1〜6（600行） | −0.66（−1.68〜−0.02） | 37・24 | −6.67（−7.41〜−5.97） | 305・9 | −6.01（−7.02〜−4.76） | 294・9 |
| test-novel 全体（評価専用） | +0.01（−0.33〜+0.32） | 36・39 | −0.08（−0.42〜+0.26） | 36・38 | −0.09（−0.38〜+0.25） | 36・33 |
| test-novel 言い直し行（評価専用） | +0.09（−0.73〜+0.99） | 11・11 | −0.48（−1.44〜+0.46） | 11・7 | −0.57（−1.34〜+0.18） | 12・8 |
| test-novel 箇条書き行（評価専用） | −0.36（−1.26〜+0.49） | 9・4 | −0.36（−1.86〜+1.23） | 7・4 | 0.00（−1.04〜+1.30） | 5・4 |
| novel-custom（評価専用） | +0.38（−0.43〜+1.43） | 8・6 | +0.63（−0.24〜+1.65） | 7・8 | +0.25（−0.42〜+1.04） | 6・8 |

参考列の F4-sc − F3b-sub は記録と同じ値（test-novel 全体は記録の −0.08 と端数の丸めで −0.09 と表示）。表は [make_tables.py](../../runs/selfcorrection-boundary/make_tables.py) で `scores.json` と `bootstrap.json` から書き出した。

![F5-sc と F4-sc・F3b-sub のCER差](../../figures/selfcorrection-boundary/cer-diff/cer-diff.png)

図：F5-sc-soup01 と比較先のCER差（ポイント、左ほど F5-sc が良い）。塗りつぶした四角は F5-sc − F4-sc（既定）、白抜きの三角は F5-sc − F3b-sub、どれも2本の重みの平均どうし。線は評価行の復元抽出（2,000回、seed 0）による95%区間。F4-sc との差は型6と型4だけが0から離れ、型6の区間は広い。点線より下は評価専用の集合。各条件 seed 0・1 の2本。

### 通常の val の悪化行（第1節の23行）での F5-sc

第1節で区分した23行の行ごとの編集数（F3b-sub → F4-sc → F5-sc、平均どうし）：

| 区分 | 行 | 編集数の合計 F3b-sub | F4-sc | F5-sc | F5-sc が F4-sc より減った行 |
| --- | ---: | ---: | ---: | ---: | ---: |
| (a) 置き換えのある合図で前を残した | 4 | 7 | 27 | 36 | 2（000103・000611） |
| 消し過ぎ | 6 | 7 | 55 | 35 | 4（001465・000157・001966・000471） |
| (b) 箇条書きの前後の語句 | 6 | 1 | 22 | 11 | 5 |
| 用語の表記の誤り | 5 | 26 | 51 | 33 | 4 |
| 型2の決まりと正解文の食い違い | 1 | 0 | 8 | 8 | 0 |
| フィラー | 1 | 3 | 5 | 5 | 0 |

- 事実：(a) の4行の合計は F5-sc で増えた。synth-val-000388 が 11 → 28編集（「EMDじゃなくて、」を残したまま、「ミーン」を mean Average Precision と書いた）。
- 推測：この23行は F4-sc が悪くなった行を選んだものなので、どのモデルでも平均への回帰で減りやすい。F5-sc の効果の大きさの証拠には使わない。

## 要確認

1. **既定を F5-sc-soup01 に切り替えるか。** 判断に使う集合で悪化側に偏った区分は無く、val-custom（−0.45）と val-selfcorr 型4（−1.16）は良い側にある。一方で、狙った (a) は通常の val で直ったと言えず、型6の改善は F4-sc の1行の暴走が大半。提案：切り替えない（F4-sc-soup01 のまま）。切り替える根拠を作るなら、本人の録音の言い直し8件で比べる（本人の録音はこの作業では扱っていない）。
2. **(a) の作り方。** 通常の val の (a) の行は、置き換え先が用語でない（「EMDじゃなくて、ミーンを」）、文をまたぐ（「…予定でした。いや、やっぱりUbuntuに」）、句単位（「重複を消す、じゃなくて、もっとシンプルに整理する」）の形で、用語どうしを入れ替える今回の型6とは違う。続けるなら、この形を教師LLMで作る必要がある（未検証）。
3. **(b) 箇条書きの前後の語句と、文ごとの言い直しの正解文。** 正解文の書き方が行ごとに揺れているので、学習例は作っていない。決めるには評価の正解文を直す判断が要る（研究上の評価の変更にあたる）。
4. **キューの割り当て先。** キューの常駐役は GPU1〜3 に割り当てるため、今回のジョブには GPU1・2 以外では何もせず失敗で終わる確認（`gpu-guard.sh`）を入れた（今回は GPU1 だけが割り当てられた）。常駐役の設定は変えていない。

## 重みと出力のパス（faculty）

| モデル | パス |
| --- | --- |
| F5-sc-soup01 | `~/voiceime-work-f5sc/formatter-models/F5-sc-soup01` |
| F5-sc-s0 | `~/voiceime-work-f5sc/formatter-models/F5-sc-s0/best`（final は `.../final`） |
| F5-sc-s1 | `~/voiceime-work-f5sc/formatter-models/F5-sc-s1/best` |

- 非有限値：学習2本の best と final（各752,393,024要素）、平均の F5-sc-soup01（保存後に読み直して検査）とも0件。[seed 0](../../runs/selfcorrection-boundary/checkpoint-audit-F5-sc-s0.json) · [seed 1](../../runs/selfcorrection-boundary/checkpoint-audit-F5-sc-s1.json) · [平均](../../runs/selfcorrection-boundary/soup-audit-F5-sc-soup01.json)
- 推論出力：`~/voiceime-work-f5sc/evaluation/<モデル>/inference/`（旧2モデルの型6の出力もここ。旧2モデルのほかの集合は既存の場所を読んだ）。
- 学習材料：`~/voiceime-work-f5sc/data/F5-sc/`、型6の行 `data/rules/{train,val}-t6.jsonl`、評価 `data/val-selfcorr-t6/`、悪化行の比較 `analysis/`。

[採点](../../runs/selfcorrection-boundary/scores.json) · [区間](../../runs/selfcorrection-boundary/bootstrap.json) · [学習の記録 seed 0](../../runs/selfcorrection-boundary/train_summary-F5-sc-s0.json) · [seed 1](../../runs/selfcorrection-boundary/train_summary-F5-sc-s1.json) · [進捗](../../runs/selfcorrection-boundary/PROGRESS.md)

## 実行場所と再現手順

faculty の `~/voiceime-work-f5sc/`。GPUはすべてキュー経由（型6の旧2モデルの推論、学習2本、平均の推論。すべて GPU1）。既存の作業場、データ、重み、予測は読むだけで書き換えていない。コードと小さい集計は [runs/selfcorrection-boundary/](../../runs/selfcorrection-boundary/) に同じものを置いた（ソースは faculty の `source/`、シェルは作業場の直下、ジョブは `jobs/`）。F4-sc の `build_rules.py` と `finalize_f4sc.py` は F4-sc の作業場から読み込む。

```bash
# faculty で実行する
cd ~/voiceime-work-f5sc
source ~/voiceime-work-f3b/score-env.sh
"$PY" source/dump_worse.py                       # 1. 悪化行の書き出し（区分は読んで classify.json に付けた）
python3 source/build_pairs.py                    # 2. 型6の行（data/rules/）
PYTHONPATH=$PWD/source:$PYTHONPATH "$PY" source/finalize_f5sc.py material   # 3. 材料と val-selfcorr-t6 の入力
(source ~/voiceime-work-f3custom/cpu-env.sh; PYTHONPATH=$PWD/source:$PYTHONPATH "$CPU_PY" source/finalize_f5sc.py lists)
bash audit-loader.sh                             #    取り出しの監査（CPU）
PYTHONPATH=$PWD/source:$PYTHONPATH "$PY" source/score_f5sc.py reproduce     #    F4-sc の記録の再現
cp jobs/19-f5sc-baseline-t6.sh jobs/20-f5sc-train-s0.sh jobs/21-f5sc-train-s1.sh ~/voiceime-queue/pending/
# 20・21 の完了後（CPU）
python3 source/compare_args.py F5-sc-s0 F5-sc-s1
PYTHONPATH=$PWD/source:$PYTHONPATH "$PY" source/audit_weights.py F5-sc-s0 F5-sc-s1
source ~/voiceime-work-asrft/f2/source/faculty-original.sh
CUDA_VISIBLE_DEVICES="" "$PY" source/soup.py $PWD/formatter-models/F5-sc-soup01 $PWD/formatter-models/F5-sc-s{0,1}/best
cp jobs/22-f5sc-soup01-eval.sh ~/voiceime-queue/pending/
# 22 の完了後
source ~/voiceime-work-f3b/score-env.sh; PYTHONPATH=$PWD/source:$PYTHONPATH "$PY" source/score_f5sc.py
"$PY" source/inspect_t6.py
```

| ファイル | 役割 |
| --- | --- |
| [dump_worse.py](../../runs/selfcorrection-boundary/dump_worse.py)・[classify.json](../../runs/selfcorrection-boundary/classify.json) | 悪化行の書き出しと、読んで付けた区分 |
| [build_pairs.py](../../runs/selfcorrection-boundary/build_pairs.py) | 型6の行を、型3の行と同じ元の文・位置から規則で作る |
| [finalize_f5sc.py](../../runs/selfcorrection-boundary/finalize_f5sc.py) | F5-sc の材料、val-selfcorr-t6 の入力と一覧、重なりの検査 |
| [audit-loader.sh](../../runs/selfcorrection-boundary/audit-loader.sh) | 学習時の取り出しの監査（F4-sc と同じ `audit_f2.py`） |
| [train-f5sc.sh](../../runs/selfcorrection-boundary/train-f5sc.sh)・[eval-f5sc.sh](../../runs/selfcorrection-boundary/eval-f5sc.sh)・[gpu-guard.sh](../../runs/selfcorrection-boundary/gpu-guard.sh) | 学習（F3b-sub の引数の `--train` と `--seed` だけを置換）、評価7集合の推論、GPU1・2 以外を使わない確認 |
| [compare_args.py](../../runs/selfcorrection-boundary/compare_args.py)・[audit_weights.py](../../runs/selfcorrection-boundary/audit_weights.py)・[soup.py](../../runs/selfcorrection-boundary/soup.py) | 引数の比較、重みの検査、平均（F4-sc と同じ処理） |
| [score_f5sc.py](../../runs/selfcorrection-boundary/score_f5sc.py)・[inspect_t6.py](../../runs/selfcorrection-boundary/inspect_t6.py)・[make_tables.py](../../runs/selfcorrection-boundary/make_tables.py) | 採点と区間（記録を再現してから）、型6の誤りの中身、表の書き出し |
| [jobs/](../../runs/selfcorrection-boundary/jobs/) | キューに置いたジョブ（19〜22） |

図は [figures/.work/selfcorrection-boundary/cer-diff/plot.py](../../figures/.work/selfcorrection-boundary/cer-diff/plot.py) で `runs/selfcorrection-boundary/bootstrap.json` から描いた（F4-sc と同じく、faculty の既存の環境 `~/voiceime-work-tts/Irodori-TTS/.venv` の matplotlib で実行。新しいインストールはしていない）。

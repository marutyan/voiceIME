# 整形モデルに慣習読みと新規語を学習させる F3-custom（2026-11-25）

**補助ASRは元のQwen3-ASR 0.6Bのまま、整形モデルだけを追加の学習材料で学び直したF3-customは、慣習読みの対象語をval-customで571→714/999、add-customで362→487/500に増やした。一方、初見語のnovel-customは19→19/63で変わらず、通常のvalとtest-novelは悪化した。** valは用語1,350→1,341/1,427・CER 2.66%→3.06%（差 +0.39ポイント、95%区間 +0.09〜+0.70）、test-novelは412→405/500・3.36%→3.85%（+0.49、+0.05〜+0.92）。どちらも、これまでの判定に使ってきたばらつきの幅（用語6語・CER 0.30ポイント）を超える。悪化は箇条書きの行で大きい（valとtest-novelとも +1.64ポイント）。

- 比較対象は、FULL-scratchに同じ辞書（頭字語の規則だけが根拠の読みを除いた統合辞書）を与えた評価。辞書から規則の読みを外しても、FULL-scratchの値は既報とほぼ同じだった（val 1,349→1,350、CER 2.68%→2.66%。他は同値）。
- 増えた対象語は学習した語に限られる。add-customの500語はすべてadd-trainにある語で（文は別）、val-customも学習済みの語を対象にしている。学習に無いnovel-customは増えなかった。
- 通常文の悪化の原因は調べていない。推測：追加した add-train 29,993行は短い教師文（平均26.5文字）で、言い直し・箇条書き・フィラーを1行も含まない。学習材料に占める割合が、言い直しで23.9%→18.4%、箇条書きで9.7%→7.7%に下がった。
- seed 0 の1回の学習。

F3-customのbest重みはfacultyの `~/voiceime-work-f3custom/formatter-models/F3-custom/best`（step 10,250）。本人の録音は扱っていない。

## 結果

### 慣習読みの専用評価

上限48、補助ASRは元のQwen。「対象語」は読みを替えて発音させた語の厳密一致。「一覧」は対象語が上限48の用語一覧に入った行数で、整形モデルに依らない。

| 集合 | 行 | 一覧に入った数 | FULL-scratch 対象語 | F3-custom 対象語 | 差 | F3だけ正答・FULLだけ正答 | FULL-scratch CER | F3-custom CER |
| --- | ---: | ---: | ---: | ---: | ---: | --- | ---: | ---: |
| val-custom | 999 | 562 | 571 | 714 | +143 | 174・31 | 11.23% | 7.26% |
| novel-custom | 63 | 22 | 19 | 19 | 0 | 2・2 | 11.94% | 11.22% |
| add-custom | 500 | 404 | 362 | 487 | +125 | 126・1 | 8.82% | 1.29% |

| 集合 | 一覧の内外 | 行 | FULL-scratch | F3-custom |
| --- | --- | ---: | ---: | ---: |
| val-custom | 一覧あり | 562 | 486 | 522 |
| val-custom | 一覧なし | 437 | 85 | 192 |
| add-custom | 一覧あり | 404 | 354 | 396 |
| add-custom | 一覧なし | 96 | 8 | 91 |

- 増えた分の多くは、一覧に対象語が無い行で生じた（val-custom +107、add-custom +83）。一覧に頼らず、学習で覚えた表記を書いている。
- val-customの内訳：既存のvalの文180行は124→143、教師で補った文819行は447→571。
- CERの差はval-custom −3.97ポイント（−4.84〜−3.18）、add-custom −7.53（−8.93〜−6.23）、novel-custom −0.73（−3.52〜+1.49）。

### 通常の評価

上限48、補助ASRは元のQwen、同じF3の辞書。括弧内は、行の復元抽出（2,000回、seed 0）によるCER差の95%区間（ポイント）。挿入は、発話に表記も読みも無い用語が出力に現れた回数。

| 集合 | 指標 | FULL-scratch（第2回の辞書・既報） | FULL-scratch（F3の辞書） | F3-custom | 差 |
| --- | --- | ---: | ---: | ---: | --- |
| val | 用語 /1,427 | 1,349 | 1,350 | 1,341 | −9 |
| val | CER | 2.68% | 2.66% | 3.06% | +0.39（+0.09〜+0.70） |
| val | 言い直し行CER（203行） | 6.31% | 6.30% | 7.46% | +1.16（−0.11〜+2.52） |
| val | 箇条書き行CER（84行） | 5.05% | 4.90% | 6.54% | +1.64（+0.42〜+2.93） |
| val | 挿入 | 49 | 49 | 52 | +3 |
| test-novel | 用語 /500 | 412 | 412 | 405 | −7 |
| test-novel | CER | 3.36% | 3.36% | 3.85% | +0.49（+0.05〜+0.92） |
| test-novel | 言い直し行CER（111行） | 6.04% | 6.06% | 6.49% | +0.43（−0.52〜+1.45） |
| test-novel | 箇条書き行CER（50行） | 6.03% | 6.06% | 7.70% | +1.64（+0.18〜+3.37） |
| test-novel | 挿入 | 40 | 40 | 42 | +2 |

行ごとの比較（良・悪・同じ）は、valで77・90・833、test-novelで51・64・385。内部val loss（元のQwenの文、970件）のbestは、FULL-scratchの0.1054（step 7,750）に対し0.1110（step 10,250）だった。悪化した行は読んでいない。

[採点](../../runs/formatter-custom/scores.json) · [区間](../../runs/formatter-custom/bootstrap.json)

## 条件

| 項目 | F3-custom |
| --- | --- |
| 補助ASR | 元のQwen3-ASR 0.6B（学習・評価とも）。ASRFT-bの仮説は使わない |
| 学習材料 | FULL-scratchの学習行95,931行（そのまま）＋train-custom 6,357行＋add-train 29,993行＝132,281行。用語差し替えの拡張36,778行はFULL-scratchと同じファイル |
| 学習設定 | FULL-scratchと同じ。Qwen3.5-0.8Bから全層、学習率2e-5、2 epoch、batch 16×勾配蓄積2、最大長1,024、一覧の上限20・drop 0・混ぜる語最大8、補助ASRのノイズ1.0・句読点の加工0.5、seed 0。step数は8,296→10,568 |
| bestの選び方 | FULL-scratchと同じ内部val 970件（元のまま）のlossを250 stepごと。custom の行は内部valへ足していない |
| 学習コード | F2と同じ `asrft/f2/source/train_fix.py`（FULL-scratchのコードと、一覧の上限を行ごとに変える処理だけが違い、本条件では効かない） |
| 評価 | 上限48、元のQwen、F3の辞書。整形モデル以外の入力は第2回の評価と同じ |

### 辞書

第2回の統合辞書から、頭字語の規則だけが根拠の読みのうち選択用の85件（既存語の慣習読み66件、新規表記19件）を外した。WDIC由来の読みは入れていない。[辞書の監査](../../runs/formatter-custom/dictionary-audit.json)

| ファイル（faculty `~/voiceime-work-f3custom/data/`） | 件数 |
| --- | --- |
| `glossary-custom-readings-f3.jsonl`（既存語の慣習読み、選択専用） | 1,702語・1,783読み（読みが残らない62語は行ごと外した） |
| `glossary-v3-additions-f3.jsonl`（新規表記） | 4,630語・4,122読み。読みが無く表記だけの語586語（第2回から576語、今回の除外で `ATA`、`UNDO` など10語） |
| `training-glossary-f3.jsonl`（学習時に混ぜる語の元） | 29,608語。FULL-scratchの用語集24,978語（v1・v2からheld-outを除いたもの）に新規表記を足し、慣習読みを読みの後ろに続けた |

評価時の基準辞書はtest-novelの `glossary-v1.jsonl` と `glossary-v2.jsonl`。上の2ファイルと合わせ、第2回と同じ規則（新規表記は後回し、慣習読みは選択専用）で選ぶ。

### 学習材料の作り方

| 段 | 内容 | 件数 |
| --- | --- | ---: |
| 除外 | 頭字語の規則だけが根拠の読みで合成したtrain-customの行（`rule_only_reading_ids`） | 127 |
| 除外 | Haasの仮説が空のadd-trainの行 | 7 |
| 除外 | 抜き取りで明らかな誤りだった表記を対象にした行（`Ti''k''Z` 12行。`EAGAIN` の行はすべて上の127行に含まれる） | 12 |
| 一覧 | 第2回の学習材料の一覧をF3の辞書で選び直した（上限20、Haas初回＋元のQwenの文） | 36,350 |
| 区間採否 | ヒント（一覧の先頭16語）が変わった行だけ、Haasの2回目と区間の採否をやり直した。採否後の文が変わったのは56行 | 633 |
| 正解文 | train-customのomitted語を持つ573行に、FULL-scratchと同じfix1の規則を当てた。表記へ書き換え451行、読みのまま122行 | 573 |

- 第2回の `formatter-glossary.jsonl` は、FULL-scratchと同じ規則（上限20、同じ選択の入力）で作られていた。元の辞書で選び直すと全36,496行で一致した。違う点は2つあり、どちらも依頼の条件に合わせたもの：(1) 辞書に慣習読みと新規表記が入り、一覧の読みに慣習読みが続く。(2) 本条件では規則の読みを外したため、一覧が変わる行が5,920行あった（多くは一覧の語の読みが1つ減っただけ）。
- 学習行の `glossary`（学習コードが正解語の判定に使う一覧）は、FULL-scratchの形式に合わせて元の正解の一覧を使い、対象語には発音させた読みを足した。
- 学習時の取り出しを全169,059行で監査し、fix1の規則の不整合と一覧の上限違反は0件だった。[学習材料の監査](../../runs/formatter-custom/material-audit.json) · [取り出しの監査](../../runs/formatter-custom/loader-audit.json)
- test-novelの語は、追加行の正解文・区間採否後の文・一覧のどれにも無いことを確かめた。

### 評価入力と比較対象

第2回の統合辞書の一覧は、評価5集合・学習2集合の全行で元の辞書から再現した。F3の辞書でHaasのヒントが変わったのは、val-custom 1行、novel-custom 1行、add-custom 2行で、再認識しても採否後の文は変わらなかった。通常のvalとtest-novelは、第2回と同じく保存済みの採否後の文を固定し、一覧だけを選び直す（val 242行、test-novel 150行で一覧が変わった）。FULL-scratchも同じ入力で推論し直した。採点は、第2回の保存済み出力から既報値（1,349・2.68%、412・3.36%、571・19・362、一覧562・22・404）を再現してから行った。[一覧の再現と変化](../../runs/formatter-custom/selection-check.json) · [再認識](../../runs/formatter-custom/haas-rerun-summary.json)

最良と最終の重み（各752,393,024要素）をCPUで検査し、非有限値は0件だった。[重みの監査](../../runs/formatter-custom/checkpoint-audit.json) · [学習の記録](../../runs/formatter-custom/train_summary.json)

## val-customで一覧に入らない理由

第2回の辞書で、対象語が上限48の一覧に入らなかった437/999行を、上から順に分類した。「得点」は選択の照合で使う一致率（0〜100、しきい値75）で、選択専用の読みも通常の読みと同じあいまい照合にした場合の値。

| 分類 | 行 | 中身 |
| --- | ---: | --- |
| c 辞書に合成した読みが無い | 289 | 同音のため選択用から外した読み：別の用語166、一般語60、両方53、記録なし10。うち174行は補助ASRかHaasが読みを仮名のまま書いていた |
| b2 選択専用の読みは完全一致しか見ない | 49 | 通常の読みと同じあいまい照合なら75以上 |
| b3 しきい値の直下 | 35 | 得点60以上75未満 |
| b1 得点75以上なのに入らない | 19 | 上限48からの押し出し4、頻出n-gramを索引から引かないため候補に上がらない15 |
| a 仮説の読みが辞書の読みと離れている | 45 | 得点60未満。HaasとQwenとも漢字や別の語38、片方が判定不能4、両方判定不能3 |

437行の得点の分布は、0が79、1〜39が49、40〜49が33、50〜59が71、60〜69が81、70〜74が27、75以上が97。区間が仮名だった行で合成した読みとの正規化編集距離を見ると、一致がHaas 154行・Qwen 142行、0.2以下が14・13行、0.4以下が20・28行、それ以上が8・19行。漢字に書かれた区間は、読みへ変換する道具が環境に無く、距離を測っていない。

| 分類 | 例（表記・合成した読み → Haas ／ Qwen。判定不能は対象語の区間を特定できなかったもの） |
| --- | --- |
| c | `Node.js` ノード → ノード ／ ノード、`SELU` セルー → 判定不能 ／ セル、`TypeScript` ティーエス → ts ／ 判定不能、`Firebase Cloud Messaging` エフシーエム → fcm ／ 判定不能、`MR` マージリクエスト → マージリクエスト ／ マージリクエスト |
| b2 | `AAAI` トリプルエーアイ → トリプルai ／ トリプルエイ、`Cloud SQL` クラウドシークェル → 判定不能、`pyenv` パイエンブ → パイエン部 ／ Python 部、`ViT-Large` ヴィットラージ → ビットラージ ／ ビットラージ、`MySQL` マイシークェル → マイシーケル ／ マイシーケル |
| b3 | `cuDNN` クーディーエヌエヌ → qdn ／ Q D N N、`chown` チョウン → 長音 ／ チョン、`QTimer` キュータイマー → 旧タイマ ／ 球対馬、`Path MTU Discovery` パスエムティーユー → パスmtu ／ パス M T U、`jwt-go` ジェイダブリューティーゴー → jwt号 ／ JWT五 |
| b1 | `E2E` エンドトゥエンド → endoend ／ エンドtoエンド、`Vue.js` ヴュージェイエス → bujs ／ ビュー J S、`Azure Database for MySQL` → agerデータベース/4/ck ／ Azure データベースフォーマットシーケル、`pptx` ピーピーピーエックス → pppx ／ PPPX、`Vitest` ヴィテスト → リテスト ／ ビテスト |
| a | `YOLOv8` ヨロエイト → 鎧糸 ／ 判定不能、`chown` チョウン → ちょん。う ／ ジョン。う、`IJCAI Oral` イジカイオーラル → 維持会オーラル ／ 意地回転、`IJCAI` イジカイ → 理事会 ／ 判定不能、`Azure SQL Database` アズールエスキューエル → azorsql ／ Azure SQL |

### 選択の規則を変えた場合の見積もり

実装はしていない。同じ入力で一覧を選び直し、val-customの包含数と、通常のval 1,000発話への影響を数えた。

| 変更 | val-custom 包含 /999 | 拾える・落ちる | 通常のval：一覧に入る正解用語 /1,427 | 通常のval：正解でない語の数（1発話平均） |
| --- | ---: | --- | ---: | ---: |
| 現在 | 562 | — | 1,304 | 35.27 |
| 同音で外した読みも選択専用の読みに足す | 708 | +146・−0 | 1,307 | 35.37 |
| 選択専用の読みも通常の読みと同じあいまい照合 | 609 | +48・−1 | 1,307 | 35.33 |
| しきい値75→70 | 577 | +16・−1 | 1,323 | 38.03 |
| しきい値75→65 | 586 | +30・−6 | — | — |
| しきい値75→60 | 598 | +47・−11 | — | — |
| 上限48→64 ／ 96 | 565 ／ 569 | +3・−0 ／ +7・−0 | — | — |
| 頻出n-gramの切り捨てをやめる | 562 | +30・−30 | — | — |
| 同音の読み＋あいまい照合＋しきい値70 | 798 | +243・−7 | 1,327 | 38.44 |

- いちばん効くのは、同音のため選択用から外した読みを戻すこと（+146）。val-customの文は、この読みでも合成しているため、包含の上限が562付近で止まっている。通常のvalへの影響は小さいが、同音の一般語（例：ノード）を話した発話で一覧に語が増える影響は測っていない。
- 頻出n-gramの切り捨てをやめると、302/999行で一覧が48語に達しているため、拾う語と押し出される語が同数になる。
- 漢字や別の語に書かれた45行（`IJCAI`→理事会など）は、選択の規則では拾えない。

[分類と見積もり](../../runs/formatter-custom/val-custom-summary.json) · [通常のvalへの影響](../../runs/formatter-custom/selection-cost-val.json)

## 要確認

- 通常のvalとtest-novelの悪化（CER +0.39・+0.49ポイント、用語 −9・−7語）を許容するか。add-trainの短い教師文で言い直し・箇条書きの割合が下がったことが原因という推測は確かめていない。確かめるなら、add-trainの行数を減らすか、言い直しを含む教師文に替えて学習し直す。
- 一覧に慣習読み・新規表記が入るのは追加行だけで、FULL-scratchの95,931行の一覧は元の辞書のまま（ヒントが変わり、Haasの再認識が要るため）。学習時に混ぜる語の元は統合辞書に広げた。
- 学習時に混ぜる語の元（`training-glossary-f3.jsonl`）は、学習コードが選択専用の読みを扱えないため、慣習読みを通常の読みの後ろに入れた。音声の無い学習行（29,442行）で学習中に一覧を作るときだけ、慣習読みが通常の読みと同じ照合になる。
- `Ti''k''Z` の表記は辞書に残っている（今回の除外は学習行だけ）。

## 実行場所と再現手順

facultyの `~/voiceime-work-f3custom/`。GPUはキューが割り当てた1枚（Haas再認識と学習はGPU2、FULL-scratchの推論はGPU1）。既存のデータ、予測、重みは読むだけで書き換えていない。コードと小さい集計は [runs/formatter-custom/](../../runs/formatter-custom/) に同じものを置いた。進捗は [PROGRESS.md](../../runs/formatter-custom/PROGRESS.md)。

```bash
# faculty で実行する
cd ~/voiceime-work-f3custom
source cpu-env.sh
$CPU_PY source/build_dict.py          # 辞書3ファイル（data/）
$CPU_PY source/check_selection.py     # 一覧の再現確認とF3の一覧（data/selection/）
cp jobs/50-f3custom-haas.sh ~/voiceime-queue/pending/   # ヒントが変わった行のHaas再認識（GPU）
$CPU_PY source/build_material.py      # 学習材料（data/train/）
$CPU_PY source/prepare_eval.py        # 評価入力（evaluation/inputs/）
source train-env.sh
CUDA_VISIBLE_DEVICES="" "$PY" "$F2/source/audit_f2.py" "$data/loader-audit.json" --output-dir logs/audit-model-unused "${ARGS[@]}"
cp jobs/51-f3custom-train.sh jobs/52-f3custom-eval-full.sh ~/voiceime-queue/pending/   # 学習と推論（GPU）
source score-env.sh
"$PY" source/score_f3.py              # 採点（evaluation/scores.json）
"$PY" source/bootstrap_f3.py          # CER差の区間（evaluation/bootstrap.json）
"$PY" source/audit_weights.py         # 重みの検査
source cpu-env.sh
$CPU_PY source/analyze_val_custom.py  # 一覧に入らない理由（data/analysis/）
$CPU_PY source/selection_cost.py      # 規則変更の通常valへの影響
```

シェルの環境は1行ずつ切り替える（`cpu-env.sh` は慣習読みの第2回のコード、`train-env.sh` と `score-env.sh` はFULL-scratchのコードを読む）。

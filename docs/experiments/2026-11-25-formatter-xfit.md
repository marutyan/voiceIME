# 追加学習した補助ASRに合わせた整形LLMの学習（2026-11-25）

**交差で作った補助ASRの仮説で学び直したF2-xfitは、上限48語でtest-novelが410→426/500語（+16語）、CERが3.34%→3.03%（−0.31ポイント）になった。** valは1,367→1,371/1,427語（+4語）、CER 2.68%→2.63%でばらつきの範囲。基準は「ASRFT-b＋元の整形LLM（FULL-scratch）」。test-novelの改善は、補助ASRに正しい表記が出なかった294語で生じた（209→224語）。

- 交差の効果：補助ASR自身が学習音声を認識した仮説で学んだF2-selfは、test-novelが364/500語（基準−46語）、val CERが3.13%（+0.45ポイント）に悪化した。学習時の上限が同じ20語のF2-xfitと比べると、test-novelで62語少なく、CERが0.90ポイント高い。「見た音声の正確すぎる仮説」で学ぶと整形LLMが仮説を信じすぎる、という見立てと合う。
- 一覧上限を混ぜる効果：学習時の上限を20／32／48から選んだF2-xfit-capは、上限48の運用でもF2-xfitよりtest-novelが11語少なかった（415語）。長い一覧に慣れさせる利点は見えなかった。
- 慣習読みの評価では、val-customの慣習読み追加辞書で対象語が39→34/56語に減り、CERは7.60%→6.70%に下がった。件数が少なく、ばらつきの幅は不明。
- いずれも seed 0 の1回の学習。判定には前回の再学習で得たばらつきの幅（用語6語・CER 0.30ポイント）を使った。test-novelのCER差 −0.31ポイントは、この幅をわずかに超えただけ。

本人の録音は扱っていない。PMはF2-xfit-capを本人の録音で測定済みで、F2-xfitは未測定。F2-xfitのbest重みはfacultyの `~/voiceime-work-asrft/f2/formatter-models/F2-xfit/best`（step 7,750）。

## 結果

### 全体評価

評価入力（Haas初回、ASRFT-bの仮説、採否後の文、上限20／32／48の一覧）は前回のASRFT-b評価と全行同じで、整形LLMだけを替えた。

| 上限 | 条件 | val用語 /1,427 | val CER | test-novel用語 /500 | test-novel CER |
| ---: | --- | ---: | ---: | ---: | ---: |
| 20 | 基準 | 1,375 | 2.55% | 395 | 3.60% |
| 20 | F2-self | 1,364 | 3.03% | 363 | 4.15% |
| 20 | F2-xfit | 1,374 | 2.59% | 403 | 3.43% |
| 20 | F2-xfit-cap | 1,371 | 2.80% | 399 | 3.50% |
| 32 | 基準 | 1,373 | 2.57% | 410 | 3.39% |
| 32 | F2-self | 1,360 | 3.11% | 371 | 3.87% |
| 32 | F2-xfit | 1,374 | 2.56% | 421 | 3.09% |
| 32 | F2-xfit-cap | 1,371 | 2.79% | 410 | 3.34% |
| 48 | 基準 | 1,367 | 2.68% | 410 | 3.34% |
| 48 | F2-self | 1,362 | 3.13% | 364 | 3.93% |
| 48 | F2-xfit | 1,371 | 2.63% | 426 | 3.03% |
| 48 | F2-xfit-cap | 1,369 | 2.85% | 415 | 3.30% |

- F2-xfitは全上限でtest-novelが基準を上回った（+8、+11、+16語）。上限32と48のCER差は−0.30と−0.31ポイント。valの用語とCERは全上限でばらつきの範囲。
- F2-selfは全上限でtest-novelが32〜46語少なく、val CERが0.45〜0.54ポイント高い。
- F2-xfit-capは全上限で、基準との差がばらつきの範囲だった。上限20のval CERは+0.25ポイント。

### 発話にない用語の挿入と言い直し

上限48。挿入は、評価時の一覧またはmanifestの用語集にある語のうち、発話に表記も読みも無い語が出力に現れた回数。言い直しは `self_correction` タグの行（val 203行、test-novel 111行）で、正解文との完全一致数と行のCER。

| 条件 | val挿入 | test-novel挿入 | val言い直し一致 /203 | val言い直しCER | test-novel言い直し一致 /111 | test-novel言い直しCER |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 基準 | 60 | 72 | 132 | 6.52% | 64 | 6.33% |
| F2-self | 58 | 85 | 128 | 8.20% | 55 | 7.34% |
| F2-xfit | 52 | 56 | 133 | 7.19% | 67 | 5.81% |
| F2-xfit-cap | 53 | 64 | 131 | 7.38% | 68 | 6.10% |

F2-xfitは挿入がval −8回、test-novel −16回だった。valの言い直し行のCERは3条件とも基準より高い（F2-xfitで+0.67ポイント）。完全一致数はF2-self以外ほぼ同じで、CERの差がどの誤りから来るかは未分析。

### 区分（タグ）別

上限48。各欄は用語の正答数・行のCER。1行が複数のタグを持つため、区分の合計は全体と一致しない。`no_change` の行に用語は無い。

| 集合 | 区分 | 行 | 用語 | 基準 | F2-self | F2-xfit | F2-xfit-cap |
| --- | --- | ---: | ---: | --- | --- | --- | --- |
| val | タグなし | 475 | 793 | 770・1.83% | 764・1.97% | 768・1.68% | 771・1.72% |
| val | self_correction | 203 | 250 | 227・6.52% | 226・8.20% | 228・7.19% | 227・7.38% |
| val | instruction_like | 123 | 209 | 201・3.18% | 203・3.78% | 203・3.16% | 201・3.44% |
| val | english_phrase | 95 | 145 | 138・2.47% | 136・2.18% | 138・1.98% | 137・2.18% |
| val | list | 84 | 148 | 142・4.99% | 142・6.68% | 143・5.44% | 142・6.44% |
| val | no_change | 99 | 0 | −・0.35% | −・0.32% | −・0.25% | −・0.30% |
| test-novel | タグなし | 280 | 280 | 233・2.04% | 208・2.46% | 241・1.83% | 231・2.06% |
| test-novel | self_correction | 111 | 111 | 83・6.33% | 72・7.34% | 88・5.81% | 87・6.10% |
| test-novel | english_phrase | 62 | 62 | 48・4.23% | 43・4.35% | 47・4.15% | 49・3.48% |
| test-novel | instruction_like | 58 | 58 | 48・2.82% | 44・3.57% | 50・2.26% | 50・2.39% |
| test-novel | list | 50 | 50 | 43・6.30% | 38・6.91% | 44・6.42% | 45・6.21% |

F2-xfitのtest-novelの+16語は、タグなし+8語、言い直し+5語など複数の区分にまたがる。F2-selfとF2-xfit-capでは、list行のval CERが基準より1.4〜1.7ポイント高い。

### 補助ASRの表記の有無による正答数

上限48。補助ASR（ASRFT-b）の仮説に正解用語の表記があったかで、整形後の正答数を分けた（出現数単位）。

| 集合 | 補助ASRの表記 | 用語数 | 基準 | F2-self | F2-xfit | F2-xfit-cap |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| val | あり | 1,257 | 1,239 | 1,242 | 1,239 | 1,239 |
| val | なし | 170 | 128 | 120 | 132 | 130 |
| test-novel | あり | 206 | 201 | 202 | 202 | 201 |
| test-novel | なし | 294 | 209 | 162 | 224 | 214 |

条件による差は、ほぼ補助ASRに表記が無かった語で生じた。推測：F2-selfは学習中に補助ASRがほぼ常に正しい表記を出していたため、補助ASRに無い語を一覧やHaasの文から補う学習が弱くなった。[手掛かりごとの集計](../../runs/asr-ft/f2/error-cues.json)

### 誤りの内訳

上限48の未正答（出現数）。分類は表の上から順に当てはめた。表記の揺れは、大小文字・文字幅・空白をそろえると一致したもの。「採否後の文」はHaasの2回目と区間の採否を経て整形LLMに渡す文。

| 集合 | 分類 | 基準 | F2-self | F2-xfit | F2-xfit-cap |
| --- | --- | ---: | ---: | ---: | ---: |
| val | 表記の揺れ | 4 | 5 | 3 | 2 |
| val | 一覧あり・採否後の文に表記あり | 15 | 18 | 12 | 14 |
| val | 一覧あり・採否後の文に表記なし・補助ASRに表記あり | 8 | 5 | 11 | 10 |
| val | 一覧あり・採否後の文に表記なし・補助ASRに表記なし | 11 | 17 | 9 | 11 |
| val | 一覧なし | 22 | 20 | 21 | 21 |
| val | 合計 | 60 | 65 | 56 | 58 |
| test-novel | 表記の揺れ | 5 | 14 | 2 | 6 |
| test-novel | 一覧あり・採否後の文に表記あり | 10 | 25 | 6 | 9 |
| test-novel | 一覧あり・採否後の文に表記なし・補助ASRに表記あり | 3 | 2 | 3 | 3 |
| test-novel | 一覧あり・採否後の文に表記なし・補助ASRに表記なし | 39 | 60 | 30 | 34 |
| test-novel | 一覧なし | 33 | 35 | 33 | 33 |
| test-novel | 合計 | 90 | 136 | 74 | 85 |

- 一覧に無い語（val 20〜22、test-novel 33〜35）は、整形LLMを替えても減らない。補助ASRにも表記が無く、整形LLMに手掛かりがない。
- F2-xfitで減ったのは、一覧に表記があり入力の文には無い語（test-novel 39→30）と、入力の文に表記があるのに出力で崩した語（10→6）。
- F2-selfは、入力の文に表記があるのに崩した語がtest-novelで25、表記の揺れが14と多い。

[区分別・内訳・入れ替わりの集計](../../runs/asr-ft/f2/breakdown-xfit.json)

### F2-xfitと基準で入れ替わった語

上限48で正誤が変わった用語の出現。test-novelは基準だけ正答7、F2-xfitだけ正答23。valはそれぞれ14と18。上限20では test-novel 9と17、val 15と14。上限32では test-novel 8と19、val 13と14。括弧内は誤った側の出力で、正解文との文字の対応から機械的に推定した区間（空は区間を特定できなかったもの）。印 \* は補助ASRの仮説に正しい表記があった語。

test-novel、基準だけ正答（F2-xfitの出力）：Alexa Skills Kit（Alibaba Skills Kit）、KD（CAD）、Apple T2\*（空）、Cortex-M4（Cortex-M）、Oura Ring（Aurora Ring）、Sass Migrator（sass-migrate）、Apache NiFi（App Throttling）。

test-novel、F2-xfitだけ正答（基準の出力）：ROC-AUC（ROC）、Codable（C.double）、UITapGestureRecognizer\*（UIGestureRecognizer）、includeSubDomains（includeSubdomains）、Google Kubernetes Engine（google-kubernetes-engine）、H100 NVL（H.265）、Vault PKI（Vault API）、derive_more（derived_more）、HTTP/1.1（HTTPie）、YUV 4:4:4（YUV 4:2:0）、ROUGE-1（RoUGE-1）、Omron（OmniParse）、TextVQA（Text-to-VQA）、bevy_render（bevy-render）、FSR 4（FSR-4）、Google Cloud Tasks（google-cloud-tasks）、Linear Non-Gaussian Acyclic Model（空）、CrowdStrike Falcon（Cloudflare Falcon）、void\*（Point-to-Point）、Google APIs\*（空）、ApexCharts（Apex Charts）、tmux window（ntermux window）、X-Ray Segments（X-Ray Subsegment）。

val、基準だけ正答（F2-xfitの出力）：GroupNorm（Group Normalization）、NATS（NET）、DVC（DVG）、PaLM（Perm）、NAS\*（NestJS）、C#\*（C）、systemd\*（空）、Direct Connect\*（やっぱり）、TLS\*（TRS）、C#\*（C.void_p）、Dice\*（台数）、Pub/Sub\*（空）、TFLite（TensorFlow Lite）、Fragment\*（空）。

val、F2-xfitだけ正答（基準の出力）：BiFPN\*（空）、GitHub\*（GitLab）、Yarn\*（空）、BookCorpus\*（空）、Cloud Storage（クラウドストレージ）、WebAssembly（Wasm）、Sequelize（- secrets）、styled-components（style.css）、K8s\*（直接検閲）、ML（エムエル）、PSNR\*（Unsupervised）、MAC（Mac）、cuBLAS（QGIS）、HDD\*（エイチディーエム）、REST API（Rust API）、Faster R-CNN\*（Fast R-CNN）、Rust（空）、Azure Virtual Machines\*（空）。

test-novelでF2-xfitが新たに当てた23語の多くは、基準が大小文字や区切り記号を変えたか、似た既知語に寄せていた語（includeSubdomains、bevy-render、Cloudflare Falconなど）。基準だけ正答の7語でもF2-xfitは似た既知語に置き換えており（Alibaba、Aurora、CAD）、同じ種類の誤りが減りつつ入れ替わっている。valでは補助ASRに表記があった語の入れ替わりが失9・得9で、差し引き0だった。

### 慣習読みの評価

別担当の val-custom 56件・novel-custom 16件。補助ASRをASRFT-bに替えて認識し直した入力を全条件で共通に使った。対象語は発音を変えた語の厳密一致。上限48。

| 条件 | 辞書 | val-custom対象語 /56 | val-custom全用語 /128 | val-custom CER | novel-custom対象語 /16 | novel-custom CER |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| 基準 | 基本 | 28 | 99 | 8.78% | 1 | 20.73% |
| 基準 | 慣習読み追加 | 39 | 110 | 7.60% | 2 | 20.89% |
| F2-self | 基本 | 29 | 100 | 8.61% | 1 | 21.20% |
| F2-self | 慣習読み追加 | 35 | 106 | 8.02% | 1 | 23.42% |
| F2-xfit | 基本 | 28 | 99 | 7.88% | 2 | 20.41% |
| F2-xfit | 慣習読み追加 | 34 | 105 | 6.70% | 2 | 20.09% |
| F2-xfit-cap | 基本 | 31 | 102 | 8.85% | 2 | 22.15% |
| F2-xfit-cap | 慣習読み追加 | 38 | 109 | 7.22% | 2 | 22.31% |

慣習読み追加辞書で増える対象語は、基準で+11語、F2-xfitで+6語。F2-xfitは辞書に足した語を基準ほど使わなかった。56件の評価のばらつきは測っていない。上限20と32の値は集計ファイルにある。

## 交差用ASR

| 学習する側 | 合成音声 | 実音声 | 実音声の動画数 | 認識する側 |
| --- | ---: | ---: | ---: | --- |
| A | 28,477 | 7,258 | 449 | Bの合成音声 |
| B | 28,476 | 7,257 | 449 | Aの合成音声 |

合成音声はASRFT-bで使った56,953件。生成文ID、書き起こし、整形正解文のいずれかが同じ行は一つのグループにし、実音声は動画IDでグループにした。seed 0で各グループを分け、両側の同文・同動画の重複が0件であることを確認した。実音声は、ASRFT-bの学習に使った14,515件。FULL-scratchの元の学習・拡張行と実音声のIDは重ならなかったため、実音声は交差用ASRの学習にだけ使い、整形LLMの学習行は作っていない。動画IDをまたぐ同じ字幕文字列は51種類あった。合成の書き起こしと反対側の実音声字幕で同じ文字列は0件だった。[分割監査](../../runs/asr-ft/f2/split-audit.json)

A/B版はASRFT-bと同じ初期重み、全層、学習率 3e-5、2 epoch、batch 8 × 勾配蓄積16、seed 0。合成valのlossで最良を選ぶ。交差、自己認識、ASRFT-bのvalの比較は、Transformers BF16、日本語指定・context空、greedy、最大512トークン、音声長順のbatch 32でそろえる。CERは用語の読みをそろえた既存のASR採点、表記率は正解用語の厳密一致で数える。同じ推論条件で測り直したASRFT-bのvalは表記1,257/1,427語（88.09%）、CER 3.73%。

A/B版はそれぞれ560 stepで学習を完了し、最良の合成val lossはAが0.09120、Bが0.09165だった。最良と最終の全4ファイルをCPUで検査し、非有限値は0件だった。[重みの監査](../../runs/asr-ft/f2/asr-checkpoints.json)

### 補助ASRの表記率とCER

| 認識条件 | 発話数 | 用語表記 | 表記率 | 読み合わせCER |
| --- | ---: | ---: | ---: | ---: |
| ASRFT-b・val（学習外） | 1,000 | 1,257/1,427 | 88.09% | 3.73% |
| 交差・学習音声全件 | 56,953 | 47,978/62,967 | 76.20% | 6.26% |
| ASRFT-b・学習音声の自己認識 | 56,953 | 60,650/62,967 | 96.32% | 2.94% |

交差認識はASRFT-bのvalより表記率が11.89ポイント低く、CERが2.53ポイント高かった。依頼の確認条件「valの値と近い」は満たさず、交差の仮説は運用時より誤りが多い。この差には、半分のデータで学習したASRであることと、学習音声とvalで用語の分布が違うことが含まれ、内訳は分けていない。同じ学習音声での自己認識は、交差より表記率が20.12ポイント高く、CERが3.32ポイント低かった。この差には、ASRが認識対象の音声を学習で見た効果と、全量と半量の学習データの違いが含まれる。[集計](../../runs/asr-ft/f2/results.json)

## 整形LLMの学習

| 条件 | 合成音声の補助ASR仮説 | 学習時の一覧上限 | 最良step | 最良の内部val loss |
| --- | --- | --- | ---: | ---: |
| F2-xfit | 交差認識 | 20 | 7,750 | 0.1107 |
| F2-xfit-cap | 交差認識 | 行ごとに20／32／48をseed 0で等確率に選択 | 8,296 | 0.1085 |
| F2-self | ASRFT-b自身の認識 | 20 | 7,750 | 0.1154 |

FULL-scratchの学習コードと実行引数を元にした。初期値はQwen3.5-0.8B、全層で2 epoch（8,296 step）、学習率 2e-5、batch 16 × 勾配蓄積2、seed 0。合成val 970件の内部lossで最良を選び、最良と最終だけを保存した。内部val lossは条件ごとに一覧上限の扱いが違うため、条件間では比べられない。

56,953件すべてに認識結果を作り、うちFULL-scratchの元の学習行にある56,950件を差し替えた。Haas初回は既存結果を使い、ヒント列が変わった発話の2回目と区間の採否をやり直した。用語一覧は新しい仮説で選び直した。旧系列の実ASR行と用語差し替え拡張は、既存の入力・一覧を引き継いだ（やり直していない段）。音声のない元データでは既存の合成ASR処理を使う。cap条件では、この合成処理で作る一覧と学習中に混ぜる候補にも割り当てた上限を適用した。既存の拡張行の一覧は20語以下。

| 条件 | 差し替え行 | Haas再認識 | 採否後の本文が変わった行 | 正解文が変わった行 |
| --- | ---: | ---: | ---: | ---: |
| F2-xfit | 56,950 | 45,854 | 7,664 | 1,315 |
| F2-xfit-cap | 56,950 | 45,854 | 7,664 | 1,352 |
| F2-self | 56,950 | 45,962 | 7,778 | 1,312 |

各条件の整形学習は元データ95,931件と拡張36,778件。F2-xfit-capでは、監査時に54,972件の一覧が20語を超え、22,949件が32語を超えた。

新しい一覧・採否後の文に対してfix1の正解文の規則を適用し、学習時の入力から全行を取り出して、omitted語の表記と読みの不一致を確認した。事前検証では、コピーしたローダーでFULL-scratchの元データ132,709件を取り出し、従来の0件を再現した。3条件とも132,709件の監査で、omitted語の不整合と一覧の上限違反は0件だった。[事前監査](../../runs/asr-ft/f2/full-loader-preflight.json)

差し替え対象56,950行をNFKC・小文字化と英数字境界で照合した。test-novelの対象500語は、全条件で正解用語ラベルへの混入が0件。正解文では基準に含まれていたINIとK-meansの2行で一致し、F2での新規一致は0件。補助ASRの仮説に対象語の表記が現れた行は基準16件、交差16件、自己認識1件で、Haas採否後は各条件14件だった。一覧の候補から除外する別の83語も集計した。[正解文の監査](../../runs/asr-ft/f2/target-surface-check.json) · [ASR入力の監査](../../runs/asr-ft/f2/novel-input-surface-check.json)

3条件の最良と最終の重みをCPUで検査し、各752,393,024要素に非有限値は0件、途中のcheckpointの残りも0件だった。F2-xfit-capは最良が最終stepのため、両者のSHA-256が同じ。[重みの監査](../../runs/asr-ft/f2/formatter-checkpoints.json)

## 評価方法

通常のvalとtest-novelは、前回のASRFT-bで作った同じHaas・ASRFT-b仮説、採否後の文、上限20／32／48の一覧を使う。用語の厳密一致、CER、発話にない用語の挿入、言い直し行を既存の採点で比べる。挿入の計数対象は評価時の一覧またはmanifestの用語集に含まれる語。保存済み基準で上限48の用語正答数1,367／410を再現した。改善は用語6語またはCER 0.30ポイントを超えた指標で述べる。区分別、誤りの内訳、入れ替わった語は評価出力からCPUで集計した（`breakdown_xfit.py`、`score_cues.py`）。

慣習読みは既存のval-custom 56件とnovel-custom 16件。合成音声とHaas初回をそろえ、補助ASRをASRFT-bで認識し直す。基本辞書と慣習読み追加辞書に対し、変わったヒントの2回目と採否を再計算する。ASRの対象区間を別担当の既存規則で照合すると、正しい表記はval-customで3/56から24/56、novel-customで0/16から1/16へ増えた。[読みの照合集計](../../runs/asr-ft/f2/custom-pronunciation-check.json)

## 実行場所と再現手順

facultyの `~/voiceime-work-asrft/f2/`。分割は `split.py`、ASRは `fold-job.sh` と `decode-job.sh`、整形の入力作成は `replay-job.sh`、整形の学習・評価は `formatter-job.sh`（評価は `eval-formatter.sh` と `score.py`）。優先度60でジョブキューへ登録し、`monitor_f2.py` が前段の完了後に後段を登録した。GPUはキューが割り当てた（F2-selfとF2-xfitはGPU1、F2-xfit-capはGPU2）。集計は `formatter-env.sh` を読み込んだ後、CPUで `audit_formatter_weights.py F2-xfit`、`score_cues.py`、`breakdown_xfit.py`、`collect.py` を実行した。行ごとの出力と重みはfacultyに保存した。交差用ASRの重み（`models/fold-A`、`models/fold-B`、計約12GB）は削除していない。[設定](../../runs/asr-ft/f2/config.json) · [集計](../../runs/asr-ft/f2/results.json)

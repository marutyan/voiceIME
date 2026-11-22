# 整形用LLMの蒸留 第3弾：Qwen3.5-0.8B、音声なし（2026-11-22）

## 仮説

第2弾の学習入力40,000件へ、用語集v2のtrain語を使った文章を加えると、本人の読み上げで用語の正答率が上がり、CERが下がる。第2版のheld-out語とtest-novel語を学習に入れずに評価する。

## 学習条件

| 項目 | 条件 |
| --- | --- |
| ベースモデル | `Qwen/Qwen3.5-0.8B`。faculty取得revision `2fc06364715b967f1860aea9cf38778875588b17` |
| 学習データ | 第1版の40,000件と、用語集v2の完成済みtrain文（約67,000件、受領後に件数を記録） |
| 旧データのASR入力 | `haas2p-train.jsonl`。ASRなしの例は`asr_noise.py`で加工する（`--allow-partial-asr --asr-noise-prob 1.0`）。no-hint確率0.2、本人の句読点への寄せ確率0.5 |
| 新データのASR入力 | 同じ`asr_noise.py`加工を適用し、辞書抜け行の行単位用語集を保持する |
| 用語集 | 用語集v2のtrain語のみ。held-out語、test-novel語、および`glossary-v2-excluded.txt`の語を用語として使わない |
| 学習方式 | 全パラメータ、2 epoch、学習率`2e-5`、seed 0、最大1,024 token |
| 実効batch | 32件。初期候補はmicrobatch 16、累積2、DataLoader worker 8、gradient checkpointingなし。pilotでGPU使用率とVRAMを確認してから確定 |
| checkpoint選択 | `val-select.jsonl` 970件の損失。250 stepごとに評価・保存 |

## 比較と評価

- **A**は従来どおり2回目を主入力にし、no-hintの1回目を確率0.2で使う。**B**は1回目と2回目を常に両方渡し、他の学習条件はAと揃える。
- **C**は別担当が作成する区間単位の結合文と1回目を渡す。結合文が届いてから追加し、A/Bの学習を待たせない。
- 基準は第2弾のQwen3.5-0.8B、MLX 4bitの既存結果。第2弾の重みはfaculty上の確認先になく、実行ランタイムの差を記録する。
- facultyで`eval_transformers.py`を使い、Transformers BF16で評価する。
- 本人の読み上げ50件は、`unseen-terms-devuser.txt`を用語集から除いた条件と、除かない条件を評価する。valは1,000件を評価する。
- test-novelは、対応するHaas書き起こしが`runs/asr-tts/`にある場合に評価し、novel語を用語集から除く。
- 既存の評価manifestは音声pathを含まない。音声長別の遅延は算出できない。

## 準備済みの入力と環境

- facultyの作業場所：`~/voiceime-work-fr3/`。コードはcommit `3d0583954525a57c274986e34cfea034eb0a0349`から配置した。
- 第1版の学習JSONLはfacultyの`~/voiceime-work-gemma2/repo/data/text/train.jsonl`から複製し、40,000行、SHA-256 `2525447b5d249b8aeec361bfb25a0678d363e205e574bf4d6dcee312ac4371c4`を確認した。
- `haas2p-train.jsonl`と`haas-train.jsonl`は各9,990行。val選択用JSONLは970行、Haas two-pass val入力は1,000行。
- 本人用manifestは50行で、既存Qwen第2弾出力の`input_text`とIDが一致することを確認した。faculty評価用ASR入力はこの`input_text`から作った。
- ID確認では、旧train 40,000件にtwo-pass／no-hintが同じ9,990 IDで対応し、970件の選択用val IDが1,000件のHaas valに含まれることを確認した。
- faculty環境はPyTorch 2.11.0+cu128、Transformers 5.23.0、Accelerate 1.16.0。`soundfile` 0.14.0は新しい作業場所の`python-deps/`にだけ追加した。
- モデルsnapshotは`~/voiceime-work-fr3/hf-cache/`に取得済み（約1.7GB）。

## 実行状況

**本番学習は未開始。** 用語集v2は本体リポジトリの`/Users/marutyan/PrivateDev/voiceIME/data/text/glossary-v2.jsonl`にあり、31,415語（train 25,050、held-out 6,365）を確認した。`glossary-v2-excluded.txt`は83語。第3弾の`data/text/v3/train.jsonl`と`test-novel.jsonl`は、2026-11-22 04:06 JST時点でまだ本体リポジトリに現れていない。facultyの生成clientログには成功終了（final 7,659要求、top-up 1,800要求）とあるが、元ディレクトリの出力は変更していない。

GPU設定を決めるため、第1版40,000件だけで試運転した。microbatch 32はstep 1でOOM、microbatch 16・累積2・worker 8はstep 17でOOM。`PYTORCH_CUDA_ALLOC_CONF=expandable_segments:True`を加えた同じ設定では38 stepを完走し、学習時間225.6秒、最良val損失0.37421、最大VRAM 92,657 MiBだった。2秒間隔の計測では学習中GPU使用率の概算平均は27.4%で、目標の約90%には届かなかった。出力は`~/voiceime-work-fr3/outputs/pilot-40k-mb16-ga2-w8-expandable/`。

試運転終了後、Transformers 5.23.0のTrainerがbest checkpointを直接`load_state_dict`し、Qwen3.5の重みkey 320個を読み込めていない警告を確認した。checkpointを標準の`AutoModelForCausalLM.from_pretrained`でCPU読込したところ、missing／unexpected／mismatched keyはいずれも0で、共有embedding／lm_headも結合されていた。`train/formatter/train.py`は自動読込を無効にし、この標準読込を経由してbest checkpointを厳密に反映するよう修正した。

worker 16の試運転は当初、`exec -a`でPythonのargv[0]を変えたため標準ライブラリを見つけられず、GPUを使う前に終了した。Pythonの基準パスとvenvのsite-packagesを明示したlauncherに直し、2026-11-22 04:05 JSTにキューからGPU1で再実行した。38 step中17 stepでOOMし、94秒で終了。キューのGPU使用率平均は25.0%、失敗時は9.64 GiBの割当要求に対して空きが9.58 GiBだった。別名は`voiceime-formatter-r3-pilot`としてGPU一覧に表示された。完了後にGPU1〜3のVRAM使用が0 MiBで、残存プロセスも無いことを確認した。Transformersは`causal_conv1d`と`flash-linear-attention`の参照実装へfallbackすると警告している。使用率目標にもメモリにも余裕がなく、この設定では本番へ進めない。

| 結果 | 値 | 出典 |
| --- | --- | --- |
| 試運転・最良checkpoint | val損失0.37421、38 step | pilotの`train_summary.json` |
| GPU・使用率・学習時間 | H100、学習中平均27.4%、225.6秒、最大92,657 MiB | pilotの2秒間隔監視と`train_summary.json` |
| worker 16試運転 | step 17/38でOOM、94秒、平均使用率25.0%、割当要求9.64 GiB・空き9.58 GiB | `~/voiceime-queue/failed/11-formatter-r3-pilot-w16-retry.log`、`.util` |
| 本番学習・評価 | 未実施 | v3の完成データ待ち、使用率目標も未達 |
| dev-user 50件 | 未測定 | 評価未実施 |
| val 1,000件 | 未測定 | 評価未実施 |
| test-novel | 未測定 | 書き起こし作業の完了と出力配置を未確認 |

## 学習開始前に確認すること

1. 本体リポジトリにv3データが現れたら受け取り、件数、重複ID、`glossary_fixed`、辞書抜け行を確認する。
2. v2 held-out語とtest-novel語が旧・新の学習文、用語集、ASR入力に現れないことを監査する。除外83語は文中の文字列から削除せず、用語・辞書項目として扱わない。
3. 第1版40,000件とv3行を統合した入力を作り、元データの行数、seed、加工条件を記録する。
4. すべてのGPU処理は`~/voiceime-queue/pending/`へ実行可能なlauncherを入れる。GPU選択と`CUDA_VISIBLE_DEVICES`は常駐キューに任せ、workerを増やした数十stepの試運転で平均使用率約90%を確認する。
5. 使用率を上げられたmicrobatch、累積、worker数で2 epochを学習し、val-select損失最小checkpointを評価する。

## 結果・分析

本番学習と評価は未実施。workerを8から16へ増やしても使用率は25.0%で、step 17でOOMした。最適化kernelの新規導入、学習コードを変えてlogitsのメモリ使用を減らす方法、または使用率90%未達のまま本番へ進む方法のどれを採るかはPM判断が必要。新しい依存の導入や学習条件の変更は承認されていない。

## PM追加指示の追記（2026-11-22 04:06 JST）

`FormatterInput`を学習、Transformers評価、MLX推論で共有し、従来の文字列入力、1回目＋2回目、1回目＋結合文を切替可能にした。結合文の生成方法はまだ届いていないため、条件Cの学習・評価は未実施。prompt helperのCPU smoke checkはPASS。ローカルでの同checkは`rapidfuzz`が無いため実行できず、faculty側の既存venvで確認した。

第1版の実ASR 9,990件に対する暫定監査では、(a) 行の用語集にある正解外の表記が2回目に出た行は604件、そのうち10文字以上の表記が出て1回目に正解語の読みがある行は60件、(b) 正解表記の直後にカタカナが続く候補は607件、(c) 繰り返し発話で2回目に表記が1回だけ出て1回目に読みが2回ある行は6件だった。(a)と(b)は指定例そのものの完全一致ではなく、行の辞書と文字列からの候補数。

第1版の正解文には「やっぱり」656件、「最後に」111件、「主に」5件がある。音声のない例では現行`asr_noise.py`の一度の固定seed試算で、それぞれ487/487、91/91、4/4件の入力に句が残った。実ASRの2回目では、それぞれ167/656、20/111、1/5件に残った。これは前処理済みの全学習例を数えたものではなく、旧40,000件だけの監査である。v3到着後に同じ集計を再実行する。

同じく旧40,000件のASR runとmanifestを見た暫定値であり、v3の受領後にpattern監査とheld-out/test-novel/除外語の漏れ監査を完了する。合成例を追加・反復する場合の頻度を実測から決められないときは、研究条件を推測せずPMへ戻す。

## 本番開始前の訂正と監査（2026-11-22）

### 比較条件

PMの最新指示に合わせ、条件Aは2回目だけを入力し、`--nohint-prob 0`にする。条件Bは1回目と2回目を両方入力する。A/Bは同じ学習データ、用語集、seed、学習率、batch、worker数、gradient checkpointing、句読点加工を使う。条件Cは入力形式の切替を用意済みで、結合文データが届いた後に別途実施する。

### held-outとtest-novelの漏れ監査

用語表記の英数字境界と読みのカタカナ境界は、`datagen/text_v3/pipeline.py`の検査と同じ条件で照合した。第1版40,000行のうち1,041行にv2 held-out語の読みがあり、そのうち1行は表記も一致したため、A/B共通の入力から除外した。test-novel語の表記・読みは第1版で一致0行だった。残った第1版は38,959行。

実ASRの第1回目・第2回目も同じ語彙条件で点検し、どちらか一方にheld-out/test-novel語の表記またはheld-out語の読みがあるIDは、A/B両方のASR入力から除外した。第1回目の該当は31行、第2回目は183行。両方が一致する9,522 IDだけ実ASRを使い、他の学習行は`asr_noise.py`で音声なし入力を作る。

`glossary-v2-excluded.txt`は83語と説明コメント1行から成る。用語集v2のtrain 25,050語から該当する72語を外し、24,978語を明示的な学習用辞書にした。v3は56,971行とtest-novel 500行の完成済みデータを使う。結合前データのSHA-256は、v1 `2525447b5d249b8aeec361bfb25a0678d363e205e574bf4d6dcee312ac4371c4`、v3 train `252cfaf5a3bc0023158d1d009c03fa47668261ec74fd392c45ebce0fffdcc6ab`、test-novel `9fb8c7ef83fde5d845a87164871635a97285f62892b2c45b1348fe11202753ac`。

### 入力誤りと過剰な削除

本人の実ASRで検出した率を、v3で各型を合成できる行の割合に合わせて`asr_noise.py`へ設定した。該当行の目安は、長い誤置換19,394行、英字表記後の読み残り44,764行、繰り返し語の片方置換1,679行。A/Bとも同じデータ加工コードを使う。`やっぱり`は第1版656行・v3 1,612行、`最後に`は111行・505行で、例数を増やす必要はない。非削除例の`主に`は監査後6行だったため、同じ6文から4件をseed 0で再掲して10件にした。A/B共通の学習データは95,934行、ID重複は0。

### 高速kernelの準備

formatter-r3専用venvに`flash-linear-attention==0.6.0`と`fla-core==0.6.0`があり、A/Bはこれを使う。`causal-conv1d==1.7.0`のwheelはPython 3.12.0／PyTorch 2.13.0+cu129／CUDA runtime 12.9／nvcc 12.8／`TORCH_CUDA_ARCH_LIST=9.0`／`MAX_JOBS=4`でCPUのみから一度作ろうとしたが、`exec -a`による子プロセス起動で`PermissionError: [Errno 13] ... executable ''`となり、CUDAコンパイル前に失敗した。PMの指示どおり再試行せず、FLAのみで本番を開始する。結果と条件はfacultyの`~/voiceime-wheels/README.txt`に記録した。

本番設定はmicrobatch 32、gradient accumulation 1（実効batch 32）、DataLoader worker 16、gradient checkpointingあり、全パラメータ、2 epoch、learning rate `2e-5`、seed 0、最大1,024 token。A/Bはfacultyのジョブキューへ別々に登録し、空いたGPUをキューに割り当ててもらう。GPUの空き待ち中は直接確保しない。

## 本番学習と評価の確定結果（2026-11-22）

この節は、上記の「未開始」「判断待ち」などの記述を、その後のPM指示に沿って実行した最終状態へ更新する追記である。過去の試運転記録は履歴として残す。

### 条件と学習結果

共通学習データは95,934件、2 epochで各5,996 step。A/Bで変えた学習要因は入力形式だけで、Aは2回目のみ（`input_passes=single`、no-hint確率0）、Bは1回目と2回目（`input_passes=both`）。実効batch 32、全パラメータ、学習率`2e-5`、seed 0、最大1,024 token、worker 16、gradient checkpointing有効、句読点加工確率0.5、用語集drop確率0.15は共通である。

| 条件 | GPU | 最良checkpoint | 選択val損失 | Trainer学習時間 | キュー記録の平均GPU使用率 |
| --- | --- | --- | ---: | ---: | ---: |
| A: 2回目のみ | H100 / 1 | `checkpoint-5500` | 0.16918 | 6,703.8秒 | 89.4%（224 sample） |
| B: 1回目＋2回目 | H100 / 2 | `checkpoint-5500` | 0.12809 | 7,581.0秒 | 87.7%（253 sample） |

キュー全体の所要時間はAが6,746秒、Bが7,636秒で、両方とも終了コード0。GPU使用率は90%目標に近いがBは届かなかった。Bの学習時間はAより約13%長く、平均入力token数はdev-userで約2.06倍だった。A/Bの引数はfaculty各出力先の`train_summary.json`に記録した。

faculty専用環境はPyTorch `2.13.0+cu129`、Transformers `5.23.0`、`flash-linear-attention==0.6.0`、`fla-core==0.6.0`。`causal-conv1d==1.7.0`はnvcc 12.8を指定したCPUビルドを一度試みたが、Python子プロセス起動で失敗したため導入していない。A/Bとも同じFLA環境で実行し、causal convolutionは参照実装へfallbackした。

### EOS停止条件の訂正

最初のA評価では全50件とval全1,000件の生成が出力上限に達し、出力末尾に会話区切り語が残った。`src/voiceime/formatter/prompt.py`は学習ラベルにtokenizer EOSを付ける一方、評価コードはgeneration config EOSだけを使っていた。facultyのtokenizer EOSは`<|im_end|>`（ID 248046）、generation config EOSは`<|endoftext|>`（ID 248044）で一致していなかった。

`train/formatter/eval_transformers.py`を両EOSで停止し、長さ上限時はtokenizer EOSを出すよう修正した。最初の評価出力は採用せず、新しい出力先でA/B双方を再実行した。修正版で上限に達したのはAのvalが1,000件中1件だけで、dev-userとBの評価では0件だった。B評価の初回launcherはvalの1回目ASRファイルのパス誤りで失敗したが、正しい`inputs/sft3-20261122/haas-val.jsonl`を指定した再実行は終了コード0で完了した。

学習の正解文と評価の出力には`src/voiceime/formatter/style.py`の`apply_output_style`を適用し、数値の後の「パーセント」を`%`へ揃えた。評価はTransformers BF16、greedy、batch 32で実施し、CERは更新後の`src/voiceime/eval/`定義（`CER_EQUIVALENT_FORMS`を含む）で集計した。SFT2基準はMLX 4bitの再評価値であり、A/BのTransformers BF16とは実行runtimeが異なる。

### 評価結果

| 評価 | SFT2 MLX 4bit | A: 2回目のみ | B: 1回目＋2回目 |
| --- | --- | --- | --- |
| dev-user、用語集全件：CER / 用語正答率 / 初見20語 | 7.05% / 56/67 (83.58%) / 18/20 (90%) | 7.05% / 53/67 (79.10%) / 16/20 (80%) | 6.02% / 56/67 (83.58%) / 17/20 (85%) |
| dev-user、初見語を用語集から除外：CER / 用語正答率 / 初見20語 | 7.44% / 52/67 (77.61%) / 14/20 (70%) | 7.18% / 51/67 (76.12%) / 14/20 (70%) | 5.63% / 57/67 (85.07%) / 18/20 (90%) |
| val 1,000件：CER / 用語正答率 | 5.25% / 1286/1427 (90.12%) | 4.52% / 1304/1427 (91.38%) | 3.51% / 1300/1427 (91.10%) |

BはAよりdev-userのCERが全用語条件で1.03ポイント、初見語除外条件で1.55ポイント低く、val CERも1.01ポイント低かった。全用語条件の用語正答率はAより4.48ポイント上がったが、SFT2の83.58%と同じで、目標95%には届かない。Bの初見語正答率は全用語条件で85%、初見語除外条件で90%となり、目標80%を上回った。seed 0の単一runであり、seed間のばらつきは未測定。

### 入力長と整形時間

整形時間は評価batchの生成wall timeを件数で割ったthroughput換算平均で、単発遅延ではない。dev-user manifestには音声長がなく、音声長別の評価遅延は未測定。

| 評価 | 平均入力token A → B | 平均prompt token A → B | 整形時間平均 A → B |
| --- | ---: | ---: | ---: |
| dev-user、用語集全件、50件 | 29.06 → 59.98 | 480.26 → 529.60 | 0.142 → 0.140秒/件 |
| dev-user、初見語除外、50件 | 29.06 → 59.98 | 480.60 → 530.30 | 0.049 → 0.051秒/件 |
| val、1,000件 | 31.40 → 64.84 | 498.82 → 553.45 | 0.0476 → 0.0469秒/件 |

BではASR入力長がほぼ2倍、promptは約10–11%長くなったが、batch換算の整形時間に増加は観測されなかった。これは単発遅延の比較ではなく、GPU、batch、greedy生成による計測値である。main評価report上のASR込み中央値/p90は、全用語dev-userでA `0.372/0.474`秒、B `0.370/0.480`秒、初見語除外でA `0.277/0.378`秒、B `0.279/0.384`秒、valでA `0.403/0.634`秒、B `0.400/0.641`秒だった。

### 解釈と次の作業

- AはSFT2と比べて初見語除外条件のCER・用語正答率がほぼ改善しなかった。BはAよりCERを下げ、特に初見語を用語集から除いた場合の用語正答率を高めた。
- Bでもdev-user全用語の正答率83.58%とCER6.02%は、目標95%・5%に届いていない。val CERは目標内だが、本人の読み上げ50件の達成を代替しない。
- test-novelの文章500件は入力に存在するが、facultyの`runs/asr-tts/`に対応するASR書き起こしを確認できなかったため未評価。
- 条件Cは区間結合文が未着のため未実施。結合文＋1回目の入力を切り替えられる状態までコードを準備済みであり、結合文が届いた後にA/Bと同じ設定で比較する。

評価結果と生成時間の出典はfacultyの`runs/formatter-sft3-eosfix-a-20261122/`および`runs/formatter-sft3-eosfix-b-retry1-20261122/`。学習ログとGPU平均使用率は`~/voiceime-queue/done/20-formatter-r3-{a,b}-sft3.{log,util}`。

## 現行ASR選択での再評価とB-2B（2026-11-22）

### 条件

最新のASR入力選択と区間ごとの採否後の2回目を使い、学習済みA/Bを追加学習なしで評価した。Aは2回目だけ、Bは1回目と採否後の2回目を入力した。valは1,000件、本人の読み上げは既存baselineと同じ`dev-user-s` 50件を使った。用語集はv1（1,458語）、評価は`src/voiceime/eval/`のCER定義と`apply_output_style`を適用したTransformers BF16 greedy推論である。本人の録音から作った入力と推論出力はfaculty内に置いている。

baselineは同じ入力に対する保存済みMLX出力を、現在の評価集計器で再集計した。valは依頼値のCER 3.72%、用語1,301/1,427（91.17%）と一致した。本人50件は用語60/67（89.55%）は一致したが、CERは4.39%となり、依頼値3.82%と異なる。baseline出力には`dev-user-f`も含まれており、今回の比較ではmanifestと一致する50件だけを集計した（未知ID 50件は除外）。この差の原因は未特定であり、同一manifest・同一集計器での比較には下記4.39%を使う。

### 現行入力の評価結果

| 評価 | SFT2 baseline（MLX） | A: 2回目 | B: 1回目＋採否後2回目 |
| --- | --- | --- | --- |
| 本人50件、用語集全件：CER / 用語 | 4.39% / 60/67 (89.55%) | 5.55% / 57/67 (85.07%) | 6.11% / 58/67 (86.57%) |
| 本人50件、見えない用語を用語集から除外：CER / 用語 | 比較出力なし | 6.71% / 54/67 (80.60%; unseen 14/20) | 6.19% / 58/67 (86.57%; unseen 16/20) |
| val 1,000件：CER / 用語 | 3.72% / 1301/1427 (91.17%) | 3.66% / 1300/1427 (91.10%) | 3.47% / 1305/1427 (91.45%) |
| test-novel 500件、v1+v2用語集から除外83語：CER / 用語 | 比較出力なし | 11.26% / 168/500 (33.60%) | 9.46% / 186/500 (37.20%) |

valではBがAよりCERを0.19ポイント下げた。本人50件ではA/Bとも再集計baselineを上回れず、BのCERはAより0.56ポイント高かった。単一seedの結果で、seed間のばらつきは未測定である。全用語条件のA/B出力と集計はfacultyの`runs/formatter-sft3/term-select-{a,b}-20261122/`および`runs/formatter-sft3/current-{devuser-s50,val}.report.txt`。

test-novelではnovel語を含む1回目と区間結合後の文を使った。入力用語集はv1とv2を統合し、`glossary-v2-excluded.txt`の83語を除いた31,332語である。BはAよりCERが1.80ポイント低く、用語正答率は3.60ポイント高かった。Bの生成は500件中1件が長さ上限に達した。比較対象のSFT2出力は無い。

### 入力長と整形時間

以下の整形時間はbatch生成時間を件数で割ったthroughput換算値で、単発遅延ではない。Bでは入力token数が約2.05倍、prompt token数が約1.11倍になった。整形時間は本人50件で0.1498秒から0.1535秒、valで0.0501秒から0.0526秒へ増加した。

| 評価 | 平均入力token A → B | 平均prompt token A → B | 平均整形時間 A → B |
| --- | ---: | ---: | ---: |
| 本人50件 | 29.46 → 60.38 | 428.24 → 478.94 | 0.1498 → 0.1535秒/件 |
| val 1,000件 | 31.76 → 65.20 | 444.99 → 500.10 | 0.0501 → 0.0526秒/件 |
| test-novel 500件 | 34.78 → 71.33 | 513.52 → 568.38 | 0.0712 → 0.0662秒/件 |

test-novelの生成時間もbatch throughput換算値であり、単発遅延ではない。推論出力と集計はfacultyの`runs/formatter-sft3/test-novel-{a,b}-20261122/`と`runs/formatter-sft3/current-test-novel.report.txt`。

### 継続中の条件

B-2BはBと同じ95,934件の学習データ、2 epoch、seed 0、学習率`2e-5`、実効batch 32、gradient checkpointing、Transformers BF16でfacultyのジョブキューから学習中である。2Bはmicrobatch 4・累積8、0.8BのBはmicrobatch 32・累積1とし、実効batchを揃えた。学習と評価の終了後に同じ現行入力で比較を追記する。

見えない用語を除外した本人50件では、Aはそれ以外40/47 (85.11%)、Bは42/47 (89.36%)だった。出力と集計はfacultyの`runs/formatter-sft3/term-select-{a,b}-no-unseen-20261122/`と`runs/formatter-sft3/current-devuser-s50-no-unseen.report.txt`。

CのASRペアは旧学習文9,990件、v3文12,000件、val1,000件。学習manifestに一致した21,720件を調べ、held-out表記68件、held-out読み153件、test-novel読み4件（理由は重複あり）のいずれかが1回目または採否後文に現れた223件を除いた。Cの実ASR入力は21,497件、音声なし加工は74,437件。checkpoint選択に使う`val-select.jsonl`は970件で、1,000件の新val ASR runからこの970 IDに一致するものを抽出した。監査の件数・SHA-256・生成コードはfacultyの`runs/formatter-sft3/c-input-audit.json`と`runs/formatter-sft3/prepare-c-inputs.py`、学習入力は`inputs/c-asr-20261122/`。Cは同じ2 epoch・seed 0・`2e-5`・実効batch32でfacultyキューに登録済み。B-2BとCの学習・評価の終了後、faculty内の本人録音由来入力と推論出力を削除する。

## 条件Cの学習と評価（2026-11-22）

CはQwen3.5-0.8Bを全パラメータ学習し、入力を1回目＋区間ごとの採否後の2回目にした。学習文95,934件、2 epoch、5,996 step、学習率`2e-5`、seed 0、batch32・累積1、gradient checkpointing有効、worker16、最大長1,024、句読点加工確率0.5、用語集drop確率0.15である。実ASR入力21,497組以外の74,437件は`asr_noise.py`で加工した。選択valは漏れ監査済みの970件を使った。

学習は終了コード0。Trainerの学習時間は7,671.8秒、キュー全体は7,727秒、平均GPU使用率86.6%（256 sample）だった。選択checkpointは`checkpoint-5500`、val lossは0.117835。最終重みは`outputs/formatter-sft3-c-accepted-20261122/final/`にある。評価も両ジョブが終了コード0で、current-ASRの平均GPU使用率は21.8%、test-novelは3.6%だった。C評価はTransformers BF16 greedyで、`apply_output_style`とmainの`voiceime.eval.report`を使った。`causal-conv1d`は未導入のため参照実装へfallbackした。

### 現行ASR入力での比較

下表はmainのCER定義で再集計した値である。本人50件とvalはA/B/Cで同一manifestを使い、本人の用語集はv1、test-novelではv1+v2から除外83語を引いた31,332語を使った。本人録音由来のASR入力と推論出力はfacultyの作業場所にのみ保存している。

| 評価 | SFT2 baseline（MLX） | A: 2回目 | B: 1回目＋採否後2回目 | C: 1回目＋採否後2回目で学習 |
| --- | --- | --- | --- | --- |
| 本人50件、用語集全件：CER / 用語 | 4.39% / 60/67 | 5.55% / 57/67 | 6.11% / 58/67 | 4.56% / 61/67 |
| 本人50件、見えない用語を除外：CER / 用語 | 比較出力なし | 6.71% / 54/67 | 6.19% / 58/67 | 5.76% / 57/67 |
| val 1,000件：CER / 用語 | 3.72% / 1301/1427 | 3.66% / 1300/1427 | 3.47% / 1305/1427 | 3.88% / 1305/1427 |
| test-novel 500件：CER / 用語 | 比較出力なし | 11.26% / 168/500 | 9.46% / 186/500 | 9.41% / 186/500 |

本人の全用語条件ではCがAより0.99ポイント、Bより1.55ポイントCERを下げ、用語は61/67（91.04%）となった。baselineのCER 4.39%はCより0.17ポイント低い一方、用語正答はCの方が1語多い。見えない用語を除く条件ではCのCERがA/Bより低かったが、用語はBの58/67に対しCは57/67だった。valではCのCER 3.88%がBより0.41ポイント高く、baselineより0.16ポイント高かった。test-novelではCとBの用語正答数が同じで、CのCERが0.05ポイント低かった。単一seedの結果であり、seed間のばらつきは未測定。

全用語条件でCは見えない20語中18語、それ以外47語中43語に正解した。見えない用語をプロンプトから除いた場合は、見えない語14/20、それ以外43/47だった。test-novelは初見語を含む用語集で評価し、500語中186語に正解した。SFT2のtest-novel出力は無い。

### 入力長と遅延

`format_latency_mean_s_amortized`はbatch生成wall timeを件数で割ったthroughput換算値で、単発遅延ではない。mainの集計器が出す中央値/p90は、各runのASR遅延と整形遅延を合わせた値である。

| 評価 | 条件 | 平均入力token | 平均prompt token | 整形時間（秒/件） | ASR込み中央値 / p90（秒） |
| --- | --- | ---: | ---: | ---: | ---: |
| 本人50件、全用語 | A | 29.46 | 428.24 | 0.1498 | 0.532 / 0.690 |
|  | B | 60.38 | 478.94 | 0.1535 | 0.533 / 0.704 |
|  | C | 60.38 | 485.94 | 0.1479 | 0.533 / 0.706 |
| val 1,000件 | A | 31.76 | 444.99 | 0.0501 | 0.394 / 0.620 |
|  | B | 65.20 | 500.10 | 0.0526 | 0.392 / 0.623 |
|  | C | 65.20 | 507.10 | 0.0516 | 0.392 / 0.624 |
| test-novel 500件 | A | 34.78 | 513.52 | 0.0712 | 0.533 / 0.813 |
|  | B | 71.33 | 568.38 | 0.0662 | 0.524 / 0.815 |
|  | C | 71.33 | 575.38 | 0.0637 | 0.522 / 0.800 |

B/Cは1回目を追加するため、平均入力tokenはAの約2.05倍、prompt tokenはAより約11%長い。CはBよりprompt tokenが約7多い一方、throughput換算の整形時間は本人50件・val・test-novelでBより短かった。音声長はmanifestに無く、音声長別の遅延は未評価である。

生成JSONLはfacultyの`runs/formatter-sft3/c-current-20261122/`と`runs/formatter-sft3/test-novel-c-20261122/`にある。A/B/Cの集計は`current-devuser-s50-a-b-c.report.txt`、`current-devuser-s50-no-unseen-a-b-c.report.txt`、`current-val-a-b-c.report.txt`、`current-test-novel-a-b-c.report.txt`に保存した。

## 条件B-2Bの学習と評価（2026-11-22）

Bと同じ95,934件のデータ、1回目＋採否後の2回目、2 epoch、seed 0、学習率`2e-5`、実効batch 32、最大長1,024、gradient checkpointing有効で、モデルを`Qwen/Qwen3.5-2B`へ替えて学習した。mainの`train/formatter/model_loader.py`を使い、全パラメータをTransformers BF16で更新した。GPUメモリに合わせ、Bのmicrobatch 32・累積1に対してB-2Bはmicrobatch 4・累積8とし、実効batchは揃えた。DataLoader workerはBの16に対してB-2Bでは4だった。

学習は5,996 stepで終了し、終了コード0。最良checkpointは`checkpoint-5996`、選択val lossは0.125154。Trainer学習時間は18,379秒（5時間6分19秒）、キュー全体は18,527秒（5時間8分47秒）。キューが記録した平均GPU使用率は52.2%（614 sample）だった。faculty環境はPyTorch `2.13.0+cu129`、Transformers `5.23.0`、H100。重みは`outputs/formatter-sft3-b-2b-20261122/final/`に保存した。

### 現行ASR入力の評価

B-2BもA/B/Cと同じ現行ASR入力で評価し、Transformers BF16 greedy、mainの`CER_EQUIVALENT_FORMS`を含む評価定義と`apply_output_style`を使った。本人の読み上げは同じ50件のmanifestを使い、用語集はv1。valは1,000件。test-novelはv1+v2から除外83語を引いた31,332語の用語集を使った。B-2Bの現行ASR評価はキュー終了コード0・平均GPU使用率30.5%、test-novel評価は終了コード0・平均4.2%だった。test-novelの500件中1件は生成長上限に達した。

| 評価 | SFT2 baseline（MLX） | A: 2回目 | B: 1回目＋採否後2回目 | C: 1回目＋採否後2回目で学習 | B-2B: Bと同じ入力で2B学習 |
| --- | --- | --- | --- | --- | --- |
| 本人50件、用語集全件：CER / 用語 | 4.39% / 60/67 | 5.55% / 57/67 | 6.11% / 58/67 | 4.56% / 61/67 | 4.95% / 61/67 |
| 本人50件、見えない用語を除外：CER / 用語 | 比較出力なし | 6.71% / 54/67 | 6.19% / 58/67 | 5.76% / 57/67 | 5.29% / 59/67 |
| val 1,000件：CER / 用語 | 3.72% / 1301/1427 | 3.66% / 1300/1427 | 3.47% / 1305/1427 | 3.88% / 1305/1427 | 3.28% / 1329/1427 |
| test-novel 500件：CER / 用語 | 比較出力なし | 11.26% / 168/500 | 9.46% / 186/500 | 9.41% / 186/500 | 10.47% / 174/500 |

見えない用語を用語集から除いたB-2Bは、見えない用語17/20（85.00%）、それ以外42/47（89.36%）だった。全用語の本人50件ではB-2Bは61/67でCと並んだが、CERは4.95%で再集計SFT2 baselineの4.39%より0.56ポイント高い。見えない用語除外のCERは5.29%で、A/B/Cより低かった。valはB-2Bが今回の比較で最良（3.28%、1329/1427）で、BよりCERを0.19ポイント下げた。test-novelはB/CよりCERが約1ポイント高く、用語正答数も12語少なかった。SFT2 baselineとの直接比較は、MLXとTransformers BF16のruntime差を含む。すべて単一seedであり、seed間のばらつきは未測定。

### 入力長と整形時間

整形時間はbatch生成wall timeを件数で割ったthroughput換算値で、単発遅延ではない。音声長はmanifestに無く、音声長別の遅延は評価できていない。

| 評価 | 条件 | 平均入力token | 平均prompt token | 整形時間（秒/件） | ASR込み中央値 / p90（秒） |
| --- | --- | ---: | ---: | ---: | ---: |
| 本人50件、全用語 | B | 60.38 | 478.94 | 0.1535 | 0.533 / 0.704 |
|  | B-2B | 60.38 | 478.94 | 0.1440 | 0.528 / 0.702 |
| 本人50件、見えない用語除外 | B | 60.38 | 530.30 | 0.1503 | 0.530 / 0.701 |
|  | B-2B | 60.38 | 477.32 | 0.0543 | 0.434 / 0.603 |
| val 1,000件 | B | 65.20 | 500.10 | 0.0526 | 0.392 / 0.623 |
|  | B-2B | 65.20 | 500.10 | 0.0530 | 0.394 / 0.628 |
| test-novel 500件 | B | 71.33 | 568.38 | 0.0662 | 0.524 / 0.815 |
|  | B-2B | 71.33 | 568.38 | 0.0701 | 0.525 / 0.819 |

評価出力はfacultyの`runs/formatter-sft3/b-2b-current-20261122/`と`runs/formatter-sft3/test-novel-b-2b-20261122/`に保存した。mainの評価集計表は`current-devuser-s50-a-b-c-b2b.report.txt`、`current-devuser-s50-no-unseen-a-b-c-b2b.report.txt`、`current-val-a-b-c-b2b.report.txt`、`current-test-novel-a-b-c-b2b.report.txt`にある。学習ログと使用率は`~/voiceime-queue/done/10-formatter-r3-b2b-sft3.{log,util}`、評価ジョブの記録は`~/voiceime-queue/done/30-formatter-r3-b2b-{current-eval,testnovel-eval}.{log,util}`。

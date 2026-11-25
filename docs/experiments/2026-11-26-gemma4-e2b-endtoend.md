# Gemma 4 E2B を音声から直接整形する形に学習し直した結果（2026-11-26）

**音声を直接聞く Gemma 4 E2B（LoRA で1エポック学習、1本）は、今の構成（認識2つ＋整形モデル F3b-sub-soup01）を置き換える水準に届かなかった。通常の val では CER 2.57%→3.70%（差 +1.13ポイント、95%区間 +0.69〜+1.59）、用語 1,356→1,337/1,427 と悪化し、特殊な読み（val-custom 735→655/999、add-custom 481→449/500）も悪化した。一方、評価専用の test-novel では用語 428→455/500 と増え、CER は 3.13%で同じだった。**

- 判定の限界：学習は1本だけ。今の整形モデルでは seed だけで用語16語・CER 0.37ポイント程度動くので、これより小さい差は判定できない。val の CER の悪化（+1.13）、val-custom（−80語、CER +2.59）、add-custom（−32語、CER +2.13）はこの幅を大きく超える。test-novel の用語の増加（+27語）も幅を超えるが、評価専用の集合なので選択には使わない。
- 悪化の中身（事実）：val の言い直し行の CER 6.34→8.96%、箇条書き行 4.80→6.78%、発話に無い用語の挿入 49→61回。特殊な読みでは、対象語が一覧に載っている行の正答は同じ（val-custom 531→534、add-custom 400→398）で、一覧に載っていない行だけが減った（204→121、81→51）。
- 学習前の E2B（指示文と一覧だけ）は val 先頭200行で用語 195/256・CER 74.2%。19行で指示文への返答や一覧の書き写しを長く出した。学習後は 240/256・3.00%（同じ200行で soup01 は 234/256・3.56%）。
- 推測：(1) 一覧に無い慣習読みの語は、今の構成では認識結果の文に表記が出る場合があり、E2B は音声だけでは書けない。(2) 今の整形モデルは音声の無い行（29,442行）と用語を差し替えた拡張（36,778行）でも2エポック学んでいるが、E2B は音声つきの 82,086行を1エポックだけ学んだ。内部valの損失は最後まで少しずつ下がっていた（4,750ステップ 0.0937 → 5,000ステップ 0.0935）。
- 進める価値：今の形のまま既定に入れる価値は無い。test-novel の用語の伸び（初めて見る語に強い）は続けて調べる価値がある。ただし評価で使った一覧は Haas と Qwen の認識結果から選んでおり、E2B だけで動かすには一覧の作り方を別に決める必要がある（要確認）。

## 結果

### 評価5集合（今の構成と同じ採点、同じ一覧）

差は Gemma − soup01。CER の差はポイント、括弧内は95%区間（行の復元抽出2,000回、seed 0。今の構成の評価と同じ方法）。用語・対象語の「入れ替わり」は、同じ行で片方だけが正答した数（Gemma だけ・soup01 だけ）。挿入は、発話に表記も読みも無い用語が出力に現れた回数。

| 集合 | 指標 | 今の構成（soup01） | Gemma 4 E2B | 差 |
|---|---|---:|---:|---|
| val | 用語 /1,427 | 1,356 | 1,337 | −19（入れ替わり 29・48） |
| val | CER | 2.57% | 3.70% | +1.13（+0.69〜+1.59） |
| val | 言い直し行CER（203行） | 6.34% | 8.96% | +2.62（+0.73〜+4.62） |
| val | 箇条書き行CER（84行） | 4.80% | 6.78% | +1.98（+0.65〜+3.46） |
| val | 挿入 | 49 | 61 | +12 |
| val-custom | 対象語 /999 | 735 | 655 | −80（入れ替わり 39・119） |
| 　 | うち一覧あり／なし | 531／204 | 534／121 | +3／−83 |
| val-custom | CER | 6.53% | 9.12% | +2.59（+1.83〜+3.29） |
| add-custom | 対象語 /500 | 481 | 449 | −32（入れ替わり 6・38） |
| 　 | うち一覧あり／なし | 400／81 | 398／51 | −2／−30 |
| add-custom | CER | 1.53% | 3.66% | +2.13（+1.30〜+3.08） |
| test-novel（評価専用） | 用語 /500 | 428 | 455 | +27（入れ替わり 33・6） |
| test-novel（評価専用） | CER | 3.13% | 3.13% | −0.00（−0.62〜+0.61） |
| test-novel（評価専用） | 言い直し行CER（111行） | 5.74% | 6.13% | +0.39（−1.83〜+2.61） |
| test-novel（評価専用） | 箇条書き行CER（50行） | 6.76% | 6.76% | 0.00（−1.61〜+1.60） |
| test-novel（評価専用） | 挿入 | 41 | 38 | −3 |
| novel-custom（評価専用） | 対象語 /63 | 22 | 26 | +4（入れ替わり 4・0） |
| novel-custom（評価専用） | CER | 9.64% | 9.52% | −0.13（−1.04〜+0.76） |

- 推論は5集合とも、生成の上限（512 token）で打ち切られた行が0行だった。
- 採点の前に、soup01 の評価出力を同じ関数で採点し直し、記録（`~/voiceime-work-f3b/seeds/scores.json`）と全項目で一致することを確かめた。区間は、記録にある soup01 − F3b-sub の区間を全9区分で再現してから計算した。

用語を、評価時の一覧に載っていたかで分けた正答数（val、test-novel）：

| 集合 | 一覧 | 用語の数 | soup01 | Gemma |
|---|---|---:|---:|---:|
| val | あり | 1,304 | 1,277 | 1,268 |
| val | なし | 123 | 79 | 69 |
| test-novel（評価専用） | あり | 429 | 405 | 421 |
| test-novel（評価専用） | なし | 71 | 23 | 34 |

### 学習前と学習後（val の先頭200行）

学習前のモデルは val の先頭200行だけ測った。比較のため全モデルを同じ200行・同じ指標関数で数えた。

| モデル | 用語 /256 | CER |
|---|---:|---:|
| 学習前の E2B（指示文と一覧だけ） | 195 | 74.21% |
| 試走後（2,000行・250ステップ） | 225 | 5.30% |
| 本走後（Gemma 4 E2B） | 240 | 3.00% |
| 今の構成（soup01） | 234 | 3.56% |

- 学習前の E2B は、200行のうち19行で正解文の2倍を超える長さを出した（指示文への返答、コード例の説明、指示文や用語集の書き写し）。2行は上限の512 token まで生成した。102行でフィラー（えーと、えっと、あの）が残った。CER が大きいのは主にこの長い出力のため。
- この200行では本走後の E2B が soup01 より良いが、val 全体（1,000行）では悪い。200行は全体を代表しない。

## 条件

| 項目 | 今の構成（比較対象） | Gemma 4 E2B（今回） |
|---|---|---|
| 入力 | Haas・Qwen3-ASR の認識結果の文＋用語の一覧 | 音声1つ（16kHz・モノラル）＋指示文＋用語の一覧。認識結果の文は入れない |
| モデル | 整形モデル F3b-sub-soup01（Qwen3.5-0.8B、seed 0・1 の重みの平均） | `google/gemma-4-E2B-it`（bf16）＋LoRA。学習は1本（seed 0） |
| 学習材料 | F3b-sub 111,528行（音声なしの行は合成の認識誤りで補う） | F3b-sub のうち合成音声と保存済みの一覧がある 82,086行（265時間） |
| 学習時の一覧 | selector の一覧（上限20）＋無作為の語0〜8語、並べ替え | 同じ（同じ一覧のファイルと同じ処理） |
| 評価時の一覧 | 上限48、F3の辞書、Haas と Qwen の仮説から選んだ保存済みの一覧 | 同じファイル（`~/voiceime-work-f3custom/evaluation/inputs/<集合>/glossary.jsonl`） |
| 採点 | `score_f3.regular`・`custom`（seeds と同じ） | 同じ。soup01 の記録を全項目で再現してから採点 |

この比べ方では、一覧（認識結果から選んだもの）は両方で同じなので、差は「整形モデル＋認識結果の文」と「音声を直接聞く E2B」の違いだけになる。ただし一覧自体は Haas と Qwen の仮説から選んでいるので、E2B だけで動かす場合には別の一覧の作り方が要る（要確認を参照）。

### 学習材料

| 項目 | 値 |
|---|---|
| F3b-sub の学習行 | 111,528行 |
| 使った行 | 82,086行（full-scratch 66,489、train-custom 6,357、add-train 9,240）。言い直し 18,349行、箇条書き 7,655行 |
| 除いた行 | 保存済みの一覧（実際の認識結果から選んだもの）が無い 29,442行。このうち音声があるのは198行だけで、残りは音声が無い |
| 音声の形式 | 全行 16kHz・モノラル |
| 音声の長さ | 平均 11.6秒、中央値 10.8秒、10%点 4.6秒、90%点 19.8秒、99%点 25.1秒、最大 30.0秒 |
| 30秒を超える行 | 0行（ちょうど30.0秒が15行） |
| 長さの分布（5秒ごと） | 0〜5秒 10,057、5〜10秒 26,219、10〜15秒 23,333、15〜20秒 14,727、20〜25秒 6,854、25〜30秒 881、30秒 15 |
| 音声の場所 | 6つの合成の manifest から行IDで引き、manifest の発話文が学習行の発話文（かな・英字混じり・元の形のどれか）と一致することを確かめた（[material-audit.json](../../runs/gemma4-e2b/material-audit.json)） |
| 評価集合の音声 | val 1,000行、test-novel 500行、val-custom 999行、novel-custom 63行、add-custom 500行。全行で採点の manifest と行ID・正解文が一致。30秒超 0行 |

- 一覧の作り方（[loader-audit.json](../../runs/gemma4-e2b/loader-audit.json)、全行を seed 0 で1回ずつ作った場合）：一覧の長さは20語が 71,475行、20語未満が 10,611行（0語が373行）。正解の用語のうち一覧に載ったのは 78,883/104,145（75.7%）。残りは selector の取りこぼしで、今の整形モデルの学習と同じ状態。
- omitted 語の規則：F3b-sub には書き換え用の `cue_rewrite` を持つ行が無かった（0行）。`katakana_terms` を持つ1,593行では、その表記を一覧から除く処理を今の学習と同じく当てた。
- 上限：F3b-sub の学習行は全行が上限20（学習時に20〜48でばらつかせてはいない）。このため上限20のまま使った。評価は上限48。
- token の長さ：学習行の無作為2,000行で中央値548・最大1,055（音声は1秒25 token）。損失がかかる token は中央値26・最大77。評価集合の最大は1,310。

### 学習の設定

公式の手引き（音声の LoRA、学習の勧め、データの形式）を出発点にした。

| 項目 | 値 | 公式との違い |
|---|---|---|
| 読み込み | bf16、`AutoModelForMultimodalLM` | 同じ（一律の4bit化はしない） |
| LoRA | r=32、alpha=64、dropout 0、q/k/v/o/gate/up/down、音声・画像の塔は除外 | 同じ。学習する重み 48,316,416（全体の0.94%） |
| 損失から外す部分 | 「`<\|turn>model\n`」まで（指示文・一覧・音声）、padding、音声の token（256000、258881、258883） | 同じ。損失は整形済みの文と終端の `<turn\|>` だけ |
| 学習率・スケジュール | 1e-4、cosine、warmup 5%、AdamW（torch）、weight decay 0、勾配の上限1.0 | 同じ（勧めの8bit AdamW・weight decay 0.01 は使っていない） |
| バッチ | 1回8行×勾配の累積2＝実効16 | 手引きの例は実効8。勧めの16〜32に合わせた |
| エポック | 1（5,131ステップ） | 手引きの例は2（下の「本走の長さ」） |
| その他 | 勾配チェックポイント（`use_reentrant=False`）、seed 0、DataLoader の worker 8 | 同じ |
| 内部val | val-select の970行（今の整形モデルの best の選択と同じ行）、一覧は今の学習の内部valと同じ（上限20）。250ステップごとに損失を測り最小を best に | 手引きは毎エポック |
| 学習の枠組み | transformers の `Trainer` | 手引きは trl の `SFTTrainer`（`skip_prepare_dataset` で実質同じ） |
| 指示文 | 「音声を聞き、整形した文だけを出力してください。フィラーと言い直す前の語句は消し、句読点を付け、数字は算用数字で書きます。用語集の「→」の左の読みで話された語は、右の表記で書きます。」の後に「用語集:」と一覧（今の整形モデルと同じ「- 読み → 表記」の形） | 音声を先、文字を後に置くのは手引きと同じ |
| 推論 | 貪欲法、`<eos>` か `<turn\|>` で停止、上限512 token、LoRA を統合して bf16 | 手引きは出力の1行目だけを残すが、箇条書きの正解文に改行がある（7,655行）ため改行は残した |

### 試走と本走の長さ

| 項目 | 試走 | 本走 |
|---|---|---|
| 行 | 無作為の2,000行（seed 0） | 全 82,086行 |
| 長さ | 2エポック・250ステップ | 1エポック・5,131ステップ |
| 内部val | 970行の先頭200行、50ステップごと | 970行、250ステップごと（1回 約30秒） |
| 内部valの損失 | 1.838 → 0.201（50）→ 0.154（250） | 1.862 → 0.188（250）→ 0.121（1,500）→ 0.104（2,500）→ 0.0967（4,000）→ **0.0935（5,000、best）**→ 0.0936（5,131） |
| 学習の損失（25ステップの平均） | 1.60 → 0.10 | 1.66（25）→ 0.108（2,575）→ 0.091（5,125） |
| 1ステップ（評価を除く平均） | 1.88秒 | 1.86秒 |
| 最大メモリ（確保量） | 40.6GiB | 41.5GiB |
| 所要時間 | 学習 8.7分、ジョブ全体 11分 | 学習 2時間51分（10,236秒）、ジョブ全体 2時間55分（推論5集合 約4分を含む） |

本走の長さの決め方：試走の1ステップ1.88秒から、全行1エポック（5,131ステップ）は学習 約2.7時間＋内部val 21回 約11分、全行2エポックは 約5.4時間＋約22分＝約5.7時間と見積もった。2エポックは上限の6時間に対して余裕が5%しかなく、同じジョブで評価の推論も行うため、行数を減らさずエポックを1にした（行の多さを優先）。実際は2時間55分で終わった。

best は内部valの損失が最小の5,000ステップ。保存した重み（`runs/main/best`）が checkpoint-5000 と全410テンソルで一致し、非有限値が0件であることを確かめた。

## 誤りの内訳

val で、行ごとの編集数が soup01 より多い行は169行、少ない行は85行、同じ行は746行。それぞれから無作為に20行（seed 0）を取り出して読み、行の主な誤りを1つの型に数えた（[val-sample.json](../../runs/gemma4-e2b/val-sample.json)）。「良い行」は soup01 の誤りを Gemma が出さなかった行で、型は soup01 の誤り。

| 型 | Gemma が悪い20行 | Gemma が良い20行（soup01 の誤り） |
|---|---:|---:|
| 用語の聞き違い・書き違い | 8（うち一般語を一覧の語に置き換えた 3） | 5（うち一覧の別の語に置き換えた 1） |
| 言い直し（取り消した語句が残る、取り消していない語句まで消す） | 4 | 4 |
| 脱落（言い直しでない語句を消す） | 2 | 4 |
| 挿入（フィラーの残り、余計な助詞） | 2 | 3 |
| 箇条書き | 0 | 2 |
| 一般語の聞き違い（数字を含む） | 3 | 0 |
| 表記の揺れ（使いかた／使い方など） | 1 | 2 |

- 用語：Gemma が悪い行では、TUI→t.Query、Oh My Zsh→Oauth2、REST API→Presto API、LayerNorm→LayerNormalization、eval→evaluate のように、音声から別の語を選んだ。リシェイプ→torch.reshape、パーミュート→torch.permute、チャンク→chan のように、一般語を一覧の語に置き換える誤りもあった（soup01 には AdaGrad を一覧の torch.optim.Adagrad に置き換えた行が1件）。
- 一般語の聞き違いは Gemma だけに出た（5セット→ご設定、で→まで、使用有無→仕様）。認識結果の文を2つ見比べる今の構成では起きにくい誤り。
- 言い直しは両方に同じ数あった。Gemma は取り消した語（PuTTY、RoBERTa、設定）を残す誤りが多く、soup01 は取り消していない語句（Kubelet、ASCII の残し方）を誤った。
- 推測：用語の取り違えと一般語の聞き違いは、音声の聞き取りそのものの誤り。今の構成は認識2つの結果を見比べられるが、E2B は1回の聞き取りしか持たない。

## 要確認

- E2B だけで動かすときの一覧の作り方：今回の評価の一覧は Haas と Qwen の認識結果から選んだもので、E2B だけで動かすときには使えない。E2B が一度書き起こしてから選ぶ（2回呼ぶので遅い）、一覧を固定する、などの方式を決めて測り直す必要がある。決めるまで、今回の val の値は「一覧は今と同じ」という条件付きの値。
- 続けるか：続けるなら次の手は (1) 学習を2エポックにする、または音声の無い行と用語を差し替えた拡張を入れる（今の整形モデルと材料をそろえる）、(2) 認識結果の文も一緒に入れる（音声＋認識結果＋一覧）。どちらも1本ずつでは seed の幅を超える差しか判定できないので、seed を替えた複数本が要る（1本あたり GPU 約3時間）。
- 速度：今回の推論は faculty の GPU（bf16、バッチ16）で、Mac の速度は測っていない。下調べでは MLX 4bit で書き起こしだけ約0.7〜0.9秒で、一覧（上限48で数百 token）を足した速度と、4bit 化による精度の低下は未確認。
- LoRA の重み（193MB、float32）は faculty に置いたまま。Mac で試すには転送か Mac での再学習が要る（25MB を超える転送は今回の範囲外として行っていない）。

## 重みと出力のパス（faculty）

| もの | パス |
|---|---|
| LoRA の重み（best、5,000ステップ） | `~/voiceime-work-gemma/runs/main/best`（`adapter_model.safetensors` 193MB、float32、410テンソル。元のモデルは `google/gemma-4-E2B-it` の snapshot `4adf1574…`） |
| 試走の LoRA の重み | `~/voiceime-work-gemma/runs/pilot/best` |
| 推論出力 | 本走 `~/voiceime-work-gemma/evaluation/main/inference/`、学習前 `evaluation/base/inference/`、試走 `evaluation/pilot/inference/` |
| 採点・見本 | `~/voiceime-work-gemma/evaluation/scores.json`、`evaluation/val-sample.json`（同じものを [scores.json](../../runs/gemma4-e2b/scores.json)・[val-sample.json](../../runs/gemma4-e2b/val-sample.json) に置いた） |
| 学習の記録 | [train_summary-main.json](../../runs/gemma4-e2b/train_summary-main.json)、[train_summary-pilot.json](../../runs/gemma4-e2b/train_summary-pilot.json)、進捗 [PROGRESS.md](../../runs/gemma4-e2b/PROGRESS.md) |

## 実行場所と再現手順

faculty の `~/voiceime-work-gemma/`。GPU はキューが割り当てた1枚（試走・本走とも GPU1）。材料の作成・監査と採点は CPU。既存のデータ、予測、重みは読むだけで書き換えていない。学習用の Python 環境は作業場の `.venv`（プロジェクトの `pyproject.toml` と既存の faculty の環境は変えていない）。モデルは faculty の Hugging Face のキャッシュ（`~/voiceime-work/hf`）に無かったので取得した（snapshot `4adf15748de9e1a0097b6274cee9c15836c41c37`、9.6GB、認証なしで取得できた）。

```bash
# faculty で実行する
cd ~/voiceime-work-gemma
uv venv --python 3.12 .venv && source .venv/bin/activate
uv pip install --index-url https://download.pytorch.org/whl/cu128 torch==2.9.1 torchaudio==2.9.1 torchvision==0.24.1
uv pip install "transformers>=5.10.1" "peft>=0.19.0" "trl>=0.16.0" accelerate soundfile librosa huggingface_hub safetensors numpy rapidfuzz pillow
HF_HOME=~/voiceime-work/hf python -c 'from huggingface_hub import snapshot_download; snapshot_download("google/gemma-4-E2B-it")'
source source/env.sh
CUDA_VISIBLE_DEVICES="" "$PY" source/build_material.py   # 材料と監査（data/）
CUDA_VISIBLE_DEVICES="" "$PY" source/check_loader.py     # 一覧・token の監査（data/loader-audit.json）
cp jobs/81-gemma-pilot-retry1.sh ~/voiceime-queue/pending/   # 試走と学習前の推論（GPU、キュー経由）
cp jobs/82-gemma-train.sh ~/voiceime-queue/pending/          # 本走と評価5集合の推論（GPU、キュー経由）
# 82 の完了後（CPU、今の構成の採点と同じ環境）
source ~/voiceime-work-f3b/score-env.sh && export PYTHONPATH="$HOME/voiceime-work-gemma/source:$PYTHONPATH"
"$PY" source/score_gemma.py evaluation/main/inference evaluation/base/inference   # evaluation/scores.json
"$PY" source/sample_rows.py evaluation/main/inference                            # evaluation/val-sample.json
```

| ファイル | 役割 |
|---|---|
| [build_material.py](../../runs/gemma4-e2b/build_material.py) | 学習行・内部val・評価5集合を音声と結び、長さを監査 |
| [gemma_common.py](../../runs/gemma4-e2b/gemma_common.py) | 指示文、一覧の作り方（今の学習と同じ）、損失の範囲、バッチの作り方 |
| [check_loader.py](../../runs/gemma4-e2b/check_loader.py) | 一覧の長さ、正解語の載り方、token の長さ、損失のかかる部分の監査 |
| [train_gemma.py](../../runs/gemma4-e2b/train_gemma.py) | LoRA の学習（内部valの損失で best） |
| [infer_gemma.py](../../runs/gemma4-e2b/infer_gemma.py) | 評価集合の推論（採点コードが読む形で保存） |
| [score_gemma.py](../../runs/gemma4-e2b/score_gemma.py) | soup01 の記録を再現してからの採点、入れ替わり、95%区間、val 先頭200行の比較 |
| [sample_rows.py](../../runs/gemma4-e2b/sample_rows.py) | val で悪い行・良い行を各20行取り出す |
| [env.sh](../../runs/gemma4-e2b/env.sh) | 環境とパス |
| [jobs/](../../runs/gemma4-e2b/jobs/) | キューに置いたジョブ。80 は起動時の失敗（プロセス名を替えると venv の場所を見失った）、81 がその直し |
| [packages.txt](../../runs/gemma4-e2b/packages.txt) | 学習環境のパッケージと版（主なもの：torch 2.9.1+cu128、torchaudio 2.9.1、torchvision 0.24.1、transformers 5.24.1、peft 0.22.0、trl 1.19.0、accelerate 1.16.0、soundfile 0.14.0、librosa 1.0.1、huggingface-hub 2.4.0、safetensors 0.8.0、pillow 13.0.0、rapidfuzz 3.14.6、numpy 2.5.5。trl は入れたが学習には transformers の `Trainer` を使った。pillow・torchvision は processor の読み込みに必要、rapidfuzz は用語集の共通処理に必要） |

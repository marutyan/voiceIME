# 新しいASR（Kanaria v1.0、Cohere Transcribe 2.0）の比較と、たまった訂正74件の点検（2026-12-12）

## 結論

- **Cohere Transcribe 2.0は補助ASRとして今のQwen3-ASRより良い（事実）**。単体で、本人録音の正解の語が整形の候補に入る割合が最も高く（141/220、Qwen3-ASRは125）、公開ベンチマークのADLIBとasr-ja-benchでも最も良い。補助ASRをCohereに替えてエンジン全体で測ると、訂正74件のうち本人の直した文と一致する件数が6件から17件に増え、悪くなった訂正は0件だった。ただし遅延が中央値で+0.14秒増え、p90が1.15秒で目標の1秒を超えた。
- **Cohere Transcribe 2.0 Nanoは速さを優先する場合の候補（事実）**。補助ASRにすると今より速く（中央値0.65→0.53秒、p90 0.94→0.78秒）、訂正の一致は16件に増えるが、本人録音の用語は168→165/220に減る。
- **Kanaria v1.0は主ASRの置き換えにならない（事実）**。単体の精度はHaasとほぼ同じで（候補に入る語129と130）、少し速いだけである。speech.cppでは用語のヒント（keywords）を受け付けないため、今のHaasのヒント付き2回目の認識を失う。
- **辞書に登録した語でも、訂正の多くは今も直らない（事実）**。訂正74件を今の既定の構成で通し直すと、直した文と一致したのは6件だった。原因の中心は、ASRが用語を一般語や漢字（DETR→データ・ギター、Ubuntu→文通・分別）で書き、辞書の読みと照合できないことである。
- **訂正74件で整形モデルを追加学習するのはまだ早い（提案）**。件数が少なく誤りの種類に偏りがある。まずは回帰テスト（変更の前後で同じ誤りが出ないか）として使い、追加学習は後述の条件がそろってから検討する。

![ASRの比較](../../figures/asr-kanaria-cohere/asr-comparison.png)

## 1. 比べたASR

| 名前 | モデル | 動かし方 | 大きさ |
| --- | --- | --- | --- |
| haas-q8（今の主ASR） | Haas-ja-v1.0 Q8_0 | speech.cpp 0.11.0（アプリと同じ） | 0.6B |
| kanaria-greedy / beam | [Parakeet-Inc/kanaria](https://huggingface.co/Parakeet-Inc/kanaria) v1.0 Q8_0 | speech.cpp 0.17.0 | 262M |
| cohere2-ja | [CohereLabs/cohere-transcribe-2.0](https://huggingface.co/CohereLabs/cohere-transcribe-2.0) Q8_0、言語`ja`を指定 | speech.cpp 0.17.0 | 2.1B |
| cohere2-nano-ja | 同 Nano Q8_0、言語`ja` | speech.cpp 0.17.0 | 456M |
| qwen3-asr-0.6b-8bit（今の補助ASR） | Qwen3-ASR 0.6B 8bit | mlx-audio 0.6.7 | 0.6B |

- speech.cpp 0.17.0はGitHubのリリース版（`speech-0.17.0-macos-arm64-metal.zip`、SHA-256照合済み）を`models/asr/speech.cpp-0.17/`に置いた。アプリが使う0.11.0には触れていない。重みは`speech pull`で取得し、カタログのSHA-256と照合された。
- KanariaとCohereは、speech.cppでは用語のヒントを受け付けない（Kanariaの説明に「Parapper's hotwordsは非対応」、Cohereのモデルカードに「custom vocabulary lists are not supported」）。
- どれもヒントなしで1回だけ認識した。遅延は音声を渡してから文字が返るまでで、M3 Pro上で他の計測と並行させずに測った（ADLIBの遅延を除く）。

## 2. ASR単体の結果

### 本人録音（台本ありの4組184発話、用語220語）

| ASR | CER | 用語（正しい表記） | 用語（表記か読み） | 正解の語が候補に入った数 | 遅延 p50 / p90 |
| --- | ---: | ---: | ---: | ---: | ---: |
| haas-q8 | 22.7% | 7 | 82 | 130 | 0.088 / 0.134秒 |
| kanaria-greedy | 21.9% | 7 | 116 | 129 | 0.077 / 0.099秒 |
| kanaria-beam | 21.6% | 7 | 117 | 130 | 0.106 / 0.139秒 |
| **cohere2-ja** | **20.8%** | **64** | **140** | **141** | 0.338 / 0.525秒 |
| cohere2-nano-ja | 21.7% | 46 | 118 | 131 | 0.126 / 0.193秒 |
| qwen3-asr-0.6b-8bit | 27.1% | 31 | 86 | 125 | 0.322 / 0.467秒 |

- CERは、正解と出力の両方で用語の表記を読みへ置き換えてから測った。正解は台本で、本人の実際の読み（「えーと」と「えっと」、繰り返しなど）と少しずれるため、値は全体に高い。ASRどうしの比較にだけ使う。
- 「候補に入った数」は、ASRの出力からエンジンと同じ候補選び（既定の辞書2,004語、除く語、上限24）をしたとき、正解の語が候補に入った数。主ASRを替える価値は、CERよりこちらで決まる。
- 訂正の音声74件（正解は本人が直した文）でのCERは、haas 19.3%、kanaria 22.4%、cohere2 17.3%、nano 19.0%、qwen3 22.0%。

### 公開ベンチマーク

[ADLIB devterm](https://zenn.dev/holotherapper/articles/adlib-asr-bench)（開発者が日英混在で話した247発話、0.89時間、話者3人、CC BY-NC-SA 4.0、`holotherapper/adlib-devterm` revision c00fea2）を手元で測り、ADLIB本体（commit 65266dd）で採点した。ADLIBのCERは句読点・空白・大文字小文字を区別するので、値は高めに出る。用語の「英字のみ正解」は`Docker`のような語、「カタカナも正解」は`deploy`/`デプロイ`のような語。

| ASR | CER | 用語（全体） | 英字のみ正解の語 | カタカナも正解の語 |
| --- | ---: | ---: | ---: | ---: |
| haas-q8 | 47.6% | 8.4% | 0.6% | 68.5% |
| kanaria-greedy | 51.7% | 8.2% | 0.5% | 67.4% |
| kanaria-beam | 51.6% | 8.3% | 0.6% | 67.4% |
| **cohere2-ja** | **41.0%** | **26.7%** | 19.7% | **80.9%** |
| cohere2-nano-ja | 43.4% | 22.1% | 14.9% | 77.5% |
| qwen3-asr-0.6b-8bit | 44.1% | 25.7% | 20.0% | 69.7% |
| 参考（記事の値）Qwen3-ASR-1.7B | 41.7% | 28.9% | | |
| 参考（記事の値）lilfugu-experimental | 15.9% | 68.1% | | |

手元のQwen3-ASR 0.6Bが記事の1.7Bの値に近いことから、採点の手順は記事と揃っていると判断した。30秒を超える23発話でも、出力が途中で切れていないことを確かめた（出力と正解の文字数の比が短い発話と同じ）。

asr-ja-bench（5種の公開評価、18,318発話、jacer 1.2のstrict CER）は手元では測らず、公開値を並べた：Cohere 2.0 5.73%、Haas 6.12%、Kanaria 6.28%（beam 6.21%）、Cohere Nano 8.02%、Qwen3-ASR 0.6B 9.77%。出典はHaasのモデルカード（Haas、Qwen3-ASR）とspeech.cpp 0.17.0の各モデルの説明（Kanaria、Cohere、Q8_0での値）。以前の手元の計測（2026-12-02）で、FLEURSのHaasの値が公開値と一致することは確かめてある。

## 3. エンジン全体の結果（補助ASRを替える）

主ASR（Haas、ヒント付き2回目の認識あり）、整形モデル（F1011-w33）、辞書は今の既定のまま、補助ASRだけを替えた。`current`はアプリの既定と同じ構成。

| 構成 | real1〜4のCER | real1〜4の用語 | real4の用語 | 訂正74件の一致 | 訂正74件のCER | 遅延 p50 / p90 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| current（補助：Qwen3-ASR） | 5.68% | 168/220 | 39/45 | 6 | 12.7% | 0.65 / 0.94秒 |
| 補助：Cohere 2.0 | 5.58% | 170/220 | 41/45 | **17** | 11.5% | 0.79 / 1.15秒 |
| 補助：Cohere Nano | 5.60% | 165/220 | 37/45 | 16 | 12.0% | **0.53 / 0.78秒** |

- currentのreal4（39/45、CER 7.26%）は12月7日の記録と一致し、手順の再現を確かめた。
- 遅延はreal1〜4の184発話の値。先読み（キーを押している間に認識を始める仕組み）は使っていないので、アプリでの体感の遅延は不明（要確認）。
- 補助をCohere 2.0にして直った訂正は11件、悪くなった訂正は0件：DETR 3件（DATA・Gita→DETR）、Ubuntu 1件、フロード→Claude、「生麦生米生卵」の「生麦」の脱落 3件、「提出回数」の「提出」の脱落、レートリミット→Reddit、つなぎ言葉の残り1件（「まあ、」）。
- ADLIBでのエンジン全体は、currentがCER 34.2%・用語41.8%、補助Cohere 2.0がCER 31.4%・用語41.4%。ADLIBの1発話は最長90秒で、アプリなら無音で区切る長さを1回で処理している。この2本は他の計測と並行させたので遅延は比べない。

## 4. 訂正74件の点検（辞書と追加学習）

### 記録の量

- 訂正は12月5日〜12日に74件（Muse 27、Herdr 22、Chrome 14、Slack 6、LINE 5）。同じ期間の利用は323発話なので、約23%を直している。
- 音声が残るのは訂正した74件だけで、直さなかった発話の音声は残っていない。
- Quick Fixの「ユーザー辞書にも追加する」は一度も使われていない（74件すべてで`added_to_glossary`が空）。本人用の辞書（`data/user/glossary.jsonl`、115語、最終更新12月7日）には、あすけん、fric、YASAKANI、SO-HOTA、marutyan/dotfilesなど訂正に出た語が別の方法で足されている。

### 今の構成でも直らない誤りの内訳

訂正74件を今の既定の構成で通し直した結果を、筆者が1件ずつ読んで分けた（主な原因で1件1分類。境界のものは推測を含む）。

| 原因 | 件数（約） | 例 | 効く対策 |
| --- | ---: | --- | --- |
| 登録済みの語を、ASRが一般語・漢字・別の語で書く | 30 | DETR→データ・ギター・リーター（12件）、Ubuntu→文通・分別（4件）、Codex→オーデックス、Skills→ヒルズ | 補助ASRの改善（Cohereで一部直る）。辞書の読みでは照合できない |
| 辞書に無い語 | 10 | Neon、Orchestrator、Sol、Hydrogen、Computer Use、RF-DETR、YOLO11/26、Blender、サチる、レートリミット | 辞書への登録 |
| 整形モデルが無関係な英字の語を入れる | 10 | お金がかかる→Oxford-IIIT、診断→Diagnosis、トグル→Toggl Track、分類器→Classification器、ザー→Zarr | 整形モデルの学習（一般語を残す例を増やす）。候補に無い語が大半なので辞書では止まらない |
| ASRの一般語の誤り | 12 | 輝度→軌道・起度、明示→明治、規約→飛躍、委譲→移動 | 補助ASRの改善、ASRの追加学習 |
| 整形モデルが語を落とす | 4 | 生麦生米生卵→生米生卵、提出回数→回数 | 補助ASRをCohereにすると4件とも直る |
| 言い回しの変更・その他 | 残り | 本人が言っていない語を足した直し、言い直しの扱い | 対象外 |

### 辞書について分かったこと

- **辞書への登録だけで直る誤りは限られる（事実）**。訂正に出た語の多くはすでに辞書にあるが、通し直しで直ったのはSkills、Hooks、ADR、AGENTSなど、ASRが読みどおりのカタカナで書いた場合だけだった。
- 未登録の約10語（上の表）は足せば効く見込みがある（推測）。ただし、Neon、Sol、Hydrogenのような一般語とも読める語は、話していない文に英字で出る誤りを増やす恐れがある。足す前に、一般会話の合成150文で話していない用語が増えないかを確かめる。
- DETRのように本人の読み（ディータ）が一般語（データ）と同じ音の語は、辞書でも整形モデルでも決めきれない。補助ASRをCohereにすると12件中3件が直る。

### 追加学習について分かったこと

- **整形モデル**：74件の中で整形モデルの学習で直すべき誤りは、無関係な英字の語を入れる約10件と、語を落とす4件である。以前、598件だけで学習し直した案（2026-12-05のC）は本人の録音で整形が崩れた。14件前後で学習しても同じ危険が大きい（推測）。今の74件は、学習データの種（似た一般語を含む文を合成して数を増やす）と回帰テストに使うのがよい（提案）。
- **ASR**：一般語の誤り約12件と、用語を一般語で書く約30件はASR側の問題である。本人の音声で主ASRを追加学習すれば効く可能性はあるが、74件（数分）では足りない。2026-12-07の補助ASRの学習は、合成音声と朗読だけで学習して自然な発話で崩れた。本人の自然な発話の音声が数時間あれば試す価値がある（推測）。今は訂正した発話の音声しか残らないので、たまらない。

## 5. 判断してほしいこと

1. 補助ASRをCohere Transcribe 2.0（精度優先、遅延+0.14秒）とNano（速さ優先、用語-3語）のどちらにするか、または替えないか。替える場合は、エンジンがspeech.cpp 0.17.0を使えるようにする変更が要る（今は試験用の入口`runs/asr-kanaria-cohere/engine_with_new_asr.py`で動かしている）。採用前に、アプリの先読みを含めた実際の遅延を本人の利用で確かめたい。
2. 未登録の約10語を辞書に足すか。足す場合は一般会話で話していない語が増えないかを確かめてから既定にする。
3. 直さなかった発話も含め、すべての発話の音声を手元に残すか（`data/user/`、gitの管理外）。本人の音声のベンチマークを増やし、将来ASRを追加学習するためのデータになる。直さなかった発話は「出力が正しかった」とみなせる例になる。保存の量は1発話あたり数百KBで、323発話で約100MB（推測）。

## 6. 再現の手順（手元のMac、リポジトリの直下で）

```bash
# ASR単体（本人録音と訂正の音声、ADLIB）
PYTHONPATH=src .venv/bin/python runs/asr-kanaria-cohere/run_eval.py haas-q8 kanaria-greedy kanaria-beam cohere2-nano-ja cohere2-ja qwen3-asr-0.6b-8bit
PYTHONPATH=src .venv/bin/python runs/asr-kanaria-cohere/summarize.py haas-q8 kanaria-greedy kanaria-beam cohere2-ja cohere2-nano-ja qwen3-asr-0.6b-8bit
PYTHONPATH=src .venv/bin/python runs/asr-kanaria-cohere/candidate_recall.py haas-q8 kanaria-greedy kanaria-beam cohere2-ja cohere2-nano-ja qwen3-asr-0.6b-8bit
uv run --no-project --with pyarrow --with soundfile --with soxr python -I runs/public-bench/prepare_adlib.py
PYTHONPATH=src .venv/bin/python runs/asr-kanaria-cohere/run_eval.py --adlib haas-q8 kanaria-greedy kanaria-beam cohere2-nano-ja cohere2-ja qwen3-asr-0.6b-8bit
# エンジン全体（訂正の音声と本人録音、ADLIB）
PYTHONPATH=src .venv/bin/python runs/asr-kanaria-cohere/replay_corrections.py --label current
PYTHONPATH=src .venv/bin/python runs/asr-kanaria-cohere/replay_corrections.py --label aux-cohere2 -- --aux-asr cohere2-ja
PYTHONPATH=src .venv/bin/python runs/asr-kanaria-cohere/summarize_e2e.py current aux-cohere2 aux-cohere2-nano
PYTHONPATH=src .venv/bin/python runs/asr-kanaria-cohere/replay_corrections.py --adlib --label current
uv run --no-project --with 'jiwer>=3,<4' --with numpy python -I runs/public-bench/score_adlib.py adlib-haas-q8 e2e-adlib-current
# 図
uv run --no-project --with matplotlib python -I figures/asr-kanaria-cohere/make_figure.py
```

書き起こしは本人の発話なので`data/asr-kanaria-cohere/`（gitの管理外）にあり、リポジトリには集計値（`runs/asr-kanaria-cohere/summary*.json`、`runs/public-bench/adlib-summary.json`）だけを置く。

## 7. 評価の限界

- 本人録音の4組は台本の読み上げで、自由な発話の値は訂正74件でしか見ていない。訂正74件は「誤った発話」だけを集めたもので、補助ASRを替えたときに、今は正しく出ている自由な発話が悪くならないかは測れていない（不明）。本人録音real1〜4ではCERと用語に大きな後退はなかった。
- 訂正の正解は本人が直した文で、言っていない語を足した直しや言い回しの変更を含む。一致の件数は目安である。
- エンジン全体の比較はseedや繰り返しのばらつきを測っていない（整形は貪欲法なので出力は決まるが、遅延はぶれる）。
- 誤りの内訳は筆者の手作業の分類で、件数は概数である。

## 8. 追記：採用したことと、モデル名の辞書の評価（同日）

- 本人の決定で、補助ASRの既定をCohere Transcribe 2.0（`cohere-transcribe-2.0-speechcpp-q8_0`）に替えた。エンジンはspeech.cpp 0.17.0を`models/asr/speech.cpp-0.17/`から呼ぶ。
- 本人の依頼で、よく口にするモデル名・エージェント名32語を`data/text/glossary-models.jsonl`に入れ、既定の辞書に加えた。読みは仮で、本人に確認中である（要確認）。
- 辞書なし・ありを、補助ASRをCohereにした同じ構成で比べた（`cohere-nomodels`、`cohere-models`）。

| 評価 | 辞書なし | 辞書あり |
| --- | ---: | ---: |
| 一般会話の合成150文：正解に無い英字の語が出た発話 | 6 | 6（150文の出力がすべて同じ） |
| 訂正74件：本人の直した文と一致 | 17 | 19 |
| 本人録音real1〜4：用語 | 170/220 | 169/220 |

- 辞書ありで正しく出るようになった訂正：YOLO26・YOLO11、RF-DETR、Neon・Hydrogen、Neon・Orchestrator、Computer Use、Blender。real1〜4の1語の差は、モデル名と関係のない1発話（Sync-BNの表記）の揺れである。
- 一般会話で話していない語は増えなかった。ただし一般会話の150文は合成音声で、モデル名と同じ音の一般語（ネオン、ソル、ハイクなど）を含む文は少ない。本人の利用で出過ぎが見えたら、その語を外す。
- この2本は並行で走らせたので、遅延は比べていない。
- 同日、すべての発話の音声を`data/user/utterances_audio/`に残す変更（履歴に`audio_path`などを追加）と、整形の先読みを使えなかった理由（`speculation_format_miss`）を履歴に残す変更も入れた。実際の利用（直近120回）では、ASRの先読みは77%で当たる一方、整形の先読みは59回中9回しか当たっていない。理由が分かれば、キーを離した後の整形の待ち（中央値0.25秒）を減らせる見込みがある（推測）。

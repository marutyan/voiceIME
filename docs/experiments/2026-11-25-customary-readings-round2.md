# IT用語の慣習読み 第2回：読みの統合、評価セットの拡大、学習材料

読みを統合し、既存1,764語に1,849読み、用語集に無い4,630語を足した。上限48・FULL-scratchで対象語を正しく書けた件数は、val-customで473→571/999、novel-customで14→19/63、add-customで48→362/500に増えた。通常のvalとtest-novelの用語正答は1,349/1,427、412/500のまま変わらなかった。`IJCAI` が「理事会」「維持会」と認識されたように、漢字や別の語で書かれる形は読みを足しても拾えないため、補助ASR用と整形モデル用の学習材料を、既存語6,484行と新規語30,012行で用意した。学習はまだ始めていない。

読みの抜き取り50件では、明らかな誤りが2件あった。うち1件は頭字語の規則が作った読みで、規則だけを根拠にした110読みはほとんどが誤りだった（下の「要確認」）。

## 条件

根拠のある別読みと新規表記を増やすと、既存語と新規語の候補漏れが減るという仮説を置いた。同音の候補は選択用の一覧と分けて保存し、発音を変えた学習材料には使えるようにした。通常val・test-novelも第1回と同じ上限48と保存済みASR入力で比較する。

| 項目 | 第2回の条件 |
| --- | --- |
| 教師の候補生成 | 第1回と同じGemma 4 31B-it。31,415表記へ実際に使われる可能性の高い読みを最大3件求め、別の質問で明らかな誤りだけ除く |
| 種の分割 | 99語をseed 0で並べ替え、79語を手本、20語を教師の再現率測定用にした。同じ20語のwiki・辞書由来の組も手本から除き、統合時に種99語を使う |
| 優先順 | 種、公開資料、教師・既存の第1回候補、綴りから読める頭字語の規則。読みごとの根拠を保持する |
| 公開資料 | Wikipedia・Wikidata・辞書の候補を、IT・計算機・ソフトウェア・研究技術・電子通信機器に絞る。WDICには印を付けて独立したファイルに保存する |
| 普通語との同音 | SudachiDict 20261015 small・coreの見出し・読み欄。固有名詞を除く日本語見出しを長音符を無視して照合する。用語同士の同音は元の辞書と候補全体で検査する |
| 専用評価 | 第1回の成果を保存したまま、既存valとtest-novelから1語につき最大3文。valは1,000文に足りない分を学習済み語の新しい教師文で補い、既存文と補充分の件数を記録する。新語では教師文の先頭枠から500語まで抽出する。元のQwen 0.6B、Haas、FULL-scratchと上限48を固定する |
| 学習データ | 既存語は元のtrainから最大8文／語・4万文、新語は教師で用途を替えた6文／語のうち評価側の組を除く。新語に通常読みと慣習読みの2形がある場合は両方を合成する。1形に一致する語は音声を1件ずつ生成する |
| 学習形式 | すべての学習音声に元のQwen 0.6B、Haas初回と区間採否、ASRFT-b bestの仮説を保存する。ASR用の読み上げ全文と、条件D用の元の正解文には対象語を表記で書く |

通常読みの根拠は公開資料の別読みか、全大文字の短い頭字語の一字読み。ASRFT-bは学習材料側の新規合成音声だけに適用する。test-novelの評価結果から候補や設定を調整しない。

既存語の慣習読みは第1回と同じく、選択の照合と整形プロンプトに使い、Haasには元の先頭読みを渡す。新規語のHaasヒントには、新規辞書の先頭読みを従来の `surface-reading` 形式で渡す。同音で読みを除いた新規語は、表記で候補に入ってもHaasヒントには加わらない。

生成物はfacultyの `~/voiceime-work-custom/round2/` に置く。優先度70の教師、教師文、評価、学習材料のジョブを順に実行し、一度に使うGPUは1枚。第2回のコードと小さい集計は `runs/custom-readings/round2/` に置く。

## 教師の再生成

23,870件を提案し、653件を明白な誤りとして除き、23,217件を統合候補にした。手本から外した20語では14語、読みは14/22件を再現した。第1回とは分割が異なるため、再現率の差は条件変更だけの効果として扱わない。GPU1で442秒だった。[教師集計](../../runs/custom-readings/round2/teacher-summary.json) · [種の分割](../../runs/custom-readings/round2/seed-split.json) · [再現した読み](../../runs/custom-readings/round2/seed-held-results.jsonl)

## 統合と資料の抜き取り確認

GPUの空き待ち中に、前回保存したWikipediaの旧版・カテゴリ情報を使って新規語を確認した。元の抽出は直接カテゴリと直上2階層を見ており、第2回では直上1階層までに絞った。新規候補5,624語に対応するWikipediaの旧版IDは5,178件全て照合できた。最初の抜き取りではWikipediaが9/89、Wikidataが1/6で1割を超えた。娯楽、素材、組織などのカテゴリを追加で除き、Wikidataの広いサービス・ソフトウェア分類だけの採用を絞った。別のseedで100件を見直すと、分野外は7件だった。資料ごとの結果と判断理由を記録した。[初回確認](../../runs/custom-readings/round2/source-audit-initial.json) · [最終100件](../../runs/custom-readings/round2/additions-sample-100.jsonl) · [確認結果・ハッシュ](../../runs/custom-readings/round2/source-audit.json)

| 成果物 | 件数 |
| --- | ---: |
| `data/text/glossary-custom-readings.jsonl` | 既存1,764語・1,849読み |
| `data/text/glossary-v3-additions.jsonl` | 新規4,630語。通常辞書・test-novelとの表記重複は0件 |
| `data/text/glossary-custom-reading-collisions.jsonl` | 同音3,224組。うち一般語と同音1,908組、別用語と同音1,795組 |
| `data/text/glossary-custom-wdic-candidates.jsonl` | WDIC由来2,865組 |

同音の理由を複数持つ候補がある。新規576語は、採れた読みがすべて同音に該当するため、選択用辞書に表記と出典を残した。音声用の発音は別に保持する。辞書の4ファイルは既存の `data/` の設定によりGit管理外。第1回の辞書・評価セットはfacultyの `~/voiceime-work-custom/` に保存済みで、第2回は下の `round2/` を使う。[統合集計](../../runs/custom-readings/round2/assembly-summary.json)

再実行時はfacultyの `round2/` に公開資料・コードを置き、`main` の `runs/readings-wiki/build_readings.py` を `wiki_source_rules.py` として参照する。同じ固定版のSudachiDict small・coreを同ディレクトリに用意し、第1回の `code/src` と `code/datagen/text` に加えて `~/voiceime-work-readings-wiki` を `PYTHONPATH` に指定する。`domain_cpu.py`、続いて `assemble.py assemble` を実行する。教師候補は `70-custom-r2-teacher.sh` で作る。辞書の抜き取り結果とsha256を `source-audit.json` としてfacultyに置くと、`sequence.sh` が教師文のジョブ完了後に評価と学習材料を順に登録する。

## 評価結果

val-customは既存の180文と補充した820文を合成した。補充分の1文は発話長の検査で除外され、合計999文を評価した。novel-customは該当した63文全て。add-customは新規表記から500語を1文ずつ確保した。評価用の文と辞書を確定してから認識を実行した。[評価入力](../../runs/custom-readings/round2/existing-plan.json) · [採点結果](../../runs/custom-readings/round2/evaluation-summary.json)

| 専用評価・上限48 | 用語一覧への包含（追加前 → 追加後） | 整形で正しい表記（追加前 → 追加後） |
| --- | ---: | ---: |
| val-custom 全体 | 445/999 → 562/999 | 473/999 → 571/999 |
| val-custom 既存文 | 95/180 → 113/180 | 110/180 → 124/180 |
| val-custom 補充分 | 350/819 → 449/819 | 363/819 → 447/819 |
| novel-custom | 17/63 → 22/63 | 14/63 → 19/63 |
| add-custom | 0/500 → 404/500 | 48/500 → 362/500 |

add-customの基準辞書には評価対象の表記がなく、改善幅は新規表記と慣習読みを一緒に加えた効果を含む。ヒント一覧はval-customで741文、novel-customで52文、add-customで476文で変わった。ヒント付きHaas出力が変わったのは順に128、3、342文。区間採否後まで変わったのは44、1、258文だった。

| 評価 | ASR | 正しい表記 | 慣習読みの仮名 | 漢字や別の語 | 脱落 | 判定不能 |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| val-custom | Haas初回 | 38 | 443 | 470 | 1 | 47 |
| val-custom | Qwen 0.6B | 29 | 381 | 501 | 1 | 87 |
| novel-custom | Haas初回 | 0 | 28 | 20 | 0 | 15 |
| novel-custom | Qwen 0.6B | 0 | 22 | 27 | 0 | 14 |
| add-custom | Haas初回 | 13 | 243 | 237 | 3 | 4 |
| add-custom | Qwen 0.6B | 13 | 228 | 231 | 2 | 26 |

val-customの `ICLR` はQwenが全3文を「アイクリア」と書き、読みを追加すると一覧・整形とも0→3/3になった。`IJCAI` はHaasが「理事会」2件、「維持会」1件と書き、追加後も一覧・整形とも0/3だった。語ごとの認識形と回数を保存した。[val-custom](../../runs/custom-readings/round2/val-custom-asr-forms.jsonl) · [novel-custom](../../runs/custom-readings/round2/novel-custom-asr-forms.jsonl) · [add-custom](../../runs/custom-readings/round2/add-custom-asr-forms.jsonl)

| 通常文・上限48 | 用語正答（追加前 → 追加後） | CER（追加前 → 追加後） |
| --- | ---: | ---: |
| val | 1,349/1,427 → 1,349/1,427 | 2.74% → 2.68% |
| test-novel | 412/500 → 412/500 | 3.40% → 3.36% |

通常文は保存済みのASR入力で比べた。合成した専用文では一覧への包含と整形の正答がどの集合でも増えた。novel-customは63文のため、初見語全体に対する改善幅は不明。教師文のジョブはGPU3で400秒、評価はGPU3で2,742秒だった。

## 学習材料

### 置き場所と件数

faculty の `~/voiceime-work-custom/round2/train-material/` に、集合ごとに次のファイルを置いた。全ファイルが `train.jsonl` と同じID順で対応する。音声はfacultyの `round2/tts/<集合>/audio/`（16 kHz・モノラル・16 bit）にあり、手元へは送っていない。

| ファイル | 中身 |
| --- | --- |
| `asr-train.jsonl` | 補助ASRの追加学習用。`audio`（音声パス）、`text`（読み上げた話し言葉の対象語を表記に戻した書き起こし）と4種の仮説 |
| `train.jsonl` | 整形モデル用の条件Dの行。正解文 `target_text` は元の表記のまま、上限20の用語一覧 `glossary`、4種の仮説、差し替えの記録 `custom` |
| `first-pass.jsonl`、`segment-merge.jsonl`、`qwen06-hypothesis.jsonl`、`asrft-b-hypothesis.jsonl` | Haas初回、ヒント付き2回目の区間採否後、元のQwen3-ASR 0.6B、ASRFT-b best の仮説（`id`、`hyp`） |
| `formatter-glossary.jsonl` | 条件Dに渡す用語一覧 |
| `excluded.jsonl` | 除いた行と理由 |

| 集合 | 計画 | 音声と3種のASRが揃った行 | 学習に残した行 | 語数 | 音声の長さ | 除いた行 |
| --- | ---: | ---: | ---: | ---: | ---: | --- |
| train-custom（既存語、慣習読み） | 6,493 | 6,493 | 6,484 | 1,315 | 24.2時間 | test-novelの表記が仮説などに出た9行 |
| add-train（新規語） | 30,096 | 30,083 | 30,012 | 4,621 | 36.0時間 | TTSの長さ検査で13件、test-novelの表記70件、評価文と句読点だけ違う1件 |

add-trainの内訳は、通常読みと慣習読みが同じ語の音声24,394件、慣習読み2,808件、通常読み2,810件。新規4,630語のうち9語は、全文が除外されて残らなかった。add-trainの区間採否後の仮説と用語一覧は、慣習読みと新規表記を足した用語集だけで作った。train-customは足す前と後の両方で認識し、学習行には足した後の結果を入れた。

### 検査

全件について次を確かめた。`audit_training.py` と `final_checks.py` がfacultyで止まらずに通り、結果を [train-audit.json](../../runs/custom-readings/round2/train-audit.json) と [train-final-checks.json](../../runs/custom-readings/round2/train-final-checks.json) に保存した。

- 2形式の件数とID：`asr-train.jsonl` と `train.jsonl` が同じID・同じ順。学習＋除外が合成済みの音声と一致し、計画と音声、3種のASRでIDの過不足が無い。
- 仮説の中身：4種の仮説ファイルは `train.jsonl` の各列と全件一致。空の仮説は、add-trainのHaas初回と区間採否後に7件（同じ7件。元のQwenとASRFT-bは空ではない）。
- 評価セットとの文の重なり：全角半角・大小文字・空白・句読点をそろえた正解文で照合し、val-custom、novel-custom、add-custom、通常のval、test-novelのどれとも0件。
- 語の重なり：test-novelの語は、学習行の正解の語、差し替えた語、用語一覧のどれにも無い（0語）。add-customの500語はすべてadd-trainにもある。add-customは「学習した新規語を、学習に無い文で書けるか」を測るためで、文は分けてある。
- 上限：train-customは1語あたり最大7文（上限8）、計6,484文（上限4万）。

学習行の仮説が差し替えた語の表記をそのまま含む割合は、train-customでHaas初回177行、区間採否後600行、元のQwen 269行、ASRFT-b 2,750行（6,484行中）。add-trainでは順に3,247、14,871、3,296、7,977行（30,012行中）。ASRFT-bが既存語の表記をよく書くのは、既存のtrainの文で追加学習したためと考えられる（推測）。

### 中断と再開

既存語の学習計画は1,315語・6,493文。元のTTS出力を使い、既存test-novel語が本文に現れる17行を事前に除いた。11月25日未明、GPU3で別利用者の作業との重複が判明し、PMが学習材料作成を停止して優先度70の待ちへ戻した。既存語TTSの完了5,908音声は引き継いだ。

新語の最初の教師文は24,171文で、うち6文が揃ったのは3,149語だった。教師が対象語の印を原表記で返した場合に、その位置を一意に確定できる短文をCPUで回収すると、6文が揃う語は4,093語になった。評価文500件は確定済みのまま使う。不足1,223枠は学習ジョブ内で同じ教師に追加で依頼した。追加の教師も、キューが割り当てた同じ1枚で実行した。

学習ジョブの再開後、教師の補充で4,621語の6文が揃った。残る9文は、教師応答に残った `UI` などの略語を「操作画面」などに置き換えて採用した。新規4,630語すべてに6文が揃い、評価500文と学習27,280文に分かれた。学習文のうち2,816文は発音を2通り、24,464文は共通の発音で1通り合成した。既存の音声計画30,086件を保持し、10件を末尾に追加した。[教師文の補充記録](../../runs/custom-readings/round2/train-recovery-apply.json)

### 実行中に直したこと

教師が評価用（add-custom）と学習用に、句読点だけ違う同じ文を作っていた（`Manchester Mark I` の1文）。元の検査は正解文と語の組の完全一致だけを見ていたため、学習材料の作成前に `audio_round2.py` の `material()` へ、正規化した文の照合で除く処理を足した。合成済みの音声と認識結果は作り直していない。

## 読みの抜き取り確認

`data/text/glossary-custom-readings.jsonl`（既存語の慣習読み1,849件）と `data/text/glossary-v3-additions.jsonl`（新規語の読み4,141件）から、`random.Random(0)` で25件ずつ取り出した。判定は担当者の知識による。「明らかな誤り」は読みか表記が使われない形のもの、「疑い」は普通の読みと違うが使われる可能性があるもの。[一覧](../../runs/custom-readings/round2/reading-spot-check-50.jsonl)

| 判定 | 件数 | 例 |
| --- | ---: | --- |
| 妥当 | 45 | |
| 明らかな誤り | 2 | `EAGAIN`→「ェァガィン」（頭字語の規則）、表記 `Ti''k''Z`（Wikipediaの書式記号が残った。読み「ティックス」は妥当） |
| 疑い | 2 | `isize`→「イサイズ」（普通は「アイサイズ」）、`ncurses`→「エヌカーズ」（普通は「エヌカーシズ」） |
| 不明 | 1 | `HOST-PAAN`→「ホストパーン」（語を確かめられない） |

| No. | 区分 | 表記 | 読み | 出典 | 判定 |
| ---: | --- | --- | --- | --- | --- |
| 1 | 既存語 | `volatile-register` | ボラタイルレジスタ | gemma4-round2 | 妥当 |
| 2 | 既存語 | `KiCad` | キキャド | Wikipedia-ja | 妥当 |
| 3 | 既存語 | `torch.nn.functional` | エヌエヌファンクショナル | gemma4-round1 | 妥当 |
| 4 | 既存語 | `YOLOv9` | ヨロブイナイン | gemma4-round2 | 妥当 |
| 5 | 既存語 | `logrotate` | ログローテ | gemma4-round2, gemma4-round1 | 妥当 |
| 6 | 既存語 | `Android SDK Platform-Tools` | プラットフォームツール | gemma4-round2 | 妥当 |
| 7 | 既存語 | `Evil Twin` | イビルツイン | Wikipedia-ja | 妥当 |
| 8 | 既存語 | `OAuth 2.0 Client Credentials Grant` | オーオースツークライアントクレデンシャルズグラント | gemma4-round2 | 妥当 |
| 9 | 既存語 | `nn.ParameterList` | パラメーターリスト | gemma4-round2 | 妥当 |
| 10 | 既存語 | `LangChain Qdrant` | ラングチェーンクアドラント | gemma4-round2 | 妥当 |
| 11 | 既存語 | `UniRx` | ユニアールエックス | gemma4-round2, gemma4-round1 | 妥当 |
| 12 | 既存語 | `vite-plugin-dts` | ヴィートプラグインディーティーエス | gemma4-round2 | 妥当 |
| 13 | 既存語 | `GO111MODULE` | ゴーワンワンワンモジュール | gemma4-round2 | 妥当 |
| 14 | 既存語 | `ncurses` | エヌカーズ | gemma4-round1 | 疑い：「エヌカーシズ」が普通。「エヌカーズ」は少数 |
| 15 | 既存語 | `isize` | イサイズ | neologd, sudachidict | 疑い：Rustの型。会話では「アイサイズ」が普通 |
| 16 | 既存語 | `pytest-kubernetes` | パイテストクバネテス | gemma4-round2 | 妥当 |
| 17 | 既存語 | `YUV422p` | ワイユーブイヨンニニピー | gemma4-round2 | 妥当 |
| 18 | 既存語 | `EAGAIN` | ェァガィン | acronym-rule | 明らかな誤り：頭字語の規則が小書き仮名を出した（「イーアゲイン」が普通） |
| 19 | 既存語 | `num_workers` | ナムワーカー | gemma4-round2 | 妥当 |
| 20 | 既存語 | `bufio.Flush` | バフアイオーフラッシュ | gemma4-round2 | 妥当 |
| 21 | 既存語 | `Flask-MongoEngine` | フラスクモンゴエンジン | gemma4-round2 | 妥当 |
| 22 | 既存語 | `bufio.NewReaderSize` | バフアイオーニューリーダーサイズ | gemma4-round2 | 妥当 |
| 23 | 既存語 | `tokenizer.train_new_from_iterator()` | トレインニューフロムイテレーター | gemma4-round2 | 妥当 |
| 24 | 既存語 | `AWS Config Custom Rule` | コンフィグカスタムルール | gemma4-round2 | 妥当 |
| 25 | 既存語 | `sacctmgr` | サクトマネージャー | gemma4-round1 | 妥当 |
| 26 | 新規語 | `kibibit` | キビビット | Wikipedia-ja | 妥当 |
| 27 | 新規語 | `Files by Google` | ファイルズバイグーグル | Wikipedia-ja | 妥当 |
| 28 | 新規語 | `Mozilla Suite` | モジラスイート | Wikipedia-ja | 妥当 |
| 29 | 新規語 | `DivX` | ディビックス | Wikipedia-ja | 妥当 |
| 30 | 新規語 | `CinePaint` | シネペイント | Wikipedia-ja | 妥当 |
| 31 | 新規語 | `NoxPlayer` | ノックスプレイヤー | Wikipedia-ja | 妥当 |
| 32 | 新規語 | `Warez` | ウェアーズ | Wikipedia-ja, neologd, sudachidict | 妥当 |
| 33 | 新規語 | `docomo NEXT series AQUOS PHONE SH-12C` | ドコモネクストシリーズアクオスフォンエスエイチイチニシー | Wikipedia-ja | 妥当 |
| 34 | 新規語 | `PhilPapers` | フィルペーパーズ | Wikipedia-ja | 妥当 |
| 35 | 新規語 | `Symbian OS` | シンビアンオーエス | Wikipedia-ja | 妥当 |
| 36 | 新規語 | `MyPaint` | マイペイント | Wikipedia-ja | 妥当 |
| 37 | 新規語 | `HOST-PAAN` | ホストパーン | Wikidata | 不明：語の実在と読みを確かめられない。綴りどおりの読み |
| 38 | 新規語 | `Wi-Fi STATION HW-01F` | ワイファイステーションエイチダブリューゼロイチエフ | Wikipedia-ja | 妥当 |
| 39 | 新規語 | `Ti''k''Z` | ティックス | Wikipedia-ja | 明らかな誤り：表記にWikipediaの書式記号 '' が残っている（正しくはTikZ）。読みは妥当 |
| 40 | 新規語 | `Linux Kernel Conference` | リナックスカーネルカンファレンス | Wikipedia-ja | 妥当 |
| 41 | 新規語 | `Bsnes` | ビーエスネス | Wikipedia-ja | 妥当：表記の先頭が大文字に変わっている（本来はbsnes）。読みは妥当 |
| 42 | 新規語 | `ALIS` | アリス | Wikipedia-ja | 妥当 |
| 43 | 新規語 | `DELL Streak Pro 101DL` | デルストリークプロイチマルイチディーエル | Wikipedia-ja | 妥当 |
| 44 | 新規語 | `Schottky barrier diode` | ショットキーバリアダイオード | Wikipedia-ja | 妥当 |
| 45 | 新規語 | `1Screen` | ワンスクリーン | Wikipedia-ja | 妥当 |
| 46 | 新規語 | `Xperia 10 II` | エクスペリアテンマークツー | Wikipedia-ja | 妥当 |
| 47 | 新規語 | `Oedit` | オーエディット | Wikipedia-ja | 妥当 |
| 48 | 新規語 | `JUNET` | ジェイユーネット | Wikipedia-ja | 妥当 |
| 49 | 新規語 | `Nexus 6` | ネクサスシックス | Wikipedia-ja | 妥当 |
| 50 | 新規語 | `BugChain` | バグチェーン | Wikipedia-ja | 妥当 |

### 頭字語の規則による読み

抜き取りで見つけた誤りを追うと、綴りから読む頭字語の規則（`assemble.py` の `acronym()`）の出力が壊れていた。ローマ字から仮名への対応表を逆引きで作ったとき、`a`、`i` などが小書きの「ァ」「ィ」に上書きされ、語頭の `n` は「ン」になっていた。規則だけが根拠の読みは110件（選択用の辞書に85件、同音として分けた側に25件）。うち61件は「ァノヴァ」（ANOVA）、「ンヴィディァ」（NVIDIA）、「ゥェフィ」（UEFI）のように小書き仮名か「ン」で始まるか、小書き仮名が続く。残り49件も「ジョィン」（JOIN）、「モナィ」（MONAI）のような不自然な小書き仮名や、「トド」（TODO）、「ダタ」（DATA）、「ムセ」（MUSE）のようなローマ字読みが多く、正しいのは「ナサ」（NASA）、「ゼペト」（ZEPETO）など少数だった。一覧は [acronym-rule-only.json](../../runs/custom-readings/round2/acronym-rule-only.json)。

この読みで合成した行は、train-customで127行（26語）、val-customで18行、novel-customで1行。add-customとadd-trainには無い。評価と学習材料は作り直していない。train-customの該当行のIDは `train-final-checks.json` の `rule_only_reading_ids` にある。

## 要確認

- 頭字語の規則による読み：辞書から規則だけが根拠の読み（選択用85件）を外すか、学習材料からtrain-customの127行を外すかは、PMが決める。val-customの18行・novel-customの1行は件数が小さく、上の評価の数値への影響は小さいと見ているが、測ってはいない。
- add-trainでHaasの仮説が空の7行は、そのまま残した。

## 再現手順

facultyの `~/voiceime-work-custom/round2/` で次を順に行う。GPUを使う段は優先度70でキューへ入れ、キューが割り当てたGPU1〜3の1枚だけを使う。

1. 教師の候補：`70-custom-r2-teacher.sh`。
2. 統合：`domain_cpu.py`、続いて `assemble.py assemble`（CPU）。
3. 教師文：`70-custom-r2-sentences.sh`。辞書の抜き取り結果とsha256を `source-audit.json` として置くと、`sequence.sh` が評価と学習材料のジョブを順に登録する。
4. 評価：`70-custom-r2-eval.sh`（`70-custom-r2-audio.sh eval`）。
5. 学習材料：`70-custom-r2-train.sh`（`70-custom-r2-audio.sh train`）。不足した教師文の補充（`70-custom-r2-fill.sh`、`recover_train.py`）、TTS、Haasと元のQwen、ASRFT-b、2形式の書き出し、`audit_training.py` の順。別の利用者のプロセスが同じGPUに入ると `gpu_guard.py` が自分のジョブだけを止め、保存済みの段から再開できる。
6. 追加の検査（CPU）：

```bash
cd ~/voiceime-work-custom/round2
base="$HOME/voiceime-work-custom"
PYTHONPATH="$PWD:$base:$base/code/src:$base/code/datagen/text" python3 audit_training.py
PYTHONPATH="$PWD:$base:$base/code/src:$base/code/datagen/text" python3 final_checks.py
```

コードと小さい集計は `runs/custom-readings/round2/` に同じものを置いた。辞書の4ファイルは既存の `data/` の設定によりGit管理外。統合の詳しい再実行条件は「統合と資料の抜き取り確認」の節を参照。

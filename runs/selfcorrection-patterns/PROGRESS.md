# F4-sc（言い直しの型の追加）の進捗

- 11-26 01:18 調査：F3b-subの言い直し24,402行で 型1 2,970（用語の繰り返し839、全行では17,820・6,113）、型2 982（前半の要素を残す101）、型3 12、型4 2（音の近い語0）、型5 0（全行で1）。合成val言い直し203行は 型1 47・型2 5・型3〜5 0。soup01の型1のCER 9.99%（全体6.34%）。data/patterns.json
- 11-26 01:23 型2の教師LLM生成を開始（GPU 2）
- 11-26 01:31 型2の教師LLM生成を完了（出力 436/436 依頼）
- 11-26 01:35 型2の教師LLM生成（2回目、注意を足したプロンプト）を開始（GPU 1）
- 11-26 01:42 型2の教師LLM生成（2回目、注意を足したプロンプト）を完了（出力 700/700 依頼）
- 11-26 01:56 推論完了 F3b-sub-soup01（/home/maru/voiceime-work-f3b/seeds/formatter-models/F3b-sub-soup01、selfcorr-only）
- 11-26 01:57 推論完了 F3b-sub（/home/maru/voiceime-work-f3b/formatter-models/F3b-sub/best、selfcorr-only）
- 11-26 01:57 追加行：型2 686（教師LLM、2回で5,680条件から検査を通った行）・型3 1,000・型4 1,200・型5 1,000（規則）、計3,886行。F4-sc 115,414行（言い直し23.64%）。val-selfcorr 各型100行。取り出し監査の違反0
- 11-26 01:58 推論完了 F3b-sub-s1（/home/maru/voiceime-work-f3b/formatter-models/F3b-sub-s1/best、selfcorr-only）
- 11-26 01:58 学習開始 F4-sc-s0（材料 F4-sc、seed 0、GPU 1）
- 11-26 01:58 学習開始 F4-sc-s1（材料 F4-sc、seed 1、GPU 2）
- 11-26 04:53 学習完了 F4-sc-s1 best step 7750・内部val loss 0.1089、最終step 9512
- 11-26 04:53 学習完了 F4-sc-s0 best step 7750・内部val loss 0.1069、最終step 9512
- 11-26 04:56 推論完了 F4-sc-s1（/home/maru/voiceime-work-f4sc/formatter-models/F4-sc-s1/best）
- 11-26 04:56 推論完了 F4-sc-s0（/home/maru/voiceime-work-f4sc/formatter-models/F4-sc-s0/best）
- 11-26 04:58 重みの平均 F4-sc-soup01 を作成（非有限値0、学習2本のbest・finalも0）
- 11-26 05:01 推論完了 F4-sc-soup01（/home/maru/voiceime-work-f4sc/formatter-models/F4-sc-soup01）
- 11-26 05:03 採点：F4-sc-soup01 − F3b-sub-soup01 は val +0.10（−0.13〜+0.33）、val-custom +0.24（−0.29〜+0.72）、val言い直し +0.58（−0.25〜+1.38）、val-selfcorr −7.55（−8.37〜−6.75）。evaluation/scores.json・bootstrap.json

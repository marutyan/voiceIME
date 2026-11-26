# F5-sc（置き換えのある言い直しと型3の対の追加）の進捗

- 11-26 08:12 作業場を作成。GPU: GPU1 空き、GPU2 は本人の別プロジェクト（mva2027-detector-train）、GPU0・3 は他の利用者
- 11-26 08:24 追加行：型6 879行（学習用の型3 1,000行と同じ元の文・位置。繰り返しの中の121行は除外）。F5-sc 116,293行。val-selfcorr-t6 100行（対74・補充26）。学習材料との重複0。取り出し監査の違反0。ジョブ19・20・21をキューへ
- 11-26 08:24 採点の再現：F4-sc の scores.json（F4-sc-soup01・F3b-sub-soup01 の全項目）と bootstrap.json（平均どうし15区分）を再現した
- 11-26 08:24 推論完了 F4-sc-soup01（/home/maru/voiceime-work-f4sc/formatter-models/F4-sc-soup01、t6-only）
- 11-26 08:25 推論完了 F3b-sub-soup01（/home/maru/voiceime-work-f3b/seeds/formatter-models/F3b-sub-soup01、t6-only）
- 11-26 08:25 学習開始 F5-sc-s0（材料 F5-sc、seed 0、GPU 1）
- 11-26 11:22 学習完了 F5-sc-s0 best step 9568・内部val loss 0.1082、最終step 9568
- 11-26 11:26 推論完了 F5-sc-s0（/home/maru/voiceime-work-f5sc/formatter-models/F5-sc-s0/best）
- 11-26 11:26 学習開始 F5-sc-s1（材料 F5-sc、seed 1、GPU 1）
- 11-26 14:19 学習完了 F5-sc-s1 best step 8750・内部val loss 0.1081、最終step 9568
- 11-26 14:22 推論完了 F5-sc-s1（/home/maru/voiceime-work-f5sc/formatter-models/F5-sc-s1/best）
- 11-26 14:23 引数の比較（F4-sc-s0 と比べ train・seed・output_dir 以外の差なし）、重みの検査（2本の best・final とも非有限値0）、平均 F5-sc-soup01 を作成
- 11-26 14:26 推論完了 F5-sc-soup01（/home/maru/voiceime-work-f5sc/formatter-models/F5-sc-soup01）
- 11-26 14:29 推論完了・採点：F5-sc-soup01 − F4-sc-soup01 は val −0.01（−0.26〜+0.23）、val言い直し −0.23（−1.20〜+0.65）、val-custom −0.45（−0.97〜+0.07）、val-selfcorr型1〜5 −0.22（−0.58〜+0.14）、型6 −2.83（−8.19〜−0.08、F4-sc の1行の繰り返し暴走が大半）。evaluation/scores.json・bootstrap.json。図を作成

# F3b（配合を直した2条件）作業記録（faculty ~/voiceime-work-f3b）
- 11-25 10:50 材料：F3b-sub 111,528行（add-train 29,993→9,240、語ごと2行）言い直し21.88%・箇条書き9.15%。F3b-bal 145,847行（FULL-scratchの言い直し・箇条書き行を13,566行複製）23.95%・9.72%。取り出し監査は両方0件（data/*/loader-audit.json）。
- 11-25 10:50 学習開始 F3b-sub（GPU 1）
- 11-25 10:50 学習開始 F3b-bal（GPU 2）
- 11-25 13:41 学習完了 F3b-sub best step 8000・内部val loss 0.1095、最終step 9270
- 11-25 13:44 推論完了 F3b-sub（/home/maru/voiceime-work-f3b/formatter-models/F3b-sub/best）
- 11-25 14:18 学習完了 F3b-bal best step 9000・内部val loss 0.1108、最終step 11416
- 11-25 14:21 推論完了 F3b-bal（/home/maru/voiceime-work-f3b/formatter-models/F3b-bal/best）
- 11-25 14:24 採点：F3b-sub val 1357/1427・CER 2.65%、test-novel 413/500・3.35%、val-custom 739、novel-custom 20、add-custom 474。F3b-bal val 1343・3.00%、test-novel 403・3.80%、718・22・486。既報値とF3-customの記録を再現してから集計（evaluation/scores.json、bootstrap.json）。重み best・final とも非有限値0件。

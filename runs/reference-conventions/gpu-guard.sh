#!/usr/bin/env bash
# キューが割り当てたGPUが、この作業で使ってよい GPU1 か GPU2 であることを確かめる（GPU0 と GPU3 は他の利用者が使う）。
# キューの常駐役は GPU1〜3 に割り当てるため、GPU3 が割り当てられたら何もせず失敗で終える（ジョブは置き直す）。
# 本人の別プロジェクトとの同居の可否は、キューの常駐役と check_gpu（~/voiceime-work-f3custom/gpu-check.sh）が判定する。
[[ "${CUDA_VISIBLE_DEVICES:-}" == 1 || "${CUDA_VISIBLE_DEVICES:-}" == 2 ]] || {
  echo "GPU ${CUDA_VISIBLE_DEVICES:-未設定} は使わない（GPU1・2 のみ）" >&2; exit 3; }

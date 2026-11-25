"""val で今の構成（soup01）より CER の編集数が多い行と少ない行を、それぞれ無作為に20行（seed 0）取り出す。GPUは使わない。

取り出した行（正解文、発話文、soup01 の出力、Gemma の出力、区分のタグ）は evaluation/val-sample.json へ書き、型は人が読んで数える。
使い方：python sample_rows.py <Gemma の推論ディレクトリ>
"""
from __future__ import annotations

import json
import random
import sys
from pathlib import Path

from score_f3 import read
from score_fix import MANIFESTS
from voiceime.eval.metrics import calculate_cer

HOME = Path.home()
REFERENCE_DIR = HOME / "voiceime-work-f3b/seeds/evaluation/F3b-sub-soup01/inference"
OUT = HOME / "voiceime-work-gemma/evaluation/val-sample.json"
PER_SIDE = 20


def main() -> None:
    """悪い行・良い行の見本を保存し、件数を表示する。"""
    gemma = {r["id"]: r["hyp"] for r in read(Path(sys.argv[1]) / "val.jsonl")}
    soup = {r["id"]: r["hyp"] for r in read(REFERENCE_DIR / "val.jsonl")}
    worse, better = [], []
    for g in read(MANIFESTS["val"]):
        a = calculate_cer([g["target_text"]], [soup[g["id"]]])["edit_errors"]
        b = calculate_cer([g["target_text"]], [gemma[g["id"]]])["edit_errors"]
        row = {"id": g["id"], "target": g["target_text"], "spoken": g["spoken_text"], "terms": g["terms"],
               "tags": g.get("tags", []), "soup01": soup[g["id"]], "gemma": gemma[g["id"]],
               "soup01_edits": a, "gemma_edits": b}
        if b > a:
            worse.append(row)
        elif b < a:
            better.append(row)
    rng = random.Random(0)
    payload = {"counts": {"worse": len(worse), "better": len(better)},
               "worse": rng.sample(worse, min(PER_SIDE, len(worse))),
               "better": rng.sample(better, min(PER_SIDE, len(better)))}
    OUT.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n")
    print(json.dumps(payload["counts"]))


if __name__ == "__main__":
    main()

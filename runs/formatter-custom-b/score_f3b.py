"""F3b-sub・F3b-balの評価出力を、F3-customと同じ関数（score_f3.py の regular・custom）で採点する。GPUは使わない。

先に第2回の保存済み出力（FULL-scratch＋第2回の辞書）と、F3-customの記録の値（FULL-scratch＋F3の辞書、F3-custom）を
同じ関数で再現し、一致しなければ止める。
"""
from __future__ import annotations

import json
from pathlib import Path

from score_f3 import CUSTOM, EXPECTED_R2, REGULAR, custom, regular
from score_fix2 import common_seen_terms

HOME = Path.home()
F3 = HOME / "voiceime-work-f3custom"
F3B = HOME / "voiceime-work-f3b"
ROUND2 = HOME / "voiceime-work-custom/round2"
NEW = ("F3b-sub", "F3b-bal")
# 比較対象（F3-customの記録の値）。再現できることを確かめてから新しい条件を集計する。
REPORTED = json.loads((F3 / "evaluation/scores.json").read_text())["scores"]


def paths(model: str, split: str) -> tuple[Path, Path]:
    """評価出力と、評価時の一覧。比較対象はF3-customの作業場、新しい条件はF3bの作業場から読む。"""
    if model == "FULL-scratch-r2":
        return (ROUND2 / "inference" / f"{split}-custom.jsonl",
                ROUND2 / "evaluation" / split / "custom-glossary.jsonl")
    root = F3B if model in NEW else F3
    return root / "evaluation" / model / "inference" / f"{split}.jsonl", F3 / "evaluation/inputs" / split / "glossary.jsonl"


def score_model(model: str, seen: set) -> tuple[dict, dict]:
    """1つの整形モデルの評価5集合を採点する。専用評価は行ごとの対象語の正誤も返す。"""
    result, per_row = {}, {}
    for split in (*REGULAR, *CUSTOM):
        run, lists = paths(model, split)
        if split in REGULAR:
            result[split] = regular(run, lists, split, seen)
        else:
            result[split], per_row[split] = custom(run, lists, split)
    return result, per_row


def main() -> None:
    """再現を確かめてから全条件を採点し、evaluation/scores.json に保存する。"""
    seen = common_seen_terms()
    r2, _ = score_model("FULL-scratch-r2", seen)
    for split, (a, b) in EXPECTED_R2.items():
        ok = ((r2[split]["terms_correct"] == a and round(r2[split]["cer"], 4) == b) if split in REGULAR
              else (r2[split]["target_correct"] == a and r2[split]["listed"] == b))
        if not ok:
            raise ValueError(f"第2回の値を再現できない: {split} {r2[split]}")
    result, per_row = {"FULL-scratch-r2": r2}, {}
    for model in ("FULL-scratch", "F3-custom", *NEW):
        result[model], per_row[model] = score_model(model, seen)
        if model in REPORTED and result[model] != REPORTED[model]:
            raise ValueError(f"F3-customの記録の値を再現できない: {model}")
    # 同じ入力どうしで、対象語の正誤が入れ替わった行数（新しい条件だけ正答・比較対象だけ正答）。
    swaps = {}
    for new in NEW:
        for ref in ("FULL-scratch", "F3-custom"):
            for split in CUSTOM:
                a, b = per_row[ref][split], per_row[new][split]
                swaps[f"{new} vs {ref}/{split}"] = {"new_only": sum(b[i] and not a[i] for i in a),
                                                    "ref_only": sum(a[i] and not b[i] for i in a)}
    payload = {"reproduced": ["FULL-scratch-r2（第2回の既報値）", "FULL-scratch", "F3-custom"],
               "scores": result, "target_swaps": swaps}
    (F3B / "evaluation/scores.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n")
    print(json.dumps(payload, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()

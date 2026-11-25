"""F3b-sub-s1と、F3b-sub（seed 0）・FULL-scratch（F3の辞書）・F3-customとのCER差を、F3bと同じ行の復元抽出
（2,000回、seed 0、bootstrap_f3.interval）で区間推定する。先にF3bの記録の区間（F3b-sub − FULL-scratch、F3b-sub − F3-custom）を再現する。
"""
from __future__ import annotations

import json
from pathlib import Path

from bootstrap_f3 import interval, read
from bootstrap_f3b import SPLITS, groups
from voiceime.eval.metrics import calculate_cer

HOME = Path.home()
F3 = HOME / "voiceime-work-f3custom"
F3B = HOME / "voiceime-work-f3b"
NEW = "F3b-sub-s1"
# 評価出力を置いた作業場（score_f3b_s1.py と同じ対応）。
ROOTS = {"FULL-scratch": F3, "F3-custom": F3, "F3b-sub": F3B, NEW: F3B}
# （比較対象、新しい条件）。最後の2組はF3bの記録にある区間で、再現の確認に使う。
PAIRS = (("F3b-sub", NEW), ("FULL-scratch", NEW), ("F3-custom", NEW), ("FULL-scratch", "F3b-sub"), ("F3-custom", "F3b-sub"))


def edits(model: str, split: str, refs: list[dict]) -> list[tuple[int, int]]:
    """行ごとの（編集数、参照文字数）。"""
    hyps = {r["id"]: r["hyp"] for r in read(ROOTS[model] / "evaluation" / model / "inference" / f"{split}.jsonl")}
    out = []
    for r in refs:
        c = calculate_cer([r["target_text"]], [hyps[r["id"]]])
        out.append((c["edit_errors"], c["reference_characters"]))
    return out


def main() -> None:
    """記録の区間を再現してから、s1の差を s1/bootstrap.json に保存する。"""
    reported = json.loads((F3B / "evaluation/bootstrap.json").read_text())
    result = {}
    for split in SPLITS:
        for name, rows in groups(split).items():
            cache = {m: edits(m, split, rows) for m in ROOTS}
            for ref, new in PAIRS:
                result[f"{new} - {ref}/{split}/{name}"] = interval(cache[ref], cache[new])
            for ref in ("FULL-scratch", "F3-custom"):
                key = f"F3b-sub - {ref}/{split}/{name}"
                if result[key] != reported[key]:
                    raise ValueError(f"F3bの記録の区間を再現できない: {key}")
    (F3B / "s1/bootstrap.json").write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n")
    print(json.dumps(result, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()

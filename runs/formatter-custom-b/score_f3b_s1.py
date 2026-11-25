"""F3b-sub-s1（F3b-subとseedだけが違う）の評価出力を、F3b-subと同じ関数（score_f3.py の regular・custom）で採点する。
GPUは使わない。

先にF3b-subとFULL-scratchを同じ関数で採点し直し、F3bの記録（evaluation/scores.json）と全項目で一致しなければ止める。
seedによるばらつきを見るため、同じ入力どうしで片方だけが正答した用語の数も数える。
"""
from __future__ import annotations

import json
from collections import Counter
from pathlib import Path

from score_f3 import CUSTOM, REGULAR, custom, read, regular
from score_fix import MANIFESTS
from score_fix2 import common_seen_terms

HOME = Path.home()
F3 = HOME / "voiceime-work-f3custom"
F3B = HOME / "voiceime-work-f3b"
OUT = F3B / "s1"
NEW = "F3b-sub-s1"
# 評価出力を置いた作業場。FULL-scratchはF3-customの作業場、F3b-subと新しい条件はF3bの作業場にある。
ROOTS = {"FULL-scratch": F3, "F3b-sub": F3B, NEW: F3B}
# 片方だけ正答の数を出す組（比較対象、新しい条件）。F3b-sub − FULL-scratchは、別の材料での入れ替わりの目安として並べる。
PAIRS = (("F3b-sub", NEW), ("FULL-scratch", NEW), ("FULL-scratch", "F3b-sub"))


def run_path(model: str, split: str) -> Path:
    """評価出力のファイル。"""
    return ROOTS[model] / "evaluation" / model / "inference" / f"{split}.jsonl"


def score_model(model: str, seen: set) -> tuple[dict, dict]:
    """1つの整形モデルの評価5集合を採点する。専用評価は行ごとの対象語の正誤も返す。"""
    result, per_row = {}, {}
    for split in (*REGULAR, *CUSTOM):
        lists = F3 / "evaluation/inputs" / split / "glossary.jsonl"
        if split in REGULAR:
            result[split] = regular(run_path(model, split), lists, split, seen)
        else:
            result[split], per_row[split] = custom(run_path(model, split), lists, split)
    return result, per_row


def term_hits(model: str, split: str) -> dict[tuple[str, str], int]:
    """通常の評価で、（行、用語の表記）ごとの厳密一致の正答数。calculate_term_accuracy と同じく、
    表記ごとに min(期待する回数, 出力に現れた回数) を数えるので、全体の和は用語の正答数に一致する。"""
    hyps = {r["id"]: r["hyp"] for r in read(run_path(model, split))}
    hits = {}
    for g in read(MANIFESTS[split]):
        for surface, expected in Counter(g["terms"]).items():
            hits[(g["id"], surface)] = min(expected, hyps[g["id"]].count(surface))
    return hits


def main() -> None:
    """記録の再現を確かめてから新しい条件を採点し、s1/scores.json に保存する。"""
    reported = json.loads((F3B / "evaluation/scores.json").read_text())["scores"]
    seen = common_seen_terms()
    result, per_row = {}, {}
    for model in ("FULL-scratch", "F3b-sub", NEW):
        result[model], per_row[model] = score_model(model, seen)
        if model in reported and result[model] != reported[model]:
            raise ValueError(f"F3bの記録の値を再現できない: {model}")
    swaps = {}
    for ref, new in PAIRS:
        for split in REGULAR:
            a, b = term_hits(ref, split), term_hits(new, split)
            if sum(a.values()) != result[ref][split]["terms_correct"] or sum(b.values()) != result[new][split]["terms_correct"]:
                raise ValueError(f"用語の正答数が採点と合わない: {ref} {new} {split}")
            swaps[f"{new} vs {ref}/{split}"] = {"new_only": sum(max(0, b[k] - a[k]) for k in a),
                                                "ref_only": sum(max(0, a[k] - b[k]) for k in a)}
        for split in CUSTOM:
            a, b = per_row[ref][split], per_row[new][split]
            swaps[f"{new} vs {ref}/{split}"] = {"new_only": sum(b[i] and not a[i] for i in a),
                                                "ref_only": sum(a[i] and not b[i] for i in a)}
    payload = {"reproduced": ["FULL-scratch", "F3b-sub"], "scores": result, "swaps": swaps}
    (OUT / "scores.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n")
    print(json.dumps(payload, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()

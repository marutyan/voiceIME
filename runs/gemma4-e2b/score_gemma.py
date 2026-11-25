"""Gemma 4 E2B（音声から直接整形）の評価出力を、今の構成（F3b-sub-soup01）と同じ採点関数で数え、差の95%区間を出す。GPUは使わない。

採点は score_seeds.py と同じ score_f3.regular・custom。先に soup01 を採点し直し、記録（seeds/scores.json）と全項目で
一致しなければ止める。区間は bootstrap_f3.interval（行の復元抽出2,000回、seed 0）で、soup01 − F3b-sub の記録を
再現してから計算する。学習前のモデルは val の先頭200行だけなので、同じ200行で全モデルを同じ指標関数で数える。
使い方：python score_gemma.py <学習したモデルの推論ディレクトリ> [<学習前の推論ディレクトリ>]
"""
from __future__ import annotations

import json
import sys
from collections import Counter
from pathlib import Path

from bootstrap_f3 import interval
from bootstrap_f3b import SPLITS, groups
from score_f3 import CUSTOM, REGULAR, custom, read, regular
from score_fix import MANIFESTS
from score_fix2 import common_seen_terms
from voiceime.eval.metrics import calculate_cer, calculate_term_accuracy

HOME = Path.home()
F3 = HOME / "voiceime-work-f3custom"
SEEDS = HOME / "voiceime-work-f3b/seeds"
OUT = HOME / "voiceime-work-gemma/evaluation"
REFERENCE = "F3b-sub-soup01"
REFERENCE_DIR = SEEDS / "evaluation" / REFERENCE / "inference"
SUBSET_ROWS = 200


def run(directory: Path, split: str) -> Path:
    """評価出力のファイル。"""
    return directory / f"{split}.jsonl"


def score_all(directory: Path, seen: set) -> tuple[dict, dict]:
    """評価5集合を採点する。専用評価は行ごとの対象語の正誤も返す。"""
    result, per_row = {}, {}
    for split in (*REGULAR, *CUSTOM):
        lists = F3 / "evaluation/inputs" / split / "glossary.jsonl"
        if split in REGULAR:
            result[split] = regular(run(directory, split), lists, split, seen)
        else:
            result[split], per_row[split] = custom(run(directory, split), lists, split)
    return result, per_row


def term_hits(directory: Path, split: str) -> dict[tuple[str, str], int]:
    """通常の評価で、（行、用語）ごとの厳密一致の正答数（score_seeds.term_hits と同じ数え方）。"""
    hyps = {r["id"]: r["hyp"] for r in read(run(directory, split))}
    hits = {}
    for g in read(MANIFESTS[split]):
        for surface, expected in Counter(g["terms"]).items():
            hits[(g["id"], surface)] = min(expected, hyps[g["id"]].count(surface))
    return hits


def edits(directory: Path, split: str, refs: list[dict]) -> list[tuple[int, int]]:
    """行ごとの（編集数、参照文字数）。"""
    hyps = {r["id"]: r["hyp"] for r in read(run(directory, split))}
    out = []
    for r in refs:
        c = calculate_cer([r["target_text"]], [hyps[r["id"]]])
        out.append((c["edit_errors"], c["reference_characters"]))
    return out


def subset_metrics(directory: Path) -> dict:
    """val の先頭200行の用語の正答数と CER（全モデル同じ関数）。"""
    gold = read(MANIFESTS["val"])[:SUBSET_ROWS]
    hyps = {r["id"]: r["hyp"] for r in read(run(directory, "val"))}
    correct = sum(calculate_term_accuracy(g["terms"], g.get("glossary", []), hyps[g["id"]])["correct"] for g in gold)
    cer = calculate_cer([g["target_text"] for g in gold], [hyps[g["id"]] for g in gold])
    return {"rows": len(gold), "terms_correct": correct, "terms": sum(len(g["terms"]) for g in gold), "cer": cer["rate"]}


def main() -> None:
    """採点・入れ替わり・区間・200行の比較を evaluation/scores.json に保存する。"""
    model_dir = Path(sys.argv[1])
    base_dir = Path(sys.argv[2]) if len(sys.argv) > 2 else None
    seen = common_seen_terms()
    reference, ref_rows = score_all(REFERENCE_DIR, seen)
    if reference != json.loads((SEEDS / "scores.json").read_text())["scores"][REFERENCE]:
        raise ValueError("soup01 の記録を再現できない")
    gemma, gemma_rows = score_all(model_dir, seen)

    swaps = {}
    for split in REGULAR:
        a, b = term_hits(REFERENCE_DIR, split), term_hits(model_dir, split)
        if sum(b.values()) != gemma[split]["terms_correct"]:
            raise ValueError(f"用語の正答数が採点と合わない: {split}")
        swaps[split] = {"gemma_only": sum(max(0, b[k] - a[k]) for k in a), "soup01_only": sum(max(0, a[k] - b[k]) for k in a)}
    for split in CUSTOM:
        a, b = ref_rows[split], gemma_rows[split]
        swaps[split] = {"gemma_only": sum(b[i] and not a[i] for i in a), "soup01_only": sum(a[i] and not b[i] for i in a)}

    # soup01 − F3b-sub の記録の区間を再現してから、Gemma − soup01 を計算する。
    record = json.loads((SEEDS / "bootstrap.json").read_text())
    f3b_dir = HOME / "voiceime-work-f3b/evaluation/F3b-sub/inference"
    intervals = {}
    for split in SPLITS:
        for name, rows in groups(split).items():
            ref = edits(REFERENCE_DIR, split, rows)
            check = interval(edits(f3b_dir, split, rows), ref)
            if check != record[f"{REFERENCE} - F3b-sub/{split}/{name}"]:
                raise ValueError(f"記録の区間を再現できない: {split}/{name}")
            intervals[f"Gemma - {REFERENCE}/{split}/{name}"] = interval(ref, edits(model_dir, split, rows))

    subset = {REFERENCE: subset_metrics(REFERENCE_DIR), "Gemma": subset_metrics(model_dir)}
    if base_dir is not None:
        subset["Gemma-base"] = subset_metrics(base_dir)
    payload = {"reference": REFERENCE, "model_dir": str(model_dir), "scores": {REFERENCE: reference, "Gemma": gemma},
               "swaps": swaps, "intervals": intervals, "val_first200": subset}
    (OUT / "scores.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n")
    print(json.dumps(payload, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()

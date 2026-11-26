"""型6の行を検査して F5-sc の学習材料と、評価用 val-selfcorr の型6（100行）の入力を作る（CPU、faculty）。

学習材料 data/F5-sc/：train.jsonl は F4-sc の train.jsonl（そのまま）の後ろに型6の学習行を足したもの。
ほかの5ファイル（実ASRの3つ、行ごとの一覧、用語差し替えの拡張）は F4-sc と同じファイル（F3b-sub のもの）へのリンク。
型6の行は音声が無いので、F4-sc の追加行と同じく学習コードが spoken_marked から擬似的な認識文を作り、補助ASRの文は渡さない。

評価用 data/val-selfcorr-t6/：F4-sc の val-selfcorr（型1〜5の500行）は変えずにそのまま使い、型6の100行だけを別の集合にする。
入力の作り方は val-selfcorr と同じ（finalize_f4sc.pseudo_asr と、F3の辞書で通常のvalと同じ選び方の上限48の一覧）。

使い方：material（~/voiceime-work-f3b/score-env.sh の環境）の後に lists（~/voiceime-work-f3custom/cpu-env.sh の環境）を実行する。
"""
from __future__ import annotations

import json
import sys
from collections import Counter
from pathlib import Path

HOME = Path.home()
F4 = HOME / "voiceime-work-f4sc"
sys.path.insert(0, str(F4 / "source"))
from build_rules import Vocabulary, read, write  # noqa: E402
from finalize_f4sc import LINKED, check_rows, pseudo_asr, sha256  # noqa: E402

F5 = HOME / "voiceime-work-f5sc"
F4_MATERIAL = F4 / "data/F4-sc"
MATERIAL = F5 / "data/F5-sc"
RULES = F5 / "data/rules"
VAL_DIR = F5 / "data/val-selfcorr-t6"
F4_VAL_SC = F4 / "data/val-selfcorr/manifest.jsonl"


def build_material(vocab: Vocabulary) -> dict:
    """F5-sc の学習材料を書き、構成と検査の結果を返す。"""
    base = read(F4_MATERIAL / "train.jsonl")
    added = read(RULES / "train-t6.jsonl")
    ids = [r["id"] for r in base] + [r["id"] for r in added]
    if len(set(ids)) != len(ids):
        raise ValueError("idが重複している")
    bad = check_rows(added, vocab)
    if sum(bad.values()):
        raise ValueError(f"追加行の検査に違反: {dict(bad)}")
    MATERIAL.mkdir(parents=True, exist_ok=True)
    with (MATERIAL / "train.jsonl").open("w", encoding="utf-8") as out, (F4_MATERIAL / "train.jsonl").open("rb") as src:
        out.write(src.read().decode("utf-8"))
        for r in added:
            out.write(json.dumps(r, ensure_ascii=False) + "\n")
    for name in LINKED:
        link = MATERIAL / name
        if not link.exists():
            link.symlink_to((F4_MATERIAL / name).resolve())
    total = base + added
    sc = sum("self_correction" in r.get("tags", []) for r in total)
    by_type = Counter(r.get("selfcorr_type") for r in total if r.get("selfcorr_type"))
    return {"condition": "F5-sc", "rows": len(total), "base_rows": len(base), "added_rows": len(added),
            "selfcorr_type_rows": dict(sorted(by_type.items())),
            "self_correction": {"rows": sc, "percent": round(100 * sc / len(total), 3)},
            "checks": dict(bad),
            "sha256": {"train.jsonl": sha256(MATERIAL / "train.jsonl"),
                       "F4-sc/train.jsonl": sha256(F4_MATERIAL / "train.jsonl")},
            "linked": {n: str((F4_MATERIAL / n).resolve()) for n in LINKED}}


def build_val_inputs(vocab: Vocabulary) -> dict:
    """val-selfcorr の型6の manifest と擬似的な認識文を書き、学習材料と重ならないことを確かめる。"""
    rows = read(RULES / "val-t6.jsonl")
    if len(rows) != 100:
        raise ValueError("評価用の型6が100行でない")
    bad = check_rows(rows, vocab)
    if sum(bad.values()):
        raise ValueError(f"評価行の検査に違反: {dict(bad)}")
    train = read(MATERIAL / "train.jsonl")
    train_targets = {r["target_text"] for r in train}
    train_spoken = {r["spoken_marked"] for r in train}
    overlap_target = [r["id"] for r in rows if r["target_text"] in train_targets]
    overlap_spoken = [r["id"] for r in rows if r["spoken_marked"] in train_spoken]
    if overlap_target or overlap_spoken:
        raise ValueError(f"学習材料と重なる: {overlap_target[:3]} {overlap_spoken[:3]}")
    # 既存の val-selfcorr（500行）と id と話し言葉が重ならないこと（正解文は対の型3と同じなので重なってよい）。
    old = read(F4_VAL_SC)
    if {r["id"] for r in rows} & {r["id"] for r in old} or {r["spoken_marked"] for r in rows} & {r["spoken_marked"] for r in old}:
        raise ValueError("既存の val-selfcorr と id か話し言葉が重なる")
    VAL_DIR.mkdir(parents=True, exist_ok=True)
    first_rows, combined_rows = [], []
    for r in rows:
        first, combined = pseudo_asr(r)
        first_rows.append({"id": r["id"], "hyp": first})
        combined_rows.append({"id": r["id"], "hyp": combined})
    write(VAL_DIR / "manifest.jsonl", rows)
    write(VAL_DIR / "first-pass.jsonl", first_rows)
    write(VAL_DIR / "segment-merge.jsonl", combined_rows)
    old_targets = {r["target_text"] for r in old if r["selfcorr_type"] == "3"}
    return {"rows": len(rows), "overlap_with_train": 0, "overlap_with_val_selfcorr_spoken": 0,
            "same_target_as_val_selfcorr_t3": sum(r["target_text"] in old_targets for r in rows),
            "paired_with_val_selfcorr_t3": sum(bool(r["pair"]["pair_id"]) for r in rows)}


def build_val_lists() -> dict:
    """型6の上限48の一覧を、F3の辞書と通常のvalと同じ選び方で作る（finalize_f4sc.build_val_lists と同じ処理、cpu-env.sh で実行）。"""
    from f3_common import records, selection
    rows = read(VAL_DIR / "manifest.jsonl")
    first = {r["id"]: r["hyp"] for r in read(VAL_DIR / "first-pass.jsonl")}
    combined = {r["id"]: r["hyp"] for r in read(VAL_DIR / "segment-merge.jsonl")}
    index = selection("val")
    lists = [{"id": r["id"], "glossary": records(index.select(first[r["id"]] + "\n" + combined[r["id"]], max_entries=48))}
             for r in rows]
    write(VAL_DIR / "glossary.jsonl", lists)
    listed = sum(all(any(g["surface"] == s for g in l["glossary"]) for s in r["terms"]) for r, l in zip(rows, lists))
    return {"rows_all_terms_listed": listed}


def main() -> None:
    """material（学習材料と型6の評価入力）か lists（型6の評価の一覧）を作り、監査の記録を保存する。"""
    if sys.argv[1] == "material":
        vocab = Vocabulary()
        material = build_material(vocab)
        (MATERIAL / "material-audit.json").write_text(json.dumps(material, ensure_ascii=False, indent=1) + "\n")
        report = build_val_inputs(vocab)
        (VAL_DIR / "audit.json").write_text(json.dumps(report, ensure_ascii=False, indent=1) + "\n")
        print(json.dumps({"material": material, "val_selfcorr_t6": report}, ensure_ascii=False, indent=1))
    else:
        report = json.loads((VAL_DIR / "audit.json").read_text()) | build_val_lists()
        (VAL_DIR / "audit.json").write_text(json.dumps(report, ensure_ascii=False, indent=1) + "\n")
        print(json.dumps(report, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    sys.exit(main())

"""追加行を検査して F4-sc の学習材料と、評価用 val-selfcorr の入力を作る（CPU、faculty）。

学習材料 data/F4-sc/：train.jsonl は F3b-sub の train.jsonl（そのまま）の後ろに型2〜5の追加行を足したもの。
ほかの5ファイル（実ASRの3つ、行ごとの一覧、用語差し替えの拡張）は F3b-sub と同じファイルへのリンク。
追加行は音声が無いので実ASRのファイルに行を持たず、学習コードが既存の「音声の無い行」と同じく
spoken_marked から擬似的な認識文（Haasの1回目と区間結合文）を作り、補助ASR（Qwen）の文は渡さない。

使い方：material（~/voiceime-work-f3b/score-env.sh の環境）の後に lists（~/voiceime-work-f3custom/cpu-env.sh の環境）を実行する。

評価用 data/val-selfcorr/：manifest、Haasの1回目と区間結合文（学習時と同じ asr_noise.simulate_asr_noise を、
行のidから決まる乱数で1回だけかけたもの。1回目はヒント無し、区間結合文はヒントありの設定）、上限48の一覧
（F3の辞書で通常のvalと同じ選び方。入力は1回目と区間結合文）。補助ASRの文は学習の追加行と同じく無し。
"""
from __future__ import annotations

import hashlib
import json
import random
import re
import sys
from collections import Counter
from pathlib import Path

from build_rules import TERM, Vocabulary, read, write

sys.path.insert(0, str(Path(__file__).resolve().parent / "datagen_text"))
from sentence_prompts import UNITS  # noqa: E402

HOME = Path.home()
F3B_SUB = HOME / "voiceime-work-f3b/data/F3b-sub"
F4 = HOME / "voiceime-work-f4sc"
RULES = F4 / "data/rules"
MATERIAL = F4 / "data/F4-sc"
VAL_DIR = F4 / "data/val-selfcorr"
LINKED = ("augmentation.jsonl", "first-pass.jsonl", "formatter-glossary.jsonl", "qwen06-hypothesis.jsonl",
          "segment-merge.jsonl")
TRAIN_TYPES = ("2", "3", "4", "5")
VAL_TYPES = ("1", "2", "3", "4", "5")


def sha256(path: Path) -> str:
    """ファイルのSHA-256。"""
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def check_rows(rows: list[dict], vocab: Vocabulary) -> Counter:
    """追加行の共通の検査（用語が使ってよい語か、印と欄の整合）。違反の数を返す。"""
    bad = Counter()
    for r in rows:
        marks = TERM.findall(r["spoken_marked"])
        if not all(vocab.allowed(s, rd) for s, rd in marks):
            bad["term_not_allowed"] += 1
        if re.search(r"[{}\[\]|]", r["target_text"]):
            bad["markup_in_target"] += 1
        if any(s not in {s for s, _ in marks} for s in r["terms"]):
            bad["term_not_spoken"] += 1
        # 単位（GB、dB など）は第1版と同じく一覧に入れないので除く
        if not all(any(g["surface"] == s for g in r["glossary"]) for s, _ in marks if s not in UNITS):
            bad["spoken_term_not_in_row_glossary"] += 1
    return bad


def build_material(vocab: Vocabulary) -> dict:
    """F4-sc の学習材料を書き、構成と検査の結果を返す。"""
    base = read(F3B_SUB / "train.jsonl")
    added = {t: read(RULES / f"train-t{t}.jsonl") for t in TRAIN_TYPES}
    rows = [r for t in TRAIN_TYPES for r in added[t]]
    ids = [r["id"] for r in base] + [r["id"] for r in rows]
    if len(set(ids)) != len(ids):
        raise ValueError("idが重複している")
    bad = check_rows(rows, vocab)
    if sum(bad.values()):
        raise ValueError(f"追加行の検査に違反: {dict(bad)}")
    MATERIAL.mkdir(parents=True, exist_ok=True)
    with (MATERIAL / "train.jsonl").open("w", encoding="utf-8") as out, (F3B_SUB / "train.jsonl").open("rb") as src:
        out.write(src.read().decode("utf-8"))
        for r in rows:
            out.write(json.dumps(r, ensure_ascii=False) + "\n")
    for name in LINKED:
        link = MATERIAL / name
        if not link.exists():
            link.symlink_to((F3B_SUB / name).resolve())
    total = base + rows
    sc = sum("self_correction" in r.get("tags", []) for r in total)
    lst = sum("list" in r.get("tags", []) for r in total)
    return {"condition": "F4-sc", "rows": len(total), "base_rows": len(base),
            "added_rows": {t: len(v) for t, v in added.items()}, "added_total": len(rows),
            "self_correction": {"rows": sc, "percent": round(100 * sc / len(total), 3)},
            "list": {"rows": lst, "percent": round(100 * lst / len(total), 3)},
            "added_without_audio": len(rows), "checks": dict(bad),
            "sha256": {"train.jsonl": sha256(MATERIAL / "train.jsonl"),
                       "F3b-sub/train.jsonl": sha256(F3B_SUB / "train.jsonl")},
            "linked": {n: str((F3B_SUB / n).resolve()) for n in LINKED}}


def pseudo_asr(row: dict) -> tuple[str, str]:
    """学習時の音声の無い行と同じ加工を、行のidから決まる乱数で1回かけた（1回目、区間結合文）。"""
    from asr_noise import HAAS_NOHINT, HAAS_TWOPASS, simulate_asr_noise
    hinted = {g["surface"] for g in row.get("glossary", [])}
    seed = int(hashlib.sha256(row["id"].encode()).hexdigest()[:8], 16)
    first = simulate_asr_noise(row["spoken_marked"], random.Random(seed + 101), HAAS_NOHINT, hinted)
    combined = simulate_asr_noise(row["spoken_marked"], random.Random(seed + 211), HAAS_TWOPASS, hinted)
    return first, combined


def build_val_inputs(vocab: Vocabulary) -> dict:
    """val-selfcorr の manifest と擬似的な認識文を書き、学習材料と重ならないことを確かめる（学習と同じ環境で実行）。"""
    rows = [r for t in VAL_TYPES for r in read(RULES / f"val-t{t}.jsonl")]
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
    VAL_DIR.mkdir(parents=True, exist_ok=True)
    first_rows, combined_rows = [], []
    for r in rows:
        first, combined = pseudo_asr(r)
        first_rows.append({"id": r["id"], "hyp": first})
        combined_rows.append({"id": r["id"], "hyp": combined})
    write(VAL_DIR / "manifest.jsonl", rows)
    write(VAL_DIR / "first-pass.jsonl", first_rows)
    write(VAL_DIR / "segment-merge.jsonl", combined_rows)
    eval_ids = {m["id"] for m in read(HOME / "voiceime-work-fr3/inputs/manifest-val-no-audio.jsonl")}
    return {"rows": len(rows), "by_type": dict(Counter(r["selfcorr_type"] for r in rows)),
            "overlap_with_train": 0, "base_from_eval_val": sum(r.get("base_id") in eval_ids for r in rows)}


def build_val_lists() -> dict:
    """val-selfcorr の上限48の一覧を、F3の辞書と通常のvalと同じ選び方で作る（F3の選択と同じ環境 cpu-env.sh で実行）。"""
    from f3_common import records, selection
    rows = read(VAL_DIR / "manifest.jsonl")
    first = {r["id"]: r["hyp"] for r in read(VAL_DIR / "first-pass.jsonl")}
    combined = {r["id"]: r["hyp"] for r in read(VAL_DIR / "segment-merge.jsonl")}
    index = selection("val")
    lists = [{"id": r["id"], "glossary": records(index.select(first[r["id"]] + "\n" + combined[r["id"]], max_entries=48))}
             for r in rows]
    write(VAL_DIR / "glossary.jsonl", lists)
    listed = sum(all(any(g["surface"] == s for g in l["glossary"]) for s in r["terms"]) for r, l in zip(rows, lists))
    return {"rows_all_terms_listed": listed,
            "by_type_all_terms_listed": dict(Counter(r["selfcorr_type"] for r, l in zip(rows, lists)
                                                     if all(any(g["surface"] == s for g in l["glossary"]) for s in r["terms"])))}


def main() -> None:
    """material（学習材料と val-selfcorr の入力）か lists（val-selfcorr の一覧）を作り、監査の記録を保存する。"""
    if sys.argv[1] == "material":
        vocab = Vocabulary()
        material = build_material(vocab)
        (MATERIAL / "material-audit.json").write_text(json.dumps(material, ensure_ascii=False, indent=1) + "\n")
        report = build_val_inputs(vocab)
        (VAL_DIR / "audit.json").write_text(json.dumps(report, ensure_ascii=False, indent=1) + "\n")
        print(json.dumps({"material": material, "val_selfcorr": report}, ensure_ascii=False, indent=1))
    else:
        report = json.loads((VAL_DIR / "audit.json").read_text()) | build_val_lists()
        (VAL_DIR / "audit.json").write_text(json.dumps(report, ensure_ascii=False, indent=1) + "\n")
        print(json.dumps(report, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    sys.exit(main())

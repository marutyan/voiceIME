"""4つの選び方ごとに、評価5集合の入力（一覧と、専用評価3集合の採否後の文）と jobs.json を作る。

整形モデル以外の入力はF3-customの評価（prepare_eval.py）と同じ。専用評価3集合の採否後の文は、
第2回の保存と同じヒントなら保存済みの文、F3-customの再認識と同じヒントならその結果、それ以外はこの作業の再認識の結果にする。
現行の条件はF3-customの評価入力と全行一致することを確かめる。
"""
from __future__ import annotations

import json
import sys

from f3_common import DATA as F3_DATA, F3, NOVEL, ROUND2, read, records, write
from prepare_eval import regular
from sel_common import CUSTOM_SETS, DATA, RULES, SEL, SPLITS, selection

INPUTS = SEL / "evaluation/inputs"


def combined_texts(name: str, hints_by_id: dict) -> tuple[list[dict], dict]:
    """行ごとの採否後の文と、どこから取ったかの内訳。"""
    saved = {r["id"]: r for r in read(ROUND2 / "asr" / name / "combined.jsonl")}
    saved_text = {r["id"]: r["hyp"] for r in read(ROUND2 / "evaluation" / name / "custom-combined_text.jsonl")}
    f3 = {r["id"]: r for r in read(F3_DATA / "haas-rerun" / f"{name}.jsonl")}
    path = DATA / "haas-rerun" / f"{name}.jsonl"
    ours = {(r["id"], json.dumps(r["hints"], ensure_ascii=False)): r for r in read(path)} if path.exists() else {}
    rows, counts = [], {"round2": 0, "f3_rerun": 0, "rerun": 0}
    for sample_id, hints in hints_by_id.items():
        if hints == saved[sample_id]["custom"]["hints"]:
            text, origin = saved_text[sample_id], "round2"
        elif sample_id in f3 and f3[sample_id]["hints"] == hints:
            text, origin = f3[sample_id]["combined_text"], "f3_rerun"
        else:
            text, origin = ours[(sample_id, json.dumps(hints, ensure_ascii=False))]["combined_text"], "rerun"
        rows.append({"id": sample_id, "hyp": text})
        counts[origin] += 1
    return rows, counts


def current_readings(split: str) -> dict[str, list[str]]:
    """現行の辞書（同音の読みを戻さない）での、表記ごとの一覧の読み。"""
    return {r["surface"]: r["readings"] for r in records(selection(split, RULES["current"]).entries)}


def main() -> None:
    """条件ごとに evaluation/inputs/<条件>/ を作り、現行がF3の入力と一致するかを確かめる。"""
    report = {}
    readings_by_split = {split: current_readings(split) for split in SPLITS}
    for rule in RULES:
        jobs = {}
        for split in SPLITS:
            folder = INPUTS / rule / split
            folder.mkdir(parents=True, exist_ok=True)
            chosen = read(DATA / "selection" / rule / f"{split}.jsonl")
            write(folder / "glossary.jsonl", [{"id": r["id"], "glossary": r["glossary"]} for r in chosen])
            # 挿入を条件間で比べるため、表記は条件の一覧のまま、読みだけ現行の辞書にそろえた一覧も書く（採点専用）。
            readings = readings_by_split[split]
            write(folder / "glossary-current-readings.jsonl",
                  [{"id": r["id"], "glossary": [{"surface": e["surface"], "readings": readings[e["surface"]]}
                                                for e in r["glossary"]]} for r in chosen])
            if split in CUSTOM_SETS:
                combined, counts = combined_texts(split, {r["id"]: r["hints"] for r in chosen})
                write(folder / "combined.jsonl", combined)
                report[f"{rule}/{split}"] = counts
                saved = ROUND2 / "evaluation" / split
                files = {"manifest": ROUND2 / "tts" / split / "manifest.jsonl", "first": saved / "first_pass.jsonl",
                         "combined": folder / "combined.jsonl", "qwen": saved / "qwen_hypothesis.jsonl",
                         "exclude": str(NOVEL / "exclude-v2-83.txt") if split == "novel-custom" else "-"}
            else:
                files = regular(split)
            if [r["id"] for r in read(files["manifest"])] != [r["id"] for r in chosen]:
                raise ValueError(f"{rule} {split}: 一覧とmanifestの行が一致しない")
            jobs[split] = {k: str(v) for k, v in files.items()} | {"glossary": str(folder / "glossary.jsonl")}
        (INPUTS / rule / "jobs.json").write_text(json.dumps(jobs, ensure_ascii=False, indent=2) + "\n")
    # 参考の測定：通常文も条件ごとのヒントで認識し直した採否後の文を使う入力（<条件>-rerun）。
    for rule in RULES:
        jobs = {}
        for split in ("val", "test-novel"):
            path = DATA / "haas-rerun" / f"{split}.jsonl"
            if not path.exists():
                continue
            rerun = {(r["id"], json.dumps(r["hints"], ensure_ascii=False)): r["combined_text"] for r in read(path)}
            chosen = read(DATA / "selection" / rule / f"{split}.jsonl")
            folder = INPUTS / f"{rule}-rerun" / split
            folder.mkdir(parents=True, exist_ok=True)
            write(folder / "combined.jsonl", [{"id": r["id"], "hyp": rerun[(r["id"], json.dumps(r["hints"], ensure_ascii=False))]}
                                              for r in chosen])
            files = regular(split) | {"combined": folder / "combined.jsonl"}
            jobs[split] = {k: str(v) for k, v in files.items()} | {"glossary": str(INPUTS / rule / split / "glossary.jsonl")}
        if jobs:
            (INPUTS / f"{rule}-rerun").mkdir(parents=True, exist_ok=True)
            (INPUTS / f"{rule}-rerun" / "jobs.json").write_text(json.dumps(jobs, ensure_ascii=False, indent=2) + "\n")
    # 現行の条件は、F3-customの評価入力（一覧と採否後の文）と全行一致するはず。
    f3_inputs = F3 / "evaluation/inputs"
    mismatch = {}
    for split in SPLITS:
        names = ["glossary.jsonl"] + (["combined.jsonl"] if split in CUSTOM_SETS else [])
        for name in names:
            if read(INPUTS / "current" / split / name) != read(f3_inputs / split / name):
                mismatch[f"{split}/{name}"] = True
    report["current_matches_f3_inputs"] = not mismatch
    (DATA / "prepare-summary.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    if mismatch:
        sys.exit(f"現行の入力がF3-customと違う: {sorted(mismatch)}")


if __name__ == "__main__":
    main()

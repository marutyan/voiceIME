"""第2回の一覧を元の辞書で再現できるかを確かめ、F3の辞書で一覧とHaasのヒントが変わる行を数える。

学習材料（上限20）、専用評価3集合（上限48）、通常のvalとtest-novel（上限48）を対象にする。
ヒントは第2回と同じく、選んだ語の先頭16語の「表記=先頭の読み」。
"""
from __future__ import annotations

import json
import multiprocessing
import sys
from collections import Counter
from dataclasses import asdict

from voiceime.engine import asr_hints

from f3_common import (CUSTOM_SETS, CUSTOM_SOURCE, DATA, EXTRA_SOURCE, FR3, HOME, NOVEL, ROUND2, TRAIN_SETS,
                       read, records, selection, write)

ASR = HOME / "voiceime-work-asr/r3-multiasr-20261122/outputs"
INDEXES = {}


def regular_inputs(split: str) -> list[tuple[str, str]]:
    """第2回の通常文の一覧と同じ、Haas初回とQwen初回の文（evaluate.prepare_regular と同じファイル）。"""
    manifest = FR3 / "manifest-val-no-audio.jsonl" if split == "val" else NOVEL / "test-novel.jsonl"
    first = ASR / "haas-plus-qwen06-val-plain.jsonl" if split == "val" else NOVEL / "a-plain.jsonl"
    qwen = ASR / f"multiasr-{split}-qwen06-firstpass.jsonl"
    texts = [{r["id"]: r["hyp"] for r in read(p)} for p in (first, qwen)]
    return [(r["id"], texts[0][r["id"]] + "\n" + texts[1][r["id"]]) for r in read(manifest)]


def hint_key(candidates) -> list[dict]:
    """第2回の認識（round1 recognize.run_hypotheses）と同じヒント。"""
    return [asdict(t) for t in (asr_hints(candidates[:16], "surface-reading") or [])]


def compare(task):
    """1行の一覧を元の辞書とF3の辞書で選び、保存済みの一覧・ヒントと比べる。"""
    name, sample_id, text, cap, saved_glossary, saved_hints = task
    original, f3 = INDEXES[name]
    old = original.select(text, max_entries=cap)
    new = f3.select(text, max_entries=cap)
    return {"id": sample_id, "reproduced": records(old) == saved_glossary,
            "hints_reproduced": saved_hints is None or hint_key(old) == saved_hints,
            "glossary_changed": records(new) != records(old),
            "hints_changed": hint_key(new) != hint_key(old),
            "glossary": records(new), "hints": hint_key(new)}


def tasks(name: str) -> list[tuple]:
    """集合ごとの比較対象。学習材料は train.jsonl、評価は認識結果の custom 条件。"""
    if name in TRAIN_SETS:
        rows = read(ROUND2 / "train-material" / name / "train.jsonl")
        return [(name, r["id"], r["first_pass"] + "\n" + r["qwen_hypothesis"], 20, r["glossary"], None)
                for r in rows]
    if name in CUSTOM_SETS:
        rows = read(ROUND2 / "asr" / name / "combined.jsonl")
        return [(name, r["id"], r["first_pass"] + "\n" + r["qwen_hypothesis"], 48,
                 r["custom"]["glossary"], r["custom"]["hints"]) for r in rows]
    saved = {r["id"]: r["glossary"] for r in read(ROUND2 / "evaluation" / name / "custom-glossary.jsonl")}
    return [(name, i, text, 48, saved[i], None) for i, text in regular_inputs(name)]


def main() -> None:
    """集合ごとに比較し、F3の一覧を data/selection/<集合>.jsonl に保存する。"""
    names = sys.argv[1:] or [*TRAIN_SETS, *CUSTOM_SETS, "val", "test-novel"]
    for name in names:
        INDEXES[name] = (selection(name, CUSTOM_SOURCE, EXTRA_SOURCE), selection(name))
    out = DATA / "selection"
    out.mkdir(parents=True, exist_ok=True)
    report_path = DATA / "selection-check.json"
    report = json.loads(report_path.read_text()) if report_path.exists() else {}
    with multiprocessing.get_context("fork").Pool(32) as pool:
        for name in names:
            results = pool.map(compare, tasks(name), chunksize=64)
            counts = Counter()
            for r in results:
                counts["rows"] += 1
                counts["reproduced"] += r["reproduced"]
                counts["hints_reproduced"] += r["hints_reproduced"]
                counts["glossary_changed"] += r["glossary_changed"]
                counts["hints_changed"] += r["hints_changed"]
            report[name] = {**counts, "changed_ids": [r["id"] for r in results if r["glossary_changed"]][:20],
                            "hint_changed_ids": [r["id"] for r in results if r["hints_changed"]]}
            write(out / f"{name}.jsonl", [{"id": r["id"], "glossary": r["glossary"], "hints": r["hints"],
                                          "hints_changed": r["hints_changed"]} for r in results])
            print(name, dict(counts), flush=True)
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")


if __name__ == "__main__":
    main()

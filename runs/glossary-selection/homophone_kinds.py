"""(1) で新たに選択専用へ足した読みを、同音の相手（別の用語・一般語）と形で分類する（CPUだけ）。

相手は第2回の reading-collisions.jsonl。読みの先頭が小書きの仮名（例：API の ァピ）のものは、
頭字語を仮名へ機械的に直した崩れた読みとして別に数える。結果は data/homophone-kinds.json。
"""
from __future__ import annotations

import json
from collections import Counter

from voiceime.formatter.glossary import normalize_kana

from f3_common import CUSTOM, ROUND2, read
from sel_common import DATA, HOMOPHONE

SMALL_KANA = set("ァィゥェォャュョッ")


def main() -> None:
    """読みごとに分類し、件数と例を書く。"""
    custom = {r["surface"]: {normalize_kana(x) for x in r["readings"]} for r in read(CUSTOM)}
    partner = {}
    for r in read(ROUND2 / "reading-collisions.jsonl"):
        kinds = ("other_terms" if r.get("other_terms") else "") + ("+common" if r.get("common_words") else "")
        partner[(r["surface"], normalize_kana(r["reading"]))] = kinds or "none"
    counts, examples = Counter(), {}
    for row in read(HOMOPHONE):
        for reading in row["readings"]:
            n = normalize_kana(reading)
            if n in custom.get(row["surface"], set()):
                continue
            kind = "broken_small_kana" if n[:1] in SMALL_KANA else partner.get((row["surface"], n), "no_record")
            counts[kind] += 1
            examples.setdefault(kind, [])
            if len(examples[kind]) < 10:
                examples[kind].append({"surface": row["surface"], "reading": reading})
    result = {"new_readings": sum(counts.values()), "by_kind": dict(counts), "examples": examples}
    (DATA / "homophone-kinds.json").write_text(json.dumps(result, ensure_ascii=False, indent=1) + "\n")
    print(json.dumps(result["by_kind"], ensure_ascii=False))


if __name__ == "__main__":
    main()

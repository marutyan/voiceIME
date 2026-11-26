"""F5-sc の学習材料と評価集合で、短い正解文・つなぎ言葉だけの行・空の正解文の行を数える（手順1、CPU）。

短さは正解文の文字数（そのままと、句読点・記号・空白を除いた数の両方）で数える。
つなぎ言葉だけの行は、`spoken_marked` から `{…}` の印（つなぎ言葉）と句読点・空白を除くと何も残らない行とする。
"""

import json
import re
import sys
import unicodedata
from collections import Counter

# `spoken_marked` のつなぎ言葉の印。
FILLER = re.compile(r"\{[^{}]*\}")


def strip_punct(text: str) -> str:
    """句読点・記号・空白を除いた文字列を返す（CERの正規化に近い数え方）。"""
    return "".join(c for c in unicodedata.normalize("NFKC", text)
                   if not (c.isspace() or unicodedata.category(c).startswith(("P", "S"))))


def count(path: str) -> dict:
    """1つのJSONLを数える。"""
    n = 0
    c = Counter()
    lengths = Counter()
    examples = {"short10": [], "filler_only": []}
    for line in open(path, encoding="utf-8"):
        row = json.loads(line)
        n += 1
        target = row.get("target_text", "")
        bare = strip_punct(target)
        if target == "":
            c["empty_target"] += 1
        if len(target) <= 10:
            c["target_le10_raw"] += 1
        if len(bare) <= 10:
            c["target_le10_bare"] += 1
            lengths[len(bare)] += 1
            if len(examples["short10"]) < 10:
                examples["short10"].append({"id": row["id"], "target": target, "spoken": row.get("spoken_text")})
        if len(bare) <= 5:
            c["target_le5_bare"] += 1
        if len(bare) <= 20:
            c["target_le20_bare"] += 1
        marked = row.get("spoken_marked")
        if marked is not None:
            c["has_spoken_marked"] += 1
            if strip_punct(FILLER.sub("", marked)) == "":
                c["filler_only"] += 1
                if len(examples["filler_only"]) < 10:
                    examples["filler_only"].append({"id": row["id"], "marked": marked, "target": target})
    return {"rows": n, **c, "bare_length_hist_le10": dict(sorted(lengths.items())), "examples": examples}


if __name__ == "__main__":
    out = {path: count(path) for path in sys.argv[2:]}
    json.dump(out, open(sys.argv[1], "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    for path, d in out.items():
        print(path, {k: v for k, v in d.items() if k != "examples"})

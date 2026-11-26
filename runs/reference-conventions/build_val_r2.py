"""通常の val（1,000行）の正解文のうち、方針に合わない行だけを直した評価用 val-r2 を作る（CPU、faculty）。

直した行は全行を読んで決めた（val-r2-edits.json。規則の修正結果を読んで確かめた行と、手で書いた行）。
行の並び、id、話し言葉、一覧、tags は元の val と同じで、変えるのは target_text と、正解文に加わった用語の terms だけ。
書く前に、直した正解文が次を満たすことを確かめる：話していない文字を4文字以上足していない、箇条書きの項目数が同じ、
元の正解文の用語がすべて残る、加えた用語は話し言葉にある、箇条書きの行は直した後に規則で「合わない」と判定されない。
出力は data/val-r2/manifest.jsonl と data/val-r2/changes.jsonl（直した行の前後）。
"""
from __future__ import annotations

import difflib
import json
from pathlib import Path

from conventions import analyze_list
from patterns import normalize, parse

HOME = Path.home()
VAL = HOME / "voiceime-work-fr3/inputs/manifest-val-no-audio.jsonl"
F6 = HOME / "voiceime-work-f6ref"
EDITS = F6 / "source/val-r2-edits.json"
OUT = F6 / "data/val-r2"
# 正解文で、話し言葉に無い文字として許す数（F4-sc の型2の検査と同じ。「用の」→「用に」のような助詞の言い換えの分）。
MAX_ADDED_CHARS = 3


def added_chars(marked: str, target: str) -> int:
    """正解文の側だけにある文字の数（句読点と箇条書きの記号を除いて対応づける）。"""
    s_norm = normalize(parse(marked).clean)[0]
    t_norm = normalize(target.replace("- ", ""))[0]
    return sum(j2 - j1 for tag, _, _, j1, j2 in
               difflib.SequenceMatcher(None, s_norm, t_norm, autojunk=False).get_opcodes() if tag in ("insert", "replace"))


def check(row: dict, edit: dict) -> list[str]:
    """直した正解文の検査。問題の一覧を返す（空なら通る）。"""
    old, new = row["target_text"], edit["new"]
    problems = []
    if new == old:
        problems.append("unchanged")
    if added_chars(row["spoken_marked"], new) > max(MAX_ADDED_CHARS, added_chars(row["spoken_marked"], old)):
        problems.append("adds_unspoken_chars")
    if old.count("\n- ") + old.startswith("- ") != new.count("\n- ") + new.startswith("- "):
        problems.append("item_count_changed")
    for term in row["terms"]:
        if new.count(term) < old.count(term):
            problems.append(f"term_lost:{term}")
    for term in edit["terms_added"]:
        if f"[[{term}|" not in row["spoken_marked"] or term not in new:
            problems.append(f"term_not_spoken:{term}")
    if edit["policy"] == "list" and analyze_list(row["spoken_marked"], new)["status"] == "fix":
        problems.append("still_fix_by_rule")
    return problems


def main() -> None:
    """検査を通した直しを当てて val-r2 を書く。1行でも通らなければ書かずに止める。"""
    rows = [json.loads(line) for line in VAL.open(encoding="utf-8")]
    edits = {e["id"]: e for e in json.loads(EDITS.read_text())["edits"]}
    by_id = {r["id"]: r for r in rows}
    missing = sorted(set(edits) - set(by_id))
    if missing:
        raise ValueError(f"val に無い id: {missing}")
    failures = {i: p for i, e in edits.items() if (p := check(by_id[i], e))}
    if failures:
        raise ValueError(json.dumps(failures, ensure_ascii=False))
    OUT.mkdir(parents=True, exist_ok=True)
    with (OUT / "manifest.jsonl").open("w", encoding="utf-8") as f, (OUT / "changes.jsonl").open("w", encoding="utf-8") as g:
        for row in rows:
            edit = edits.get(row["id"])
            if edit:
                new_row = {**row, "target_text": edit["new"], "terms": row["terms"] + edit["terms_added"]}
                g.write(json.dumps({"id": row["id"], "tags": row.get("tags"), "policy": edit["policy"], "how": edit["how"],
                                    "reason": edit["reason"], "spoken_marked": row["spoken_marked"],
                                    "old": row["target_text"], "new": edit["new"],
                                    "terms_added": edit["terms_added"]}, ensure_ascii=False) + "\n")
            else:
                new_row = row
            f.write(json.dumps(new_row, ensure_ascii=False) + "\n")
    print(json.dumps({"rows": len(rows), "changed": len(edits),
                      "list": sum(e["policy"] == "list" for e in edits.values()),
                      "sentence": sum(e["policy"] == "sentence" for e in edits.values()),
                      "terms_total": sum(len(r["terms"]) for r in rows) + sum(len(e["terms_added"]) for e in edits.values())},
                     ensure_ascii=False))


if __name__ == "__main__":
    main()

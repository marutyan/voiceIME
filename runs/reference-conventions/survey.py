"""通常の val と F5-sc の学習材料で、箇条書きの行と文ごとの言い直しの行が方針に合うかを規則で数える（CPU、faculty）。

箇条書きは `tags` に list を持つ行、文ごとの言い直しは `tags` に self_correction を持ち、合図の語が文の頭にあって正解文で消えた行。
判定は conventions.py の規則。val は全行を読んで決めた結果（val-r2-edits.json）と規則の判定を突き合わせる。
結果は data/survey.json と、学習材料の行ごとの判定 data/train-judgements.jsonl（LLMへ渡す行の選び出しに使う）。
"""
from __future__ import annotations

import json
from collections import Counter
from pathlib import Path

from conventions import analyze_list, classify_sentence, rule_fixable

HOME = Path.home()
F6 = HOME / "voiceime-work-f6ref"
VAL = HOME / "voiceime-work-fr3/inputs/manifest-val-no-audio.jsonl"
TRAIN = HOME / "voiceime-work-f5sc/data/F5-sc/train.jsonl"
EDITS = F6 / "source/val-r2-edits.json"


def judge(row: dict) -> dict:
    """1行の判定（箇条書き・文ごとの言い直し）。対象でない側は None。"""
    tags = row.get("tags") or []
    out = {"id": row["id"], "list": None, "sentence": None}
    if "list" in tags:
        res = analyze_list(row["spoken_marked"], row["target_text"])
        out["list"] = {"status": res["status"], "rule_fixable": rule_fixable(res), "issues": sorted(set(res["issues"])),
                       "reasons": sorted(set(res["reasons"])), "notes": sorted(set(res["notes"]))}
    if "self_correction" in tags:
        res = classify_sentence(row["spoken_marked"], row["target_text"])
        if res["status"] != "none":
            out["sentence"] = {"status": res["status"],
                               "dropped_terms": sorted({t for h in res["hits"] for t in h["dropped_terms"]}),
                               "lead_dropped": any(h["lead_dropped"] for h in res["hits"]),
                               "both_kept": any(h["both_kept"] for h in res["hits"])}
    return out


def summarize(judgements: list[dict], n_rows: int, n_self_correction: int) -> dict:
    """型ごとの行数。"""
    lists = [j["list"] for j in judgements if j["list"]]
    sents = [j["sentence"] for j in judgements if j["sentence"]]
    return {
        "rows": n_rows,
        "list": {"rows": len(lists), "status": dict(Counter(x["status"] for x in lists)),
                 "rule_fixable": sum(x["rule_fixable"] for x in lists),
                 "issues": dict(Counter(i for x in lists if x["status"] == "fix" for i in x["issues"])),
                 "reasons": dict(Counter(r for x in lists if x["status"] == "undecidable" for r in x["reasons"])),
                 "ok_with_dropped_between_items": sum(x["status"] == "ok" and bool(x["notes"]) for x in lists)},
        "sentence": {"self_correction_rows": n_self_correction, "rows": len(sents),
                     "status": dict(Counter(x["status"] for x in sents)),
                     "candidate_dropped_terms": sum(bool(x["dropped_terms"]) for x in sents if x["status"] == "candidate"),
                     "candidate_lead_dropped": sum(x["lead_dropped"] for x in sents if x["status"] == "candidate")},
    }


def main() -> None:
    """val と学習材料を判定し、val では読んだ結果と突き合わせる。"""
    out = {}
    for name, path in (("val", VAL), ("train", TRAIN)):
        rows = [json.loads(line) for line in path.open(encoding="utf-8")]
        judgements = [judge(r) for r in rows]
        out[name] = summarize(judgements, len(rows), sum("self_correction" in (r.get("tags") or []) for r in rows))
        if name == "train":
            with (F6 / "data/train-judgements.jsonl").open("w", encoding="utf-8") as f:
                for j in judgements:
                    if j["list"] or j["sentence"]:
                        f.write(json.dumps(j, ensure_ascii=False) + "\n")
        else:
            # 読んで直した行（手の判定）と規則の判定の突き合わせ
            edited = {e["id"]: e["policy"] for e in json.loads(EDITS.read_text())["edits"]}
            cross = Counter()
            for j in judgements:
                if j["list"]:
                    cross[f"list/rule={j['list']['status']}/read={'fix' if edited.get(j['id']) == 'list' else 'ok'}"] += 1
                if j["sentence"]:
                    cross[f"sentence/rule={j['sentence']['status']}/read={'fix' if edited.get(j['id']) == 'sentence' else 'ok'}"] += 1
            out[name]["rule_vs_read"] = dict(sorted(cross.items()))
    (F6 / "data/survey.json").write_text(json.dumps(out, ensure_ascii=False, indent=1) + "\n")
    print(json.dumps(out, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()

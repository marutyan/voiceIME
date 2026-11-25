"""通常のvalで、現行からの変化を「一覧の表記が変わった行」と「読みだけが変わった行」に分けてCERの差を数える（CPUだけ）。

(1) は一覧の表記が変わらない行でも、整形モデルへ渡す読みを増やす。悪化がどちらの行で起きたかを分ける。
悪化した行と良くなった行の例も、入力の一覧の差と合わせて残す。結果は evaluation/breakdown.json。
"""
from __future__ import annotations

import json

from voiceime.eval.metrics import calculate_cer

from score_select import SEL, files, read

MODELS = ("FULL-scratch", "F3b-sub", "F3-custom", "F3b-bal")
RULES = ("h", "hf", "hft")
EXAMPLES = 8


def lists(rule: str, split: str) -> dict[str, list[dict]]:
    """行ごとの一覧（表記と読み）。"""
    return {r["id"]: r["glossary"] for r in read(SEL / "evaluation/inputs" / rule / split / "glossary.jsonl")}


def main() -> None:
    """模型と条件ごとに、行の種類別のCER差と例を書き出す。"""
    split = "val"
    refs = {g["id"]: g["target_text"] for g in read(files("FULL-scratch", "current", split)[2])}
    base_lists = lists("current", split)
    out = {}
    for model in MODELS:
        base_run = files(model, "current", split)[0]
        if not base_run.exists():
            continue
        base = {r["id"]: r["hyp"] for r in read(base_run)}
        for rule in RULES:
            run = files(model, rule, split)[0]
            if not run.exists():
                continue
            hyps = {r["id"]: r["hyp"] for r in read(run)}
            new_lists = lists(rule, split)
            groups = {"surfaces_changed": [], "readings_only_changed": [], "unchanged": []}
            for i in refs:
                old = {e["surface"]: e["readings"] for e in base_lists[i]}
                new = {e["surface"]: e["readings"] for e in new_lists[i]}
                kind = ("surfaces_changed" if set(old) != set(new)
                        else "readings_only_changed" if old != new else "unchanged")
                groups[kind].append(i)
            summary = {}
            for kind, ids in groups.items():
                a = calculate_cer([refs[i] for i in ids], [base[i] for i in ids]) if ids else None
                b = calculate_cer([refs[i] for i in ids], [hyps[i] for i in ids]) if ids else None
                summary[kind] = {"rows": len(ids),
                                 "edit_errors_current": a["edit_errors"] if a else 0,
                                 "edit_errors_rule": b["edit_errors"] if b else 0,
                                 "changed_outputs": sum(base[i] != hyps[i] for i in ids)}
            worse = []
            for i in groups["readings_only_changed"] + groups["surfaces_changed"]:
                da = calculate_cer([refs[i]], [base[i]])["edit_errors"]
                db = calculate_cer([refs[i]], [hyps[i]])["edit_errors"]
                if db > da:
                    old = {e["surface"]: e["readings"] for e in base_lists[i]}
                    new = {e["surface"]: e["readings"] for e in new_lists[i]}
                    worse.append({"id": i, "extra_edits": db - da, "reference": refs[i], "current": base[i], "rule": hyps[i],
                                  "added_surfaces": sorted(set(new) - set(old)),
                                  "added_readings": {s: [r for r in new[s] if r not in old[s]] for s in new
                                                     if s in old and new[s] != old[s]}})
            worse.sort(key=lambda r: -r["extra_edits"])
            out[f"{model}/{rule}"] = {"groups": summary, "worse_rows": len(worse), "worst": worse[:EXAMPLES]}
    (SEL / "evaluation/breakdown.json").write_text(json.dumps(out, ensure_ascii=False, indent=1) + "\n")
    print(json.dumps({k: {"groups": v["groups"], "worse_rows": v["worse_rows"]} for k, v in out.items()},
                     ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()

"""一覧に新しく入った語を、正解に無いのに書いた例を数える（CPUだけ）。(1) で見つかった「短い表記を長い用語へ書き換える」型の確認。

現行と比べて条件の一覧に新しく入った語 L について、条件の出力に L があり、正解文にも現行の出力にも L が無いものを
「誤った書き込み」とする。そのうち、正解の用語 T が L の一部である（例：Parameter Store と AWS Systems Manager Parameter Store）か、
現行の出力にあった T が条件の出力から消えたものを「書き換え」とする。比較は NFKC・casefold の部分文字列。
結果は evaluation/rewrites.json。
"""
from __future__ import annotations

import json
import unicodedata

from score_select import SEL, files, read

MODELS = ("FULL-scratch", "F3b-sub", "F3-custom", "F3b-bal")
RULES = ("h", "hf", "hft", "g", "gf")
SPLITS = ("val", "val-custom", "add-custom", "test-novel", "novel-custom")
EXAMPLES = 10


def norm(text: str) -> str:
    """大小文字と全角半角をそろえる。"""
    return unicodedata.normalize("NFKC", text).casefold()


def surfaces(rule: str, split: str) -> dict[str, set[str]]:
    """行ごとの一覧の表記。"""
    return {r["id"]: {e["surface"] for e in r["glossary"]}
            for r in read(SEL / "evaluation/inputs" / rule / split / "glossary.jsonl")}


def main() -> None:
    """モデル・条件・集合ごとに数え、例とともに書き出す。"""
    out = {}
    for split in SPLITS:
        base_lists = surfaces("current", split)
        for model in MODELS:
            base_run = files(model, "current", split)[0]
            if not base_run.exists():
                continue
            base = {r["id"]: r["hyp"] for r in read(base_run)}
            manifest = {g["id"]: g for g in read(files(model, "current", split)[2])}
            for rule in RULES:
                run = files(model, rule, split)[0]
                if not run.exists():
                    continue
                hyps = {r["id"]: r["hyp"] for r in read(run)}
                lists = surfaces(rule, split)
                wrong, rewrites, examples = 0, 0, []
                rows = set()
                for i, g in manifest.items():
                    ref, old, new = norm(g["target_text"]), norm(base[i]), norm(hyps[i])
                    terms = [norm(t) for t in g["terms"]]
                    for term in sorted(lists[i] - base_lists[i]):
                        t = norm(term)
                        if t not in new or t in ref or t in old:
                            continue
                        wrong += 1
                        rows.add(i)
                        rewritten = [x for x in terms if x and (x in t or (x in old and x not in new))]
                        if rewritten:
                            rewrites += 1
                            if len(examples) < EXAMPLES:
                                examples.append({"id": i, "listed": term, "reference_terms": g["terms"],
                                                 "reference": g["target_text"], "current": base[i], "rule": hyps[i]})
                out[f"{model}/{rule}/{split}"] = {"wrong_new_terms": wrong, "rows": len(rows),
                                                  "rewrites": rewrites, "examples": examples}
    (SEL / "evaluation/rewrites.json").write_text(json.dumps(out, ensure_ascii=False, indent=1) + "\n")
    print(json.dumps({k: {x: v[x] for x in ("wrong_new_terms", "rows", "rewrites")} for k, v in out.items()},
                     ensure_ascii=False))


if __name__ == "__main__":
    main()

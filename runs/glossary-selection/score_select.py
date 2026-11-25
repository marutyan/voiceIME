"""4つの選び方の評価出力を採点し、現行との差に行の復元抽出の95%区間を付ける（CPUだけ）。

採点はF3-customの score_f3.py と同じ関数（通常文は score_fix・score_fix2、専用評価は第2回の対象語の数え方）。
発話にない用語の挿入は、専用評価3集合にも同じ関数（score_fix2.extra_counts）を当てる。
最初に現行の条件で既報値を再現できること、F3-customの評価出力と同じ文が出ていることを確かめる。
区間は bootstrap_f3.py と同じ（2,000回、seed 0、行ごとの編集数の和を参照文字数の和で割ったCER）。
通常文も再認識した参考の条件（<条件>-rerun）は、同じく再認識した現行（current-rerun）と比べる。
"""
from __future__ import annotations

import json
import random
import sys
from pathlib import Path

import score_fix
from score_f3 import custom, regular
from score_fix2 import common_seen_terms, extra_counts
from voiceime.eval.metrics import calculate_cer, calculate_term_accuracy

HOME = Path.home()
SEL = HOME / "voiceime-work-select"
F3 = HOME / "voiceime-work-f3custom"
ROUND2 = HOME / "voiceime-work-custom/round2"
MODELS = ("FULL-scratch", "F3-custom", "F3b-sub", "F3b-bal")
# 現行の条件と同じ入力でそれぞれの担当が出した評価出力。同じ文が出ているかを確かめる（無ければ確かめない）。
REFERENCE_OUTPUTS = {
    "FULL-scratch": F3 / "evaluation/FULL-scratch/inference",
    "F3-custom": F3 / "evaluation/F3-custom/inference",
    "F3b-sub": HOME / "voiceime-work-f3b/evaluation/F3b-sub/inference",
    "F3b-bal": HOME / "voiceime-work-f3b/evaluation/F3b-bal/inference",
}
# 本評価の4条件と、通常文も再認識した参考の4条件（valとtest-novelだけ）。
RULES = ("current", "h", "hf", "hft", "g", "gf",
         "current-rerun", "h-rerun", "hf-rerun", "hft-rerun", "g-rerun", "gf-rerun")
REGULAR = ("val", "test-novel")
CUSTOM = ("val-custom", "novel-custom", "add-custom")
# 既報値（F3-customの記録）。通常文は（用語の正解数、CER）、専用評価は対象語の正解数。F3bは既報値が無い。
EXPECTED = {
    "FULL-scratch": {"val": (1350, 0.0266), "test-novel": (412, 0.0336),
                     "val-custom": 571, "novel-custom": 19, "add-custom": 362},
    "F3-custom": {"val": (1341, 0.0306), "test-novel": (405, 0.0385),
                  "val-custom": 714, "novel-custom": 19, "add-custom": 487},
}


def read(path):
    """JSONLを順序どおりに読む。"""
    with open(path, encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def files(model: str, rule: str, split: str) -> tuple[Path, Path, Path]:
    """評価出力、評価時の一覧、manifest。"""
    jobs = json.loads((SEL / "evaluation/inputs" / rule / "jobs.json").read_text())
    return (SEL / "evaluation" / model / rule / "inference" / f"{split}.jsonl",
            Path(jobs[split]["glossary"]), Path(jobs[split]["manifest"]))


def per_row(run: Path, manifest: Path, split: str) -> dict[str, tuple[int, int, int]]:
    """行ごとの（CERの編集数、参照文字数、用語の正解数）。専用評価の用語は対象語（読みを替えた語）。"""
    hyps = {r["id"]: r["hyp"] for r in read(run)}
    out = {}
    for g in read(manifest):
        hyp = hyps[g["id"]]
        cer = calculate_cer([g["target_text"]], [hyp])
        if split in CUSTOM:
            correct = calculate_term_accuracy([g["custom"]["surface"]], [], hyp)["correct"]
        else:
            correct = calculate_term_accuracy(g["terms"], g.get("glossary", []), hyp)["correct"]
        out[g["id"]] = (cer["edit_errors"], cer["reference_characters"], correct)
    return out


def interval(a: list, b: list, seed: int = 0, rounds: int = 2000) -> dict:
    """b−aの、CER差（ポイント）と用語の正解数の差の点推定と95%区間。"""
    rng = random.Random(seed)
    n = len(a)

    def stats(idx):
        cer = lambda xs: sum(xs[i][0] for i in idx) / max(1, sum(xs[i][1] for i in idx))
        return 100 * (cer(b) - cer(a)), sum(b[i][2] - a[i][2] for i in idx)

    point = stats(range(n))
    draws = [stats([rng.randrange(n) for _ in range(n)]) for _ in range(rounds)]
    cer_draws = sorted(d[0] for d in draws)
    term_draws = sorted(d[1] for d in draws)
    return {"rows": n, "cer_diff_pt": round(point[0], 3), "cer_ci95": [round(cer_draws[49], 3), round(cer_draws[1949], 3)],
            "terms_diff": point[1], "terms_ci95": [term_draws[49], term_draws[1949]],
            "better_worse_same": [sum(y[0] < x[0] for x, y in zip(a, b)), sum(y[0] > x[0] for x, y in zip(a, b)),
                                  sum(y[0] == x[0] for x, y in zip(a, b))]}


def main() -> None:
    """採点・再現の確認・区間を evaluation/scores.json と evaluation/bootstrap.json に保存する。"""
    seen = common_seen_terms()
    # 専用評価にも発話にない用語の挿入を数えるため、採点関数が読むmanifestの表へ専用評価を足す。
    for split in CUSTOM:
        score_fix.MANIFESTS[split] = ROUND2 / "tts" / split / "manifest.jsonl"
    scores, rows, checks = {}, {}, {}
    for model in MODELS:
        for rule in RULES:
            for split in (*REGULAR, *CUSTOM):
                if rule.endswith("-rerun") and split in CUSTOM:
                    continue
                run, lists, manifest = files(model, rule, split)
                if not run.exists():
                    continue
                if split in REGULAR:
                    m = regular(run, lists, split, seen)
                else:
                    m, _ = custom(run, lists, split)
                    m["unspoken_insertions"] = extra_counts(run, split, lists, seen)["raw"]["unspoken_insertions"]
                # 現行の辞書の読みで判定した挿入（(1) は一覧の読みを増やし、挿入を少なく数えるため、条件間の比較用）。
                neutral = lists.parent / "glossary-current-readings.jsonl"
                m["unspoken_insertions_current_readings"] = extra_counts(run, split, neutral, seen)["raw"]["unspoken_insertions"]
                listed = [len(r["glossary"]) for r in read(lists)]
                m["list_entries_mean"] = round(sum(listed) / len(listed), 2)
                rows[(model, rule, split)] = per_row(run, manifest, split)
                term_sum = sum(v[2] for v in rows[(model, rule, split)].values())
                if term_sum != m["terms_correct" if split in REGULAR else "target_correct"]:
                    raise ValueError(f"{model} {rule} {split}: 行ごとの用語数が採点と合わない")
                scores.setdefault(model, {}).setdefault(rule, {})[split] = m
                if rule == "current":
                    got = ((m["terms_correct"], round(m["cer"], 4)) if split in REGULAR else m["target_correct"])
                    expected = EXPECTED.get(model, {}).get(split)
                    check = {"expected": expected, "got": got, "reproduced": expected is None or got == expected}
                    reference = REFERENCE_OUTPUTS[model] / f"{split}.jsonl"
                    if reference.exists():
                        ref_hyps = {r["id"]: r["hyp"] for r in read(reference)}
                        same = sum(r["hyp"] == ref_hyps[r["id"]] for r in read(run))
                        check["same_output_as_reference_eval"] = f"{same}/{len(ref_hyps)}"
                    checks[f"{model}/{split}"] = check
    bootstrap = {}
    for (model, rule, split), b in rows.items():
        base = "current-rerun" if rule.endswith("-rerun") else "current"
        if rule == base or (model, base, split) not in rows:
            continue
        a = rows[(model, base, split)]
        ids = list(a)
        groups = {"all": ids}
        if split in REGULAR:
            manifest = files(model, rule, split)[2]
            tags = {g["id"]: g.get("tags") or [] for g in read(manifest)}
            for tag in ("self_correction", "list"):
                groups[tag] = [i for i in ids if tag in tags[i]]
        for group, selected in groups.items():
            bootstrap[f"{model}/{rule}/{split}/{group}"] = interval([a[i] for i in selected], [b[i] for i in selected])
    payload = {"reproduction": checks, "scores": scores}
    (SEL / "evaluation/scores.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n")
    (SEL / "evaluation/bootstrap.json").write_text(json.dumps(bootstrap, ensure_ascii=False, indent=2) + "\n")
    print(json.dumps(checks, ensure_ascii=False, indent=1))
    if not all(c["reproduced"] for c in checks.values()):
        sys.exit("現行の条件で既報値を再現できない")


if __name__ == "__main__":
    main()

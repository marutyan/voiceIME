"""F6-ref（seed 0・1と2本の平均）と、比較対象の F5-sc-soup01・F4-sc-soup01・F3b-sub-soup01 を採点し、平均どうしのCER差の95%区間を出す（CPU、faculty）。

採点はこれまでと同じ関数（score_f3.regular・custom、F4-sc・F5-sc と同じ val-selfcorr の数え方）、区間も同じ行の復元抽出
（bootstrap_f3.interval、2,000回、seed 0）。正解文を直した val-r2 は、推論の出力を元の val と共有し（入力は同じ）、
正解（target_text と terms）だけを data/val-r2/manifest.jsonl に替えて、元の val と同じ関数で採点する。
採点の前に、F4-sc の記録（~/voiceime-work-f4sc/evaluation/scores.json の F4-sc-soup01・F3b-sub-soup01 の全項目、
bootstrap.json の F4-sc-soup01 − F3b-sub-soup01 の全区分）を再現し、val-r2 の採点関数が元の val で score_f3.regular と
同じ値を返すことを確かめる。

使い方：
  score_f6ref.py prelim  # 再現の確認と、既存モデルの val・val-r2 の採点だけ（F6-ref の学習前）。evaluation/scores-prelim.json
  score_f6ref.py         # 全モデル・全集合。evaluation/scores.json と bootstrap.json
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import score_fix
from bootstrap_f3 import interval
from score_f3 import CUSTOM, REGULAR, custom, read, regular
from score_fix2 import common_seen_terms, extra_counts
from voiceime.eval.metrics import calculate_cer, calculate_tag_metrics

HOME = Path.home()
F3 = HOME / "voiceime-work-f3custom"
F3B = HOME / "voiceime-work-f3b"
F4 = HOME / "voiceime-work-f4sc"
F5 = HOME / "voiceime-work-f5sc"
F6 = HOME / "voiceime-work-f6ref"
JOBS = json.loads((F3 / "evaluation/inputs/jobs.json").read_text())
VAL_R2 = F6 / "data/val-r2/manifest.jsonl"
MANIFESTS = {"val-selfcorr": F4 / "data/val-selfcorr/manifest.jsonl",
             "val-selfcorr-t6": F5 / "data/val-selfcorr-t6/manifest.jsonl",
             "val-r2": VAL_R2}
# 5集合の出力がある作業場（既存のモデルは元の作業場を読むだけ）。
ROOTS = {"F3b-sub-soup01": F3B / "seeds", "F4-sc-soup01": F4, "F5-sc-soup01": F5,
         "F6-ref-s0": F6, "F6-ref-s1": F6, "F6-ref-soup01": F6}
BASELINES = ("F3b-sub-soup01", "F4-sc-soup01", "F5-sc-soup01")
# 区間を出す比較（左が基準）。主は平均どうしの F6-ref − F5-sc と F6-ref − F3b-sub。F4-sc − F3b-sub は記録の再現と val-r2 の比較のため。
PAIRS = (("F5-sc-soup01", "F6-ref-soup01"), ("F3b-sub-soup01", "F6-ref-soup01"), ("F4-sc-soup01", "F6-ref-soup01"),
         ("F3b-sub-soup01", "F5-sc-soup01"), ("F3b-sub-soup01", "F4-sc-soup01"))
TYPES = ("1", "2", "3", "4", "5")
# 正解文の方針に関わる集合（元の val と val-r2）。
VAL_SPLITS = ("val", "val-r2")


def run_path(model: str, split: str) -> Path:
    """評価出力のファイル。val-r2 は val と同じ出力を使う。"""
    if split == "val-r2":
        split = "val"
    if split == "val-selfcorr-t6":
        root = F6 if model.startswith("F6-") else F5
    elif split == "val-selfcorr":
        root = F6 if model.startswith("F6-") else F5 if model.startswith("F5-") else F4
    else:
        root = ROOTS[model]
    return root / "evaluation" / model / "inference" / f"{split}.jsonl"


def regular_manifest(run: Path, lists: Path, manifest: Path, seen: set) -> dict:
    """score_f3.regular と同じ数え方で、正解だけを manifest に替えて採点する（val-r2 用）。

    score_fix.score と score_fix2.extra_counts は分割名で正解のファイルを引くため、val-r2 の名前で正解のファイルを登録して呼ぶ。
    発話に無い用語の挿入（extra_counts）は話し言葉と一覧から決まり、正解文を直しても変わらない。
    """
    score_fix.MANIFESTS["val-r2"] = manifest
    m = score_fix.score(run, "val-r2", lists)["raw"]
    m.update(extra_counts(run, "val-r2", lists, seen)["raw"])
    hyps = {r["id"]: r["hyp"] for r in read(run)}
    tags = calculate_tag_metrics([{**r, "hyp": hyps[r["id"]]} for r in read(manifest)])
    out = {"terms_correct": m["correct"], "terms": m["terms"], "cer": m["cer"]["rate"],
           "unspoken_insertions": m["unspoken_insertions"]}
    for tag in ("self_correction", "list"):
        out[tag] = {"rows": tags[tag]["count"], "cer": tags[tag]["cer"]["rate"], "exact": tags[tag]["exact_matches"]}
    return out


def score_selfcorr(model: str, split: str, types: tuple[str, ...]) -> dict:
    """val-selfcorr（型1〜5）か型6を型ごとに採点する（F4-sc・F5-sc の score_selfcorr と同じ数え方）。"""
    hyps = {r["id"]: r["hyp"] for r in read(run_path(model, split))}
    rows = read(MANIFESTS[split])
    out = {}
    for name in ("all", *types):
        sel = [r for r in rows if name == "all" or r["selfcorr_type"] == name]
        per = [calculate_cer([r["target_text"]], [hyps[r["id"]]]) for r in sel]
        count_ok = sum(all(hyps[r["id"]].count(t) == r["target_text"].count(t) for t in r["terms"]) for r in sel)
        out[name] = {"rows": len(sel), "cer": sum(c["edit_errors"] for c in per) / sum(c["reference_characters"] for c in per),
                     "exact": sum(c["edit_errors"] == 0 for c in per), "term_count_ok": count_ok}
    return out


def lists_path(split: str) -> Path:
    """評価時の一覧（val-r2 は val と同じ）。"""
    return F3 / "evaluation/inputs" / ("val" if split == "val-r2" else split) / "glossary.jsonl"


def score_model(model: str, seen: set, splits: tuple[str, ...] | None = None) -> dict:
    """1モデルを全集合（または指定の集合）で採点する。"""
    result = {}
    for split in splits or (*REGULAR, "val-r2", *CUSTOM, "val-selfcorr", "val-selfcorr-t6"):
        if split in REGULAR:
            result[split] = regular(run_path(model, split), lists_path(split), split, seen)
        elif split == "val-r2":
            result[split] = regular_manifest(run_path(model, split), lists_path(split), VAL_R2, seen)
        elif split in CUSTOM:
            result[split] = custom(run_path(model, split), lists_path(split), split)[0]
        elif split == "val-selfcorr":
            result[split] = score_selfcorr(model, split, TYPES)
        else:
            result[split] = score_selfcorr(model, split, ())
    return result


def edits(model: str, split: str, refs: list[dict]) -> list[tuple[int, int]]:
    """行ごとの（編集数、参照文字数）。"""
    hyps = {r["id"]: r["hyp"] for r in read(run_path(model, split))}
    return [(c["edit_errors"], c["reference_characters"])
            for c in (calculate_cer([r["target_text"]], [hyps[r["id"]]]) for r in refs)]


def groups(split: str) -> dict[str, list[dict]]:
    """区間を出す区分：全行、通常の集合（val、val-r2、test-novel）では言い直し・箇条書き、val-selfcorr では型ごと。"""
    refs = read(MANIFESTS[split]) if split in MANIFESTS else read(JOBS[split]["manifest"])
    out = {"all": refs}
    if split in (*REGULAR, "val-r2"):
        for tag in ("self_correction", "list"):
            out[tag] = [r for r in refs if tag in (r.get("tags") or [])]
    if split == "val-selfcorr":
        for t in TYPES:
            out[f"type{t}"] = [r for r in refs if r["selfcorr_type"] == t]
    return out


def reproduce(seen: set) -> None:
    """F4-sc の記録を再現し、val-r2 の採点関数が元の val で score_f3.regular と同じ値を返すことを確かめる。"""
    reported = json.loads((F4 / "evaluation/scores.json").read_text())["scores"]
    for model in ("F3b-sub-soup01", "F4-sc-soup01"):
        got = score_model(model, seen, (*REGULAR, *CUSTOM, "val-selfcorr"))
        if got != reported[model]:
            raise ValueError(f"F4-sc の記録の値を再現できない: {model}")
        same = regular_manifest(run_path(model, "val"), lists_path("val"), Path(JOBS["val"]["manifest"]), seen)
        if same != reported[model]["val"]:
            raise ValueError(f"val-r2 の採点関数が元の val で記録と違う: {model}")
    record = json.loads((F4 / "evaluation/bootstrap.json").read_text())
    for split in (*REGULAR, *CUSTOM, "val-selfcorr"):
        for name, refs in groups(split).items():
            key = f"F4-sc-soup01 - F3b-sub-soup01/{split}/{name}"
            if interval(edits("F3b-sub-soup01", split, refs), edits("F4-sc-soup01", split, refs)) != record[key]:
                raise ValueError(f"F4-sc の記録の区間を再現できない: {key}")
    print("F4-sc の記録（scores.json の2モデル、bootstrap.json の平均どうし15区分）と、val-r2 の採点関数の一致を確かめた", flush=True)


def main() -> None:
    """記録を再現してから採点と区間を保存する。"""
    seen = common_seen_terms()
    reproduce(seen)
    (F6 / "evaluation").mkdir(parents=True, exist_ok=True)
    if sys.argv[1:] == ["prelim"]:
        models = [m for m in BASELINES if run_path(m, "val").exists()]
        scores = {m: score_model(m, seen, VAL_SPLITS) for m in models}
        boot = {}
        for split in VAL_SPLITS:
            for name, refs in groups(split).items():
                for ref, new in PAIRS:
                    if ref in models and new in models:
                        boot[f"{new} - {ref}/{split}/{name}"] = interval(edits(ref, split, refs), edits(new, split, refs))
        (F6 / "evaluation/scores-prelim.json").write_text(
            json.dumps({"scores": scores, "bootstrap": boot}, ensure_ascii=False, indent=1) + "\n")
        print(json.dumps({"scores": scores, "bootstrap": boot}, ensure_ascii=False, indent=0))
        return
    scores = {model: score_model(model, seen) for model in ROOTS}
    boot = {}
    for split in (*REGULAR, "val-r2", *CUSTOM, "val-selfcorr", "val-selfcorr-t6"):
        for name, refs in groups(split).items():
            cache = {m: edits(m, split, refs) for m in ROOTS}
            for ref, new in PAIRS:
                boot[f"{new} - {ref}/{split}/{name}"] = interval(cache[ref], cache[new])
    # 型1〜6をまとめた600行（型1〜5の500行と型6の100行）。
    for ref, new in PAIRS:
        a = edits(ref, "val-selfcorr", groups("val-selfcorr")["all"]) + edits(ref, "val-selfcorr-t6", groups("val-selfcorr-t6")["all"])
        b = edits(new, "val-selfcorr", groups("val-selfcorr")["all"]) + edits(new, "val-selfcorr-t6", groups("val-selfcorr-t6")["all"])
        boot[f"{new} - {ref}/val-selfcorr-1to6/all"] = interval(a, b)
    (F6 / "evaluation/scores.json").write_text(json.dumps({"scores": scores}, ensure_ascii=False, indent=1) + "\n")
    (F6 / "evaluation/bootstrap.json").write_text(json.dumps(boot, ensure_ascii=False, indent=1) + "\n")
    print(json.dumps({k: v for k, v in boot.items() if k.startswith("F6-ref-soup01 - F5")}, ensure_ascii=False, indent=0))


if __name__ == "__main__":
    main()

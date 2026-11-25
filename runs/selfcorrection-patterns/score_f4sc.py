"""F4-sc（seed 0・1と2本の平均）と既定の F3b-sub-soup01（と元の2本）を、評価5集合と val-selfcorr で採点し、
平均どうしのCER差の95%区間を出す（CPU、faculty）。

評価5集合はこれまでと同じ関数（score_f3.regular・custom）で採点し、先に F3b-sub-soup01 の記録
（~/voiceime-work-f3b/seeds/scores.json）を全項目で再現する。区間はこれまでと同じ行の復元抽出
（bootstrap_f3.interval、2,000回、seed 0）で、先に記録の区間（soup01 − F3b-sub の val 全体）を再現する。
val-selfcorr は型ごとに、CER（行をまとめた文字誤り率）、完全一致（CERの正規化の後に誤り0）、
用語の回数の一致（正解文の各用語が出力に正解と同じ回数だけある行）を数える。
結果は ~/voiceime-work-f4sc/evaluation/scores.json と bootstrap.json。
"""
from __future__ import annotations

import json
from pathlib import Path

from bootstrap_f3 import interval
from score_f3 import CUSTOM, REGULAR, custom, read, regular
from score_fix2 import common_seen_terms
from voiceime.eval.metrics import calculate_cer

HOME = Path.home()
F3 = HOME / "voiceime-work-f3custom"
F3B = HOME / "voiceime-work-f3b"
F4 = HOME / "voiceime-work-f4sc"
JOBS = json.loads((F3 / "evaluation/inputs/jobs.json").read_text())
SC_MANIFEST = F4 / "data/val-selfcorr/manifest.jsonl"
# 評価5集合の出力がある作業場（既存のモデルは元の作業場を読むだけ）。val-selfcorr は全モデルとも F4 の作業場。
ROOTS = {"F3b-sub": F3B, "F3b-sub-s1": F3B, "F3b-sub-soup01": F3B / "seeds",
         "F4-sc-s0": F4, "F4-sc-s1": F4, "F4-sc-soup01": F4}
# 平均どうしの比較（左が基準）と、同じseedどうしの比較。
PAIRS = (("F3b-sub-soup01", "F4-sc-soup01"), ("F3b-sub", "F4-sc-s0"), ("F3b-sub-s1", "F4-sc-s1"))
TYPES = ("1", "2", "3", "4", "5")


def run_path(model: str, split: str) -> Path:
    """評価出力のファイル。"""
    root = F4 if split == "val-selfcorr" else ROOTS[model]
    return root / "evaluation" / model / "inference" / f"{split}.jsonl"


def score_selfcorr(model: str) -> dict:
    """val-selfcorr を型ごとに採点する。"""
    hyps = {r["id"]: r["hyp"] for r in read(run_path(model, "val-selfcorr"))}
    rows = read(SC_MANIFEST)
    out = {}
    for name in ("all", *TYPES):
        sel = [r for r in rows if name == "all" or r["selfcorr_type"] == name]
        per = [calculate_cer([r["target_text"]], [hyps[r["id"]]]) for r in sel]
        count_ok = sum(all(hyps[r["id"]].count(t) == r["target_text"].count(t) for t in r["terms"]) for r in sel)
        out[name] = {"rows": len(sel), "cer": sum(c["edit_errors"] for c in per) / sum(c["reference_characters"] for c in per),
                     "exact": sum(c["edit_errors"] == 0 for c in per), "term_count_ok": count_ok}
    return out


def edits(model: str, split: str, refs: list[dict]) -> list[tuple[int, int]]:
    """行ごとの（編集数、参照文字数）。"""
    hyps = {r["id"]: r["hyp"] for r in read(run_path(model, split))}
    return [(c["edit_errors"], c["reference_characters"])
            for c in (calculate_cer([r["target_text"]], [hyps[r["id"]]]) for r in refs)]


def groups(split: str) -> dict[str, list[dict]]:
    """区間を出す区分：全行、通常の2集合では言い直し・箇条書き、val-selfcorr では型ごと。"""
    refs = read(SC_MANIFEST) if split == "val-selfcorr" else read(JOBS[split]["manifest"])
    out = {"all": refs}
    if split in REGULAR:
        for tag in ("self_correction", "list"):
            out[tag] = [r for r in refs if tag in (r.get("tags") or [])]
    if split == "val-selfcorr":
        for t in TYPES:
            out[f"type{t}"] = [r for r in refs if r["selfcorr_type"] == t]
    return out


def main() -> None:
    """記録を再現してから採点と区間を保存する。"""
    seen = common_seen_terms()
    scores = {}
    for model in ROOTS:
        result = {}
        for split in (*REGULAR, *CUSTOM):
            lists = F3 / "evaluation/inputs" / split / "glossary.jsonl"
            result[split] = (regular(run_path(model, split), lists, split, seen) if split in REGULAR
                             else custom(run_path(model, split), lists, split)[0])
        result["val-selfcorr"] = score_selfcorr(model)
        scores[model] = result
    reported = json.loads((F3B / "seeds/scores.json").read_text())["scores"]
    for model in ("F3b-sub", "F3b-sub-s1", "F3b-sub-soup01"):
        if {k: v for k, v in scores[model].items() if k != "val-selfcorr"} != reported[model]:
            raise ValueError(f"記録の値を再現できない: {model}")
    record = json.loads((F3B / "seeds/bootstrap.json").read_text())["F3b-sub-soup01 - F3b-sub/val/all"]
    val_all = read(JOBS["val"]["manifest"])
    if interval(edits("F3b-sub", "val", val_all), edits("F3b-sub-soup01", "val", val_all)) != record:
        raise ValueError("記録の区間を再現できない")
    boot = {}
    for split in (*REGULAR, *CUSTOM, "val-selfcorr"):
        for name, refs in groups(split).items():
            cache = {m: edits(m, split, refs) for m in ROOTS}
            for ref, new in PAIRS:
                boot[f"{new} - {ref}/{split}/{name}"] = interval(cache[ref], cache[new])
    (F4 / "evaluation").mkdir(parents=True, exist_ok=True)
    (F4 / "evaluation/scores.json").write_text(json.dumps({"scores": scores}, ensure_ascii=False, indent=1) + "\n")
    (F4 / "evaluation/bootstrap.json").write_text(json.dumps(boot, ensure_ascii=False, indent=1) + "\n")
    print(json.dumps({k: v for k, v in boot.items() if k.startswith("F4-sc-soup01")}, ensure_ascii=False, indent=0))


if __name__ == "__main__":
    main()

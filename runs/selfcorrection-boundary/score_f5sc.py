"""F5-sc（seed 0・1と2本の平均）を、F4-sc-soup01（既定）と F3b-sub-soup01 と同じ方法で採点し、平均どうしのCER差の95%区間を出す（CPU、faculty）。

採点はこれまでと同じ関数（score_f3.regular・custom、F4-sc の score_selfcorr と同じ数え方）で、区間も同じ行の復元抽出
（bootstrap_f3.interval、2,000回、seed 0）。採点の前に、F4-sc の記録（~/voiceime-work-f4sc/evaluation/scores.json の
F4-sc-soup01 と F3b-sub-soup01 の全項目、bootstrap.json の F4-sc-soup01 − F3b-sub-soup01 の全区分）を再現する。
`reproduce` を引数に渡すと再現の確認だけを行う（F5-sc の推論の前に実行できる）。
val-selfcorr の型6（100行、data/val-selfcorr-t6）は型1〜5の500行と別の集合として採点し、旧2モデルもここで推論した出力を読む。
結果は ~/voiceime-work-f5sc/evaluation/scores.json と bootstrap.json。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

from bootstrap_f3 import interval
from score_f3 import CUSTOM, REGULAR, custom, read, regular
from score_fix2 import common_seen_terms
from voiceime.eval.metrics import calculate_cer

HOME = Path.home()
F3 = HOME / "voiceime-work-f3custom"
F3B = HOME / "voiceime-work-f3b"
F4 = HOME / "voiceime-work-f4sc"
F5 = HOME / "voiceime-work-f5sc"
JOBS = json.loads((F3 / "evaluation/inputs/jobs.json").read_text())
MANIFESTS = {"val-selfcorr": F4 / "data/val-selfcorr/manifest.jsonl",
             "val-selfcorr-t6": F5 / "data/val-selfcorr-t6/manifest.jsonl"}
# 5集合の出力がある作業場（既存のモデルは元の作業場を読むだけ）。val-selfcorr は F4 の作業場（F5-sc は F5）、型6は全モデル F5。
ROOTS = {"F3b-sub-soup01": F3B / "seeds", "F4-sc-soup01": F4,
         "F5-sc-s0": F5, "F5-sc-s1": F5, "F5-sc-soup01": F5}
# 区間を出す比較（左が基準）。主は平均どうし。F4-sc-soup01 − F3b-sub-soup01 は記録の再現と型6のために同じ方法で出す。
PAIRS = (("F4-sc-soup01", "F5-sc-soup01"), ("F3b-sub-soup01", "F5-sc-soup01"), ("F3b-sub-soup01", "F4-sc-soup01"))
TYPES = ("1", "2", "3", "4", "5")


def run_path(model: str, split: str) -> Path:
    """評価出力のファイル。"""
    if split == "val-selfcorr-t6":
        root = F5
    elif split == "val-selfcorr":
        root = F5 if model.startswith("F5-") else F4
    else:
        root = ROOTS[model]
    return root / "evaluation" / model / "inference" / f"{split}.jsonl"


def score_selfcorr(model: str, split: str, types: tuple[str, ...]) -> dict:
    """val-selfcorr（型1〜5）か型6を型ごとに採点する（F4-sc の score_selfcorr と同じ数え方）。"""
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


def score_model(model: str, seen: set, with_t6: bool = True) -> dict:
    """1モデルを全集合で採点する。"""
    result = {}
    for split in (*REGULAR, *CUSTOM):
        lists = F3 / "evaluation/inputs" / split / "glossary.jsonl"
        result[split] = (regular(run_path(model, split), lists, split, seen) if split in REGULAR
                         else custom(run_path(model, split), lists, split)[0])
    result["val-selfcorr"] = score_selfcorr(model, "val-selfcorr", TYPES)
    if with_t6:
        result["val-selfcorr-t6"] = score_selfcorr(model, "val-selfcorr-t6", ())
    return result


def edits(model: str, split: str, refs: list[dict]) -> list[tuple[int, int]]:
    """行ごとの（編集数、参照文字数）。"""
    hyps = {r["id"]: r["hyp"] for r in read(run_path(model, split))}
    return [(c["edit_errors"], c["reference_characters"])
            for c in (calculate_cer([r["target_text"]], [hyps[r["id"]]]) for r in refs)]


def groups(split: str) -> dict[str, list[dict]]:
    """区間を出す区分：全行、通常の2集合では言い直し・箇条書き、val-selfcorr では型ごと。"""
    refs = read(MANIFESTS[split]) if split in MANIFESTS else read(JOBS[split]["manifest"])
    out = {"all": refs}
    if split in REGULAR:
        for tag in ("self_correction", "list"):
            out[tag] = [r for r in refs if tag in (r.get("tags") or [])]
    if split == "val-selfcorr":
        for t in TYPES:
            out[f"type{t}"] = [r for r in refs if r["selfcorr_type"] == t]
    return out


def reproduce(seen: set) -> None:
    """F4-sc の記録（採点の全項目と、F4-sc-soup01 − F3b-sub-soup01 の全区分の区間）を再現できなければ止める。"""
    reported = json.loads((F4 / "evaluation/scores.json").read_text())["scores"]
    for model in ("F3b-sub-soup01", "F4-sc-soup01"):
        if score_model(model, seen, with_t6=False) != reported[model]:
            raise ValueError(f"F4-sc の記録の値を再現できない: {model}")
    record = json.loads((F4 / "evaluation/bootstrap.json").read_text())
    for split in (*REGULAR, *CUSTOM, "val-selfcorr"):
        for name, refs in groups(split).items():
            key = f"F4-sc-soup01 - F3b-sub-soup01/{split}/{name}"
            if interval(edits("F3b-sub-soup01", split, refs), edits("F4-sc-soup01", split, refs)) != record[key]:
                raise ValueError(f"F4-sc の記録の区間を再現できない: {key}")
    print("F4-sc の記録（scores.json の2モデル、bootstrap.json の平均どうし15区分）を再現した", flush=True)


def main() -> None:
    """記録を再現してから採点と区間を保存する。"""
    seen = common_seen_terms()
    reproduce(seen)
    if sys.argv[1:] == ["reproduce"]:
        return
    scores = {model: score_model(model, seen) for model in ROOTS}
    boot = {}
    for split in (*REGULAR, *CUSTOM, "val-selfcorr", "val-selfcorr-t6"):
        for name, refs in groups(split).items():
            cache = {m: edits(m, split, refs) for m in ROOTS}
            for ref, new in PAIRS:
                boot[f"{new} - {ref}/{split}/{name}"] = interval(cache[ref], cache[new])
    # 型1〜6をまとめた600行（型1〜5の500行と型6の100行）。
    for ref, new in PAIRS:
        a = edits(ref, "val-selfcorr", groups("val-selfcorr")["all"]) + edits(ref, "val-selfcorr-t6", groups("val-selfcorr-t6")["all"])
        b = edits(new, "val-selfcorr", groups("val-selfcorr")["all"]) + edits(new, "val-selfcorr-t6", groups("val-selfcorr-t6")["all"])
        boot[f"{new} - {ref}/val-selfcorr-1to6/all"] = interval(a, b)
    (F5 / "evaluation").mkdir(parents=True, exist_ok=True)
    (F5 / "evaluation/scores.json").write_text(json.dumps({"scores": scores}, ensure_ascii=False, indent=1) + "\n")
    (F5 / "evaluation/bootstrap.json").write_text(json.dumps(boot, ensure_ascii=False, indent=1) + "\n")
    print(json.dumps({k: v for k, v in boot.items() if k.startswith("F5-sc-soup01 - F4")}, ensure_ascii=False, indent=0))


if __name__ == "__main__":
    main()

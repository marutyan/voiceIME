"""F7-short（seed 0・1と2本の平均）、F5-sc-soup01、両者を0.5ずつ平均した F5F7-soup を採点し、CER差の95%区間を出す（CPU、faculty）。

既存の集合の採点と区間は F6-ref と同じ関数（score_f6ref.py の写し。score_f3.regular・custom、val-selfcorr の型ごとの数え方、
bootstrap_f3.interval の行の復元抽出 2,000回・seed 0）。採点の前に、F6-ref の記録（scores.json の F5-sc-soup01 の全項目と、
bootstrap.json の F6-ref-soup01 − F5-sc-soup01 の全区分）を再現する。
val-short は種類ごとに数える：CER（行をまとめた値。正解が空の (b) は参照文字数0）、完全一致（句読点を除いて一致）、
(a) 無関係な用語に化けた行（一覧の表記か英字が、正解文に無いのに出力にある）、(b) 空を返した行、(c) 用語の正答。

使い方：score_f7short.py  # evaluation/scores.json と bootstrap.json
"""
from __future__ import annotations

import json
import re
import unicodedata
from collections import Counter
from pathlib import Path

import score_f6ref as S
from bootstrap_f3 import interval
from voiceime.eval.metrics import calculate_cer

HOME = Path.home()
F6 = HOME / "voiceime-work-f6ref"
F7 = HOME / "voiceime-work-f7short"
VS = F7 / "data/val-short"
MODELS = ("F5-sc-soup01", "F7-short-s0", "F7-short-s1", "F7-short-soup01", "F5F7-soup")
# val-short だけは比較対象の単独 seed も推論した（ばらつきの目安。結論には使わない）。
SHORT_ONLY = ("F5-sc-s0", "F5-sc-s1")
# 区間を出す比較（左が基準）。主は F7-short − F5-sc。追加の依頼で、F5-sc-soup01 と F7-short-soup01 を0.5ずつ平均した
# F5F7-soup（4本の seed の平均）を両方と比べる。
PAIRS = (("F5-sc-soup01", "F7-short-soup01"), ("F5-sc-soup01", "F5F7-soup"), ("F7-short-soup01", "F5F7-soup"))
EXISTING = (*S.REGULAR, "val-r2", *S.CUSTOM, "val-selfcorr", "val-selfcorr-t6")
_original_run_path = S.run_path


def run_path(model: str, split: str) -> Path:
    """評価出力のファイル。F7-short と val-short は F7 の作業場、それ以外は F6-ref と同じ場所。"""
    if model.startswith(("F7-", "F5F7-")) or split == "val-short":
        return F7 / "evaluation" / model / "inference" / f"{'val' if split == 'val-r2' else split}.jsonl"
    return _original_run_path(model, split)


S.run_path = run_path


def bare(text: str) -> str:
    """句読点・記号・空白を除いた文字列。"""
    return "".join(c for c in unicodedata.normalize("NFKC", text)
                   if not (c.isspace() or unicodedata.category(c).startswith(("P", "S"))))


def short_rows() -> list[dict]:
    """val-short の正解と、各行の一覧・足した用語。"""
    lists = {r["id"]: [g["surface"] for g in r["glossary"]] for r in S.read(VS / "glossary.jsonl")}
    injected = {r["id"]: r["injected"] for r in S.read(VS / "injected.jsonl")}
    return [{**r, "listed": lists[r["id"]], "injected": injected[r["id"]]} for r in S.read(VS / "manifest.jsonl")]


def leaked(hyp: str, row: dict) -> dict:
    """(a) の出力に、正解文に無い一覧の表記・足した用語・英字が出たか。"""
    target = row["target_text"].casefold()
    out = hyp.casefold()
    listed = [s for s in row["listed"] if s.casefold() in out and s.casefold() not in target]
    return {"listed": bool(listed), "injected": any(s in listed for s in row["injected"]),
            "latin": bool(re.search(r"[A-Za-z]", hyp)) and not re.search(r"[A-Za-z]", row["target_text"])}


def score_short(model: str) -> dict:
    """val-short を種類ごとに採点する。"""
    hyps = {r["id"]: r["hyp"] for r in S.read(run_path(model, "val-short"))}
    rows = short_rows()
    out = {}
    for kind in ("all", "a", "b", "c", "a_known_failure", "a_unseen"):
        sel = [r for r in rows if kind == "all" or r["short_kind"] == kind
               or (kind == "a_known_failure" and r["short_kind"] == "a" and r.get("known_failure"))
               or (kind == "a_unseen" and r["short_kind"] == "a" and not r.get("known_failure"))]
        if kind in ("a_known_failure", "a_unseen"):
            sel = [r for r in sel if r["short_kind"] == "a"]
        per = [calculate_cer([r["target_text"]], [hyps[r["id"]]]) for r in sel]
        ref = sum(c["reference_characters"] for c in per)
        d = {"rows": len(sel), "edit_errors": sum(c["edit_errors"] for c in per),
             "cer": sum(c["edit_errors"] for c in per) / ref if ref else None,
             "exact": sum(bare(hyps[r["id"]]) == bare(r["target_text"]) for r in sel)}
        if kind.startswith("a"):
            d["empty"] = sum(hyps[r["id"]] == "" for r in sel)
            flags = [leaked(hyps[r["id"]], r) for r in sel]
            d.update({"leaked_any": sum(f["listed"] or f["latin"] for f in flags),
                      "leaked_listed": sum(f["listed"] for f in flags),
                      "leaked_injected": sum(f["injected"] for f in flags),
                      "leaked_latin": sum(f["latin"] for f in flags)})
        if kind == "b":
            d.update({"empty": sum(hyps[r["id"]] == "" for r in sel),
                      "empty_or_punct": sum(bare(hyps[r["id"]]) == "" for r in sel)})
        if kind == "c":
            d.update({"empty": sum(hyps[r["id"]] == "" for r in sel),
                      "terms": sum(len(r["terms"]) for r in sel),
                      "terms_correct": sum(t in hyps[r["id"]] for r in sel for t in r["terms"])})
        out[kind] = d
    out["known_failure_outputs"] = [{"id": r["id"], "phrase": r["phrase"], "hyp": hyps[r["id"]]}
                                    for r in rows if r.get("known_failure")]
    return out


def short_groups() -> dict[str, list[dict]]:
    """val-short の区間を出す区分（正解が空の (b) は CER が定義できないため all と a・c だけ）。"""
    rows = short_rows()
    return {"all": rows, "a": [r for r in rows if r["short_kind"] == "a"],
            "c": [r for r in rows if r["short_kind"] == "c"]}


def short_edits(model: str, refs: list[dict]) -> list[tuple[int, int]]:
    """val-short の行ごとの（編集数、参照文字数）。"""
    hyps = {r["id"]: r["hyp"] for r in S.read(run_path(model, "val-short"))}
    return [(c["edit_errors"], c["reference_characters"])
            for c in (calculate_cer([r["target_text"]], [hyps[r["id"]]]) for r in refs)]


def paired_b(a: str, b: str) -> dict:
    """(b) で空を返したかの対応表（両方、片方だけ、どちらも返さない）。"""
    rows = [r for r in short_rows() if r["short_kind"] == "b"]
    ha = {r["id"]: r["hyp"] for r in S.read(run_path(a, "val-short"))}
    hb = {r["id"]: r["hyp"] for r in S.read(run_path(b, "val-short"))}
    c = Counter((ha[r["id"]] == "", hb[r["id"]] == "") for r in rows)
    return {"both_empty": c[(True, True)], f"only_{b}": c[(False, True)], f"only_{a}": c[(True, False)],
            "neither": c[(False, False)]}


def reproduce(seen: set) -> None:
    """F6-ref の記録（F5-sc-soup01 の全項目と、F6-ref-soup01 − F5-sc-soup01 の全区分の区間）を再現する。"""
    reported = json.loads((F6 / "evaluation/scores.json").read_text())["scores"]
    if S.score_model("F5-sc-soup01", seen) != reported["F5-sc-soup01"]:
        raise ValueError("F6-ref の記録の F5-sc-soup01 を再現できない")
    record = json.loads((F6 / "evaluation/bootstrap.json").read_text())
    n = 0
    for split in EXISTING:
        for name, refs in S.groups(split).items():
            key = f"F6-ref-soup01 - F5-sc-soup01/{split}/{name}"
            if S.interval(S.edits("F5-sc-soup01", split, refs), S.edits("F6-ref-soup01", split, refs)) != record[key]:
                raise ValueError(f"F6-ref の記録の区間を再現できない: {key}")
            n += 1
    print(f"F6-ref の記録（F5-sc-soup01 の全項目、平均どうしの区間 {n} 区分）を再現した", flush=True)


def main() -> None:
    """記録を再現してから採点と区間を保存する。"""
    seen = S.common_seen_terms()
    reproduce(seen)
    scores = {m: S.score_model(m, seen) | {"val-short": score_short(m)} for m in MODELS}
    scores.update({m: {"val-short": score_short(m)} for m in SHORT_ONLY})
    boot = {}
    for ref, new in PAIRS:
        for split in EXISTING:
            for name, refs in S.groups(split).items():
                boot[f"{new} - {ref}/{split}/{name}"] = interval(S.edits(ref, split, refs), S.edits(new, split, refs))
        a = S.edits(ref, "val-selfcorr", S.groups("val-selfcorr")["all"]) + S.edits(ref, "val-selfcorr-t6", S.groups("val-selfcorr-t6")["all"])
        b = S.edits(new, "val-selfcorr", S.groups("val-selfcorr")["all"]) + S.edits(new, "val-selfcorr-t6", S.groups("val-selfcorr-t6")["all"])
        boot[f"{new} - {ref}/val-selfcorr-1to6/all"] = interval(a, b)
        for name, refs in short_groups().items():
            boot[f"{new} - {ref}/val-short/{name}"] = interval(short_edits(ref, refs), short_edits(new, refs))
        boot[f"{new} - {ref}/val-short/b-empty-paired"] = paired_b(ref, new)
    (F7 / "evaluation").mkdir(parents=True, exist_ok=True)
    (F7 / "evaluation/scores.json").write_text(json.dumps({"scores": scores}, ensure_ascii=False, indent=1) + "\n")
    (F7 / "evaluation/bootstrap.json").write_text(json.dumps(boot, ensure_ascii=False, indent=1) + "\n")
    print(json.dumps({k: v for k, v in boot.items() if k.endswith("/all") or "val-short" in k}, ensure_ascii=False, indent=0))


if __name__ == "__main__":
    main()

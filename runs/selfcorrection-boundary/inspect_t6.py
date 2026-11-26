"""型6の行ごとの誤りの種類（X を残した、合図を残した）と、第1節で区分した通常の val の23行での F5-sc-soup01 の編集数を数える（CPU、faculty、score-env.sh の環境）。

型6の「X を残した」は出力に X の表記がある行、「合図を残した」は正解文に無い合図の語が出力にある行。
出力は ~/voiceime-work-f5sc/analysis/t6-and-classified.json。
"""
import json
from pathlib import Path

from voiceime.eval.metrics import calculate_cer

HOME = Path.home()
F5 = HOME / "voiceime-work-f5sc"
MODELS = ("F3b-sub-soup01", "F4-sc-soup01", "F5-sc-soup01")
CUE_WORDS = ("じゃなくて", "訂正で", "いや", "違う", "間違えた", "っていうか", "やっぱり")
VAL_RUNS = {"F3b-sub-soup01": HOME / "voiceime-work-f3b/seeds/evaluation/F3b-sub-soup01/inference/val.jsonl",
            "F4-sc-soup01": HOME / "voiceime-work-f4sc/evaluation/F4-sc-soup01/inference/val.jsonl",
            "F5-sc-soup01": F5 / "evaluation/F5-sc-soup01/inference/val.jsonl"}


def read(path):
    """JSONLを読む。"""
    return [json.loads(l) for l in Path(path).open(encoding="utf-8") if l.strip()]


def main():
    """型6の誤りの種類と、区分した23行の編集数を保存する。"""
    rows = read(F5 / "data/val-selfcorr-t6/manifest.jsonl")
    out = {"t6": {}, "classified": []}
    for m in MODELS:
        hyps = {r["id"]: r["hyp"] for r in read(F5 / f"evaluation/{m}/inference/val-selfcorr-t6.jsonl")}
        kept_x = [r["id"] for r in rows if r["pair"]["x"] in hyps[r["id"]]]
        kept_cue = [r["id"] for r in rows if any(hyps[r["id"]].count(w) > r["target_text"].count(w) for w in CUE_WORDS)]
        per = sorted(((calculate_cer([r["target_text"]], [hyps[r["id"]]])["edit_errors"], r["id"]) for r in rows), reverse=True)
        out["t6"][m] = {"kept_x": len(kept_x), "kept_x_ids": kept_x, "kept_cue": len(kept_cue), "kept_cue_ids": kept_cue,
                        "largest_edits": per[:3], "total_edits": sum(e for e, _ in per)}
    classified = json.loads((F5 / "source/classify.json").read_text())["rows"]
    refs = {r["id"]: r for r in read(json.loads((HOME / "voiceime-work-f3custom/evaluation/inputs/jobs.json").read_text())["val"]["manifest"])}
    hyps = {m: {r["id"]: r["hyp"] for r in read(p)} for m, p in VAL_RUNS.items()}
    for c in classified:
        ref = refs[c["id"]]["target_text"]
        e = {m: calculate_cer([ref], [hyps[m][c["id"]]])["edit_errors"] for m in MODELS}
        out["classified"].append({"id": c["id"], "class": c["class"], **e, "hyp_F5": hyps["F5-sc-soup01"][c["id"]]})
    (F5 / "analysis/t6-and-classified.json").write_text(json.dumps(out, ensure_ascii=False, indent=1) + "\n")
    print(json.dumps({m: {k: v for k, v in d.items() if not k.endswith("_ids")} for m, d in out["t6"].items()}, ensure_ascii=False))
    for m in MODELS:
        print(m, "kept_x", out["t6"][m]["kept_x_ids"], "kept_cue", out["t6"][m]["kept_cue_ids"])
    for c in out["classified"]:
        print(c["id"], c["class"], c["F3b-sub-soup01"], c["F4-sc-soup01"], c["F5-sc-soup01"], "|", c["hyp_F5"][:90].replace("\n", " / "))


if __name__ == "__main__":
    main()

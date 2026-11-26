"""通常の val の言い直し行と箇条書き行で、F4-sc-soup01 の出力を F3b-sub-soup01 と行ごとに比べ、
編集数が変わった行を書き出す（CPU、faculty、~/voiceime-work-f3b/score-env.sh の環境）。

書き出した行を読んで、悪化の原因を (a) 型3の学び過ぎ・(b) 箇条書きの前後の語句・(c) 直さなくてよい所への書き足し・その他に分ける。
分けた結果は手で付けた区分（classify.json）として別に保存し、ここでは機械的な比較だけを行う。
出力は ~/voiceime-work-f5sc/analysis/changed-rows.jsonl。
"""
from __future__ import annotations

import json
from pathlib import Path

from voiceime.eval.metrics import calculate_cer

HOME = Path.home()
JOBS = json.loads((HOME / "voiceime-work-f3custom/evaluation/inputs/jobs.json").read_text())
RUNS = {"F3b-sub-soup01": HOME / "voiceime-work-f3b/seeds/evaluation/F3b-sub-soup01/inference/val.jsonl",
        "F4-sc-soup01": HOME / "voiceime-work-f4sc/evaluation/F4-sc-soup01/inference/val.jsonl"}
OUT = HOME / "voiceime-work-f5sc/analysis/changed-rows.jsonl"


def read(path: Path) -> list[dict]:
    """JSONLを順序どおりに読む。"""
    with Path(path).open(encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def main() -> None:
    """言い直し行と箇条書き行のうち編集数が変わった行を、話し言葉・正解・両方の出力と一緒に書き出す。"""
    hyps = {m: {r["id"]: r for r in read(p)} for m, p in RUNS.items()}
    out, counts = [], {}
    for ref in read(JOBS["val"]["manifest"]):
        tags = [t for t in ("self_correction", "list") if t in (ref.get("tags") or [])]
        if not tags:
            continue
        old = hyps["F3b-sub-soup01"][ref["id"]]
        new = hyps["F4-sc-soup01"][ref["id"]]
        e_old = calculate_cer([ref["target_text"]], [old["hyp"]])["edit_errors"]
        e_new = calculate_cer([ref["target_text"]], [new["hyp"]])["edit_errors"]
        for t in tags:
            c = counts.setdefault(t, {"rows": 0, "worse": 0, "better": 0})
            c["rows"] += 1
            c["worse"] += e_new > e_old
            c["better"] += e_new < e_old
        if e_new != e_old:
            out.append({"id": ref["id"], "tags": tags, "delta": e_new - e_old, "edits_old": e_old, "edits_new": e_new,
                        "spoken": ref.get("spoken_marked") or ref.get("spoken_text"),
                        "combined": new["input_text"]["combined_text"], "target": ref["target_text"],
                        "hyp_old": old["hyp"], "hyp_new": new["hyp"]})
    OUT.parent.mkdir(parents=True, exist_ok=True)
    with OUT.open("w", encoding="utf-8") as f:
        for r in sorted(out, key=lambda r: -r["delta"]):
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    print(json.dumps(counts, ensure_ascii=False))


if __name__ == "__main__":
    main()

"""F3-customでFULL-scratch（同じ辞書）より行の編集数が増えたvalの行から、箇条書き・言い直しの行を各10行抜き出す。

抜き出した行は手で読み、悪化の型を val-worse-types.json に記録した。乱数は random.Random(0)。GPUは使わない。
"""
import json
import random
from pathlib import Path

from bootstrap_f3 import JOBS, read
from voiceime.eval.metrics import calculate_cer

F3 = Path.home() / "voiceime-work-f3custom/evaluation"
OUT = Path.home() / "voiceime-work-f3b/data/analysis/val-worse-sample.json"


def errors(ref: str, hyp: str) -> int:
    """1行の文字の編集数。"""
    return calculate_cer([ref], [hyp])["edit_errors"]


def main() -> None:
    """区分ごとに悪化した行を集め、10行ずつ無作為に選んで保存する。"""
    refs = read(JOBS["val"]["manifest"])
    hyps = {m: {r["id"]: r["hyp"] for r in read(F3 / m / "inference/val.jsonl")} for m in ("FULL-scratch", "F3-custom")}
    out = {}
    for tag in ("list", "self_correction"):
        worse = []
        for r in refs:
            if tag not in (r.get("tags") or []):
                continue
            full, f3 = hyps["FULL-scratch"][r["id"]], hyps["F3-custom"][r["id"]]
            delta = errors(r["target_text"], f3) - errors(r["target_text"], full)
            if delta > 0:
                worse.append({"id": r["id"], "tags": r["tags"], "delta": delta, "ref": r["target_text"],
                              "full": full, "f3": f3, "spoken": r.get("spoken_text", "")})
        print(tag, len(worse))
        out[tag] = random.Random(0).sample(worse, min(10, len(worse)))
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()

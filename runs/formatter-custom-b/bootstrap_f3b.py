"""F3b-sub・F3b-balと比較対象（FULL-scratch＋F3の辞書、F3-custom）のCER差を、F3-customと同じ行の復元抽出
（2,000回、seed 0、bootstrap_f3.interval）で区間推定する。先にF3-customの記録の区間を再現する。
"""
from __future__ import annotations

import json
from pathlib import Path

from bootstrap_f3 import JOBS, interval, read
from voiceime.eval.metrics import calculate_cer

HOME = Path.home()
F3 = HOME / "voiceime-work-f3custom"
F3B = HOME / "voiceime-work-f3b"
NEW = ("F3b-sub", "F3b-bal")
SPLITS = ("val", "test-novel", "val-custom", "novel-custom", "add-custom")


def edits(model: str, split: str, refs: list[dict]) -> list[tuple[int, int]]:
    """行ごとの（編集数、参照文字数）。新しい条件はF3bの作業場、比較対象はF3-customの作業場から読む。"""
    root = F3B if model in NEW else F3
    hyps = {r["id"]: r["hyp"] for r in read(root / "evaluation" / model / "inference" / f"{split}.jsonl")}
    out = []
    for r in refs:
        c = calculate_cer([r["target_text"]], [hyps[r["id"]]])
        out.append((c["edit_errors"], c["reference_characters"]))
    return out


def groups(split: str) -> dict[str, list[dict]]:
    """全行と、通常の2集合では言い直し・箇条書きの区分。"""
    refs = read(JOBS[split]["manifest"])
    out = {"all": refs}
    if split in ("val", "test-novel"):
        for tag in ("self_correction", "list"):
            out[tag] = [r for r in refs if tag in (r.get("tags") or [])]
    return out


def main() -> None:
    """記録の区間を再現してから、新しい条件の差を evaluation/bootstrap.json に保存する。"""
    reported = json.loads((F3 / "evaluation/bootstrap.json").read_text())
    pairs = [("FULL-scratch", "F3-custom")] + [(ref, new) for new in NEW for ref in ("FULL-scratch", "F3-custom")]
    result = {}
    for split in SPLITS:
        for name, rows in groups(split).items():
            cache = {m: edits(m, split, rows) for m in ("FULL-scratch", "F3-custom", *NEW)}
            for ref, new in pairs:
                result[f"{new} - {ref}/{split}/{name}"] = interval(cache[ref], cache[new])
            if result[f"F3-custom - FULL-scratch/{split}/{name}"] != reported[f"{split}/{name}"]:
                raise ValueError(f"F3-customの記録の区間を再現できない: {split}/{name}")
    (F3B / "evaluation/bootstrap.json").write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n")
    print(json.dumps(result, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()

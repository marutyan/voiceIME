"""重みの平均と各seed、平均モデルどうしのCER差を、F3bと同じ行の復元抽出（2,000回、seed 0、bootstrap_f3.interval）で
区間推定する。先にF3bとs1の記録の区間（F3b-sub − FULL-scratch、F3b-sub-s1 − F3b-sub）を再現する。
評価出力がそろった組だけを計算する。
"""
from __future__ import annotations

import json
from pathlib import Path

from bootstrap_f3 import interval, read
from bootstrap_f3b import SPLITS, groups
from score_seeds import ROOTS, available
from voiceime.eval.metrics import calculate_cer

HOME = Path.home()
F3B = HOME / "voiceime-work-f3b"
SEEDS = F3B / "seeds"
# （比較対象、比べるモデル）。差は 比べるモデル − 比較対象。最初の2組は記録にある区間で、再現の確認に使う。
PAIRS = (("FULL-scratch", "F3b-sub"), ("F3b-sub", "F3b-sub-s1"),
         ("F3b-sub", "F3b-sub-soup01"), ("F3b-sub-s1", "F3b-sub-soup01"),
         ("F3b-sub", "F3b-sub-soup3"), ("F3b-sub-s1", "F3b-sub-soup3"), ("F3b-sub-s10", "F3b-sub-soup3"),
         ("FULL-scratch", "FULL-soup2"), ("FULL-scratch-s10", "FULL-soup2"),
         ("FULL-soup2", "F3b-sub-soup3"), ("F3b-sub-soup01", "F3b-sub-soup3"), ("FULL-soup2", "F3b-sub-soup01"))
# 再現する記録（キー → ファイルとそのファイルでのキー）。
RECORDS = {"F3b-sub - FULL-scratch": (F3B / "evaluation/bootstrap.json", "F3b-sub - FULL-scratch"),
           "F3b-sub-s1 - F3b-sub": (F3B / "s1/bootstrap.json", "F3b-sub-s1 - F3b-sub")}


def edits(model: str, split: str, refs: list[dict]) -> list[tuple[int, int]]:
    """行ごとの（編集数、参照文字数）。"""
    hyps = {r["id"]: r["hyp"] for r in read(ROOTS[model] / "evaluation" / model / "inference" / f"{split}.jsonl")}
    out = []
    for r in refs:
        c = calculate_cer([r["target_text"]], [hyps[r["id"]]])
        out.append((c["edit_errors"], c["reference_characters"]))
    return out


def main() -> None:
    """記録の区間を再現してから、そろった組の差を seeds/bootstrap.json に保存する。"""
    pairs = [(a, b) for a, b in PAIRS if available(a) and available(b)]
    models = sorted({m for p in pairs for m in p})
    records = {k: json.loads(path.read_text()) for k, (path, _) in RECORDS.items()}
    result = {}
    for split in SPLITS:
        for name, rows in groups(split).items():
            cache = {m: edits(m, split, rows) for m in models}
            for ref, new in pairs:
                result[f"{new} - {ref}/{split}/{name}"] = interval(cache[ref], cache[new])
            for key, (_, record_key) in RECORDS.items():
                if result[f"{key}/{split}/{name}"] != records[key][f"{record_key}/{split}/{name}"]:
                    raise ValueError(f"記録の区間を再現できない: {key}/{split}/{name}")
    (SEEDS / "bootstrap.json").write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n")
    print(json.dumps(result, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()

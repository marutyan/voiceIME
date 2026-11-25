"""F3の辞書で、表記が大文字小文字（と全角半角）の違いだけの語の組を数える（CPUだけ）。

対象は、評価の新規表記（glossary-v3-additions-f3.jsonl）と基準辞書v1・v2の組、および学習時に混ぜる語の元
（training-glossary-f3.jsonl）の中の組。鍵は f3_common.key（NFKC・casefold）。表記全体の組に加え、
複合語の一部（例：electron-log の electron）が単独の語（Electron）と大文字小文字だけ違う場合も数える。
結果は data/case-duplicates.json。
"""
from __future__ import annotations

import json
import re
from collections import defaultdict

from f3_common import BASE_DICT, EXTRA, TRAINING_POOL, key, read
from sel_common import DATA


def groups(surfaces) -> dict[str, list[str]]:
    """鍵が同じで表記が違う語の組（2語以上）。"""
    by_key: dict[str, dict[str, None]] = defaultdict(dict)
    for surface in surfaces:
        by_key[key(surface)][surface] = None
    return {k: list(v) for k, v in by_key.items() if len(v) > 1}


def token_conflicts(surfaces) -> list[dict]:
    """別の語の区切り（ハイフン・空白など）の中に、単独の表記と大文字小文字だけが違う形で現れる語。"""
    standalone = defaultdict(set)
    for surface in surfaces:
        standalone[key(surface)].add(surface)
    out = []
    for surface in sorted(set(surfaces)):
        tokens = [t for t in re.split(r"[-_ ./]", surface) if t]
        if len(tokens) < 2:
            continue
        for token in tokens:
            owners = standalone.get(key(token), set())
            if owners and token not in owners:
                out.append({"surface": surface, "token": token, "standalone": sorted(owners)})
    return out


def main() -> None:
    """新規表記と基準辞書の組、学習の語の元の中の組を書き出す。"""
    base = [r["surface"] for path in BASE_DICT for r in read(path)]
    base_keys = defaultdict(set)
    for surface in base:
        base_keys[key(surface)].add(surface)
    extra = [r["surface"] for r in read(EXTRA)]
    extra_vs_base = sorted(({"additions": s, "base": sorted(base_keys[key(s)])} for s in extra
                            if key(s) in base_keys and s not in base_keys[key(s)]), key=lambda r: r["additions"])
    pool = groups(r["surface"] for r in read(TRAINING_POOL))
    within_base = groups(base)
    pool_surfaces = [r["surface"] for r in read(TRAINING_POOL)]
    conflicts = token_conflicts(pool_surfaces)
    summary = {
        "additions_case_only_vs_base": len(extra_vs_base),
        "training_pool_case_only_groups": len(pool),
        "base_v1_v2_case_only_groups": len(within_base),
        "additions_vs_base": extra_vs_base,
        "training_pool_groups": sorted(pool.values()),
        "training_pool_token_case_conflicts": len(conflicts),
        "token_conflicts": conflicts,
    }
    (DATA / "case-duplicates.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1) + "\n")
    print(json.dumps({k: v for k, v in summary.items() if not isinstance(v, list)}, ensure_ascii=False))
    print([c for c in conflicts if c["token"].lower() == "electron"])


if __name__ == "__main__":
    main()

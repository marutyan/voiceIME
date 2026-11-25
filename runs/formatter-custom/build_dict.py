"""第2回の統合辞書から頭字語の規則だけが根拠の読み（選択用）を除き、学習用の用語集も書き出す。"""
from __future__ import annotations

import hashlib
import json
from collections import Counter

from f3_common import (CUSTOM, CUSTOM_SOURCE, DATA, EXTRA, EXTRA_SOURCE, RULE_ONLY, TRAINING_POOL,
                       merged_entries, excluded_terms, read, records, write)


def digest(path) -> str:
    """ファイルのSHA-256。"""
    return hashlib.sha256(path.read_bytes()).hexdigest()


def strip_readings(source, removed: set[tuple[str, str]], drop_empty: bool) -> tuple[list[dict], Counter]:
    """(表記, 読み)の組を除く。drop_emptyなら読みが残らない語を落とし、そうでなければ表記だけ残す。"""
    rows, counts = [], Counter()
    for row in read(source):
        kept = [r for r in row["readings"] if (row["surface"], r) not in removed]
        counts["removed_readings"] += len(row["readings"]) - len(kept)
        if not kept:
            counts["no_reading_left"] += 1
            if drop_empty:
                continue
        rows.append({**row, "readings": kept,
                     "sources": {r: s for r, s in row.get("sources", {}).items() if r in kept}})
    return rows, counts


def main() -> None:
    """2つの辞書と学習用の用語集を書き、件数とハッシュを記録する。"""
    DATA.mkdir(parents=True, exist_ok=True)
    rule = json.loads(RULE_ONLY.read_text())
    selected = [x for x in rule if x["selection"]]
    by_file = Counter(x["file"] for x in selected)
    removed = {(x["surface"], x["reading"]) for x in selected}
    # 既存語の慣習読みは選択専用のため、読みが無くなった語は行ごと落とす（元の読みは基準辞書に残る）。
    custom, custom_counts = strip_readings(CUSTOM_SOURCE, removed, drop_empty=True)
    # 新規表記は辞書の唯一の出典なので、読みが無くなっても表記だけで残す（表記の一致では選ばれる）。
    extra, extra_counts = strip_readings(EXTRA_SOURCE, removed, drop_empty=False)
    write(CUSTOM, custom)
    write(EXTRA, extra)
    pool = merged_entries(excluded_terms("train"))
    write(TRAINING_POOL, records(pool))
    audit = {
        "rule_only_selection_readings": len(selected), "by_file": dict(by_file),
        "custom_readings": {"source_rows": len(read(CUSTOM_SOURCE)), "rows": len(custom),
                            "readings": sum(len(r["readings"]) for r in custom), **custom_counts},
        "additions": {"source_rows": len(read(EXTRA_SOURCE)), "rows": len(extra),
                      "readings": sum(len(r["readings"]) for r in extra), **extra_counts,
                      "surfaces_emptied_by_removal": sorted({s for s, _ in removed} & {r["surface"] for r in extra if not r["readings"]})},
        "training_pool": {"entries": len(pool), "with_alt_readings": sum(bool(e.alt_readings) for e in pool),
                          "priority_false": sum(not e.priority for e in pool)},
        "sha256": {p.name: digest(p) for p in (CUSTOM, EXTRA, TRAINING_POOL, CUSTOM_SOURCE, EXTRA_SOURCE, RULE_ONLY)},
    }
    (DATA / "dictionary-audit.json").write_text(json.dumps(audit, ensure_ascii=False, indent=2) + "\n")
    print(json.dumps(audit, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()

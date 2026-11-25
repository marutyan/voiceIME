"""同音のため選択用から外した読みを、選択専用の読みのファイルとして書き出す（変更(1)の辞書）。

元は第2回の pronunciations.jsonl（合成音声で発音させた読み）。val-customの分析（selection_cost.py）と同じく、
各表記の読みをすべて選択専用の読みへ足す。ただし通常の読みと同じ読み（長音・区切りの違いを除く）は、
整形モデルへ渡す一覧で読みが重複しないよう除く（選択の結果は変わらない）。
F3の辞書は頭字語の規則だけが根拠の読みを除いているため、F3版（評価に使う）はそれらの読みも除く。
第2回の辞書で分析の見積もりを再現する確認用に、除かない版も書く。
"""
from __future__ import annotations

import json
import re
from collections import Counter

from voiceime.formatter.glossary import normalize_kana

from f3_common import CUSTOM, CUSTOM_SOURCE, EXTRA, EXTRA_SOURCE, RULE_ONLY, ROUND2, merged_entries, read, write
from sel_common import DATA, HOMOPHONE, HOMOPHONE_R2


def rows(removed: set[tuple[str, str]], entries) -> tuple[list[dict], Counter]:
    """表記ごとに読みをまとめ、removedの(表記, 読み)と、辞書entriesの通常の読みと同じ読みを除く。"""
    canonical = {e.surface: {normalize_kana(r) for r in e.readings} for e in entries}
    readings: dict[str, dict[str, None]] = {}
    counts = Counter()
    for row in read(ROUND2 / "pronunciations.jsonl"):
        for reading in row["readings"]:
            if (row["surface"], reading) in removed:
                counts["removed_rule_only"] += 1
                continue
            if normalize_kana(reading) in canonical.get(row["surface"], set()):
                counts["same_as_regular_reading"] += 1
                continue
            if not re.fullmatch(r"[ァ-ヺー]+", normalize_kana(reading)):
                counts["not_katakana"] += 1
                continue
            readings.setdefault(row["surface"], {})[reading] = None
    out = [{"surface": s, "readings": list(r)} for s, r in readings.items() if r]
    counts["surfaces"] = len(out)
    counts["readings"] = sum(len(r["readings"]) for r in out)
    return out, counts


def main() -> None:
    """2つのファイルを書き、件数を data/homophone-build.json に残す。"""
    DATA.mkdir(parents=True, exist_ok=True)
    rule_only = {(x["surface"], x["reading"]) for x in json.loads(RULE_ONLY.read_text())}
    f3, f3_counts = rows(rule_only, merged_entries(set(), CUSTOM, EXTRA))
    r2, r2_counts = rows(set(), merged_entries(set(), CUSTOM_SOURCE, EXTRA_SOURCE))
    write(HOMOPHONE, f3)
    write(HOMOPHONE_R2, r2)
    summary = {"f3": dict(f3_counts), "r2": dict(r2_counts), "rule_only_pairs": len(rule_only)}
    (DATA / "homophone-build.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n")
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()

"""公開のカテゴリと分類を用い、新規語の範囲を元の抽出より狭くする。"""
from __future__ import annotations

import gzip
import json
import re
from pathlib import Path

from assemble import new_candidates, sources
from prepare import key
from teacher import write
from teacher_round2 import WORK, base_rows
from wiki_source_rules import NON_TECHNICAL_ANCESTRY, OUT_OF_SCOPE, TECH_CATEGORY

# 新語では作品・一般サービス・個人・組織の分類からの混入を避ける。
OUTSIDE = re.compile(
    "ニュースサイト|ニュースメディア|動画共有サイト|音楽配信サービス|インターネットテレビ|"
    "ゲームイベント|ゲーム大会|スポーツ大会|楽器|化学物質|音楽のジャンル|科学者|の文化|"
    "芸術文化|日本の賞|娯楽のウェブサイト|同素体|ウェブコミック|コンソーシアム|"
    "関連団体|音楽のウェブサイト|オンライン不動産データベース"
)
WIKI_FACTS = Path.home() / "voiceime-work-readings-wiki/facts-compact.jsonl.gz"


def categories_for(ids: set[str]) -> tuple[dict, dict]:
    """根拠の旧版IDと、記事カテゴリとその親を対応付ける。"""
    articles, parents = {}, {}
    with gzip.open(WIKI_FACTS, "rt") as facts:
        for row in map(json.loads, facts):
            if row.get("id") in ids:
                articles[row["id"]] = row["p"]
            if "c" in row:
                parents[row["c"]] = row["p"]
    return articles, parents


def evidence_id(row: dict) -> str:
    """Wikipediaの読みの根拠になった旧版IDを得る。"""
    match = re.search(r"oldid=(\d+)", row["evidence"])
    return match[1] if match else ""


def eligible(evidence: dict, articles: dict, parents: dict) -> str | None:
    """記事と直近の親カテゴリ、または技術資料の明示分類で判断する。"""
    if re.search(r"\b(?:foundation|consortium)\b", evidence["surface"], re.I):
        return None
    name = evidence["source"]
    if name == "Wikipedia-ja":
        immediate = articles.get(evidence_id(evidence), [])
        if any(OUT_OF_SCOPE.search(c) or OUTSIDE.search(c) for c in immediate):
            return None
        direct = [c for c in immediate if TECH_CATEGORY.search(c)]
        if direct:
            return direct[0]
        first = [p for c in immediate if c not in NON_TECHNICAL_ANCESTRY for p in parents.get(c, ())]
        return next((p for p in first if TECH_CATEGORY.search(p)
                     and not OUT_OF_SCOPE.search(p) and not OUTSIDE.search(p)), None)
    if name == "Wikidata":
        # 一般のウェブサービス分類だけでは、技術用語として範囲を確定しない。
        if not re.search(r"P31=(?:Q620615|Q7397)(?:[),]|$)", evidence["evidence"]):
            return evidence["evidence"].split("(", 1)[-1][:60]
        return None
    return name


def main() -> None:
    """資料の新規語を全件確認し、採用根拠を監査用に書き出す。"""
    source, _ = sources()
    candidates = new_candidates({key(r["surface"]) for r in base_rows()}, source)
    ids = {evidence_id(row) for values in candidates.values() for row in values
           if row["source"] == "Wikipedia-ja"}
    articles, parents = categories_for(ids)
    rows = []
    for surface, evidence in candidates.items():
        reason = next((item for r in evidence if (item := eligible(r, articles, parents))), None)
        rows.append({"key":surface,"accepted":bool(reason),"reason":reason})
    write(WORK / "domain-cpu.jsonl", rows)
    print(f"カテゴリ確認 {sum(r['accepted'] for r in rows)}/{len(rows)}、旧版ID {len(articles)}/{len(ids)}")


if __name__ == "__main__":
    main()

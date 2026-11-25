"""F3-customで共有する辞書・入力の置き場所と、上限48・20の用語選択を定める。

辞書は慣習読みの第2回で統合したものから、頭字語の規則だけが根拠の読み（選択用85件）を除いたものを使う。
用語の選択は第2回の評価（round2/audio_round2.py の selection の custom 条件）と同じ規則にする。
"""
from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

from voiceime.formatter.glossary import GlossaryIndex, load_glossary, load_term_list

HOME = Path.home()
F3 = HOME / "voiceime-work-f3custom"
DATA = F3 / "data"
ROUND2 = HOME / "voiceime-work-custom/round2"
FR3 = HOME / "voiceime-work-fr3/inputs"
NOVEL = FR3 / "test-novel-20261122"
# 第2回の評価と同じ基準辞書（v1・v2）と、test-novelの除外語、学習側の除外語（held-outとtest-novel）。
BASE_DICT = (NOVEL / "glossary-v1.jsonl", NOVEL / "glossary-v2.jsonl")
NOVEL_EXCLUDE = NOVEL / "exclude-v2-83.txt"
HELDOUT = HOME / "voiceime-work-asr/r3-twopass-20261122/terms/exclude-v2-plus-heldout.txt"
# 第2回の統合辞書（元）と、規則だけが根拠の読みを除いたF3の辞書。
RULE_ONLY = ROUND2 / "acronym-rule-only.json"
CUSTOM_SOURCE = ROUND2 / "glossary-custom-readings.jsonl"
EXTRA_SOURCE = ROUND2 / "glossary-v3-additions.jsonl"
CUSTOM = DATA / "glossary-custom-readings-f3.jsonl"
EXTRA = DATA / "glossary-v3-additions-f3.jsonl"
# 学習時に紛らわしい語を混ぜる元の用語集（FULL-scratchのtraining-glossaryに相当する、統合辞書版）。
TRAINING_POOL = DATA / "training-glossary-f3.jsonl"
CUSTOM_SETS = ("val-custom", "novel-custom", "add-custom")
TRAIN_SETS = ("train-custom", "add-train")


def read(path: Path) -> list[dict]:
    """JSONLを順序どおりに読む。"""
    with Path(path).open(encoding="utf-8") as source:
        return [json.loads(line) for line in source if line.strip()]


def write(path: Path, rows: list[dict]) -> None:
    """JSONLを1行1件で書く。"""
    with Path(path).open("w", encoding="utf-8") as sink:
        for row in rows:
            sink.write(json.dumps(row, ensure_ascii=False) + "\n")


def key(surface: str) -> str:
    """第2回と同じく、大小文字と全半角の違いを除いた表記の鍵（round2 prepare.key と同じ）。"""
    import unicodedata
    return unicodedata.normalize("NFKC", surface).casefold()


def merged_entries(excluded: set[str], custom: Path = CUSTOM, extra: Path = EXTRA) -> list:
    """基準辞書と新規表記を読み、既存語に慣習読みを選択専用で足す。新規表記は基準の語より後に選ぶ。"""
    entries = load_glossary(*BASE_DICT, extra, exclude_terms=excluded, alt_readings_path=custom)
    extra_surfaces = {r["surface"] for r in read(extra)}
    entries = [replace(e, priority=False) if e.surface in extra_surfaces else e for e in entries]
    protected = {key(s) for s in excluded}
    return [e for e in entries if key(e.surface) not in protected]


def excluded_terms(name: str) -> set[str]:
    """集合ごとの除外語。第2回の selection と同じく、valとval-customは除外しない。"""
    if name in {"novel-custom", "test-novel"}:
        return load_term_list(NOVEL_EXCLUDE)
    if name in (*TRAIN_SETS, "add-custom", "train"):
        return load_term_list(HELDOUT)
    return set()


def selection(name: str, custom: Path = CUSTOM, extra: Path = EXTRA) -> GlossaryIndex:
    """集合 name の用語選択の索引を作る。"""
    return GlossaryIndex(merged_entries(excluded_terms(name), custom, extra))


def records(entries) -> list[dict]:
    """整形モデルへ渡す一覧の形（第2回の custom 条件：基本の読みに慣習読みを続ける）。"""
    return [{"surface": e.surface, "readings": list(e.readings + e.alt_readings)} for e in entries]

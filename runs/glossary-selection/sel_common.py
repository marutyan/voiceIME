"""用語選択の規則を変えた評価で共有する、選び方の条件と置き場所を定める。

辞書はF3-customの評価と同じF3の辞書（f3_common）を使い、選び方だけを条件ごとに変える。
選び方そのものはリポジトリの voiceime.formatter.glossary（GlossaryIndex の引数と、追加読みファイルの複数指定）で切り替える。
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from voiceime.formatter.glossary import DEFAULT_MIN_SCORE, GlossaryIndex

from f3_common import CUSTOM, EXTRA, HOME, merged_entries, excluded_terms

SEL = HOME / "voiceime-work-select"
DATA = SEL / "data"
# 同音のため選択用から外した読みを、規則だけが根拠の読みを除いて選択専用の読みとして戻すファイル（build_homophone.py が作る）。
HOMOPHONE = DATA / "glossary-homophone-readings-f3.jsonl"
# 分析の見積もりを再現する確認用。第2回の辞書に合わせ、規則だけが根拠の読みも除かない。
HOMOPHONE_R2 = DATA / "glossary-homophone-readings-r2.jsonl"
# (1g)：(1) の読みのうち、一般語とだけ同音の読み（別の用語と同音の読みと崩れた読みを除く。homophone_kinds.py が作る）。
HOMOPHONE_COMMON = DATA / "glossary-homophone-readings-f3-common.jsonl"
SPLITS = ("val", "test-novel", "val-custom", "novel-custom", "add-custom")
CUSTOM_SETS = ("val-custom", "novel-custom", "add-custom")
# 上限48は採用中のエンジンの既定値と同じ。
CAP = 48
# 選び方を決める判断に使ってよい集合。test-novelとnovel-customは評価専用。
DECISION_SETS = ("val", "val-custom", "add-custom")


@dataclass(frozen=True)
class Rule:
    """選び方の条件。(1) 戻す同音の読みのファイル（Noneなら戻さない）、(2) 選択専用の読みもあいまい照合、(3) しきい値。"""

    homophone_readings: Path | None
    fuzzy_alt_readings: bool
    min_score: float


# 比べる条件。キーは出力の置き場所の名前にも使う。g は (1) の読みを一般語とだけ同音のものに絞った条件（1g）。
RULES = {
    "current": Rule(None, False, DEFAULT_MIN_SCORE),
    "h": Rule(HOMOPHONE, False, DEFAULT_MIN_SCORE),
    "hf": Rule(HOMOPHONE, True, DEFAULT_MIN_SCORE),
    "hft": Rule(HOMOPHONE, True, 70.0),
    "g": Rule(HOMOPHONE_COMMON, False, DEFAULT_MIN_SCORE),
    "gf": Rule(HOMOPHONE_COMMON, True, DEFAULT_MIN_SCORE),
}
LABELS = {"current": "現行", "h": "(1)", "hf": "(1)+(2)", "hft": "(1)+(2)+(3)", "g": "(1g)", "gf": "(1g)+(2)"}


def selection(name: str, rule: Rule, custom: Path = CUSTOM, extra: Path = EXTRA,
              homophone: Path | None = None) -> GlossaryIndex:
    """集合 name の索引を条件 rule で作る。既定はF3の辞書。homophone を渡すと (1) の読みのファイルを差し替える。"""
    alt = [custom, homophone or rule.homophone_readings] if rule.homophone_readings else [custom]
    entries = merged_entries(excluded_terms(name), alt, extra)
    return GlossaryIndex(entries, fuzzy_alt_readings=rule.fuzzy_alt_readings, min_score=rule.min_score)

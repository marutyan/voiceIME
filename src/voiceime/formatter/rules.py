"""LLMを使わない比較用の系：フィラーの正規表現での除去と、読みの曖昧一致による用語の置換だけを行う。

LLMの系と出力を比べ、言い直しや句読点、文の整形のようにLLMが本当に必要な誤りを切り分けるために使う。
フィラーの一覧は整形の系の部品であり、評価のフィラーの一覧（`src/voiceime/eval/`）とは別に持つ。
評価の一覧を系に使うと、系を評価の定義へ合わせ込むことになるため。
"""

from __future__ import annotations

import re
from typing import Sequence

from rapidfuzz import fuzz

from voiceime.formatter.glossary import SHORT_KEY_LENGTH, GlossaryEntry, to_katakana

# 出現位置によらずフィラーとみなす語。長いものから順に照合するよう並べる。
STRONG_FILLERS = ("えーっと", "えーと", "ええと", "えっと", "えー", "あのー", "そのー", "うーん", "んー", "あー", "まあ")
# 指示語や連体詞と区別できないため、直後に読点があるときだけフィラーとみなす語。
WEAK_FILLERS = ("あの", "その", "なんか", "ええ", "ま")

# フィラーと直後の読点を取り除く正規表現。
FILLER_PATTERN = re.compile(
    "(?:" + "|".join(STRONG_FILLERS) + ")[、,]?\\s*|(?:" + "|".join(WEAK_FILLERS) + ")[、,]\\s*"
)
# 文末とみなす記号。無ければ句点を足す。
SENTENCE_END = ("。", "？", "?", "！", "!")
# 用語の置換で、読みとの部分一致の類似度（0〜100）の下限。誤置換を避けるため絞り込みより厳しくする。
REPLACE_MIN_SCORE = 85.0


def remove_fillers(text: str) -> str:
    """フィラーを取り除く。"""
    return FILLER_PATTERN.sub("", text)


def replace_terms(text: str, glossary: Sequence[GlossaryEntry]) -> str:
    """各用語の読みに近い部分を探し、表記で置き換える。長い読みから順に置換して部分的な重なりを避ける。"""
    pairs = sorted(((r, e.surface) for e in glossary for r in e.readings), key=lambda p: -len(p[0]))
    for reading, surface in pairs:
        key = to_katakana(reading)
        # 置換位置を元の文の位置と対応させるため、文字数を変えないカタカナ化だけを行った文で探す。
        # 置換した語の後ろから探し直し、表記が読みと同じ語でも同じ箇所を繰り返し置換しないようにする。
        offset = 0
        while offset < len(text):
            kana_text = to_katakana(text[offset:])
            if len(key) <= SHORT_KEY_LENGTH:
                start = kana_text.find(key)
                if start < 0:
                    break
                end = start + len(key)
            elif len(kana_text) < len(key):
                # 残りの文が読みより短いと、照合の向きが入れ替わり位置を正しく取れないため打ち切る。
                break
            else:
                found = fuzz.partial_ratio_alignment(key, kana_text, score_cutoff=REPLACE_MIN_SCORE)
                if found is None:
                    break
                start, end = found.dest_start, found.dest_end
            text = text[: offset + start] + surface + text[offset + end :]
            offset += start + len(surface)
    return text


def format_with_rules(asr_text: str, glossary: Sequence[GlossaryEntry]) -> str:
    """フィラー除去、用語の置換、文末の句点の付与を順に行う。"""
    text = replace_terms(remove_fillers(asr_text).strip(), glossary)
    if text and not text.endswith(SENTENCE_END):
        text += "。"
    return text

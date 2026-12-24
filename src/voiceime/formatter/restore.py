"""整形の出力で使われなかった用語を、渡した用語一覧の表記へ戻す。

整形LLMは、学習で見たことのない用語を一覧から写さず、カタカナの読みのまま出すことがある
（`docs/results.csv`の`2026-11-23-restore-readings`）。一覧にある語に限って読みを表記へ戻し、取りこぼしを減らす。
一覧にも認識文にも無い英字の語を書くこともあるため、認識文の読みを根拠に一覧の表記へ直す処理と、
読みから離れた語を認識文のカタカナへ戻す処理も置く。
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Sequence
from difflib import SequenceMatcher

from rapidfuzz.distance import Levenshtein

from voiceime.formatter.glossary import GlossaryEntry, _kana_to_romaji, normalize_kana, normalize_latin

# 戻す対象にする読みの最小の文字数。短い読み（「バッチ」「データ」など）は普通の語として
# 文に現れるため対象外にする。valで5文字以下を含めるとCERが悪化し、6文字以上では悪化しなかった。
MIN_RESTORE_READING_LENGTH = 6


def restore_listed_readings(text: str, entries: Sequence[GlossaryEntry]) -> str:
    """一覧の語のうち、表記が文に無く読みが文にあるものを、表記へ置き換えた文を返す。"""
    replacements: list[tuple[str, str]] = []
    for entry in entries:
        if entry.surface in text:
            continue
        for reading in entry.readings:
            if len(reading) >= MIN_RESTORE_READING_LENGTH and reading in text:
                replacements.append((reading, entry.surface))
    # 長い読みから置き換え、短い読みが長い読みの一部を先に書き換えないようにする。
    for reading, surface in sorted(replacements, key=lambda pair: len(pair[0]), reverse=True):
        text = text.replace(reading, surface)
    return text


# 認識文と整形文を、英数字の語、カタカナの語、その他の1文字に分ける。文字単位の対応づけでは、
# 無関係な語どうしが共通の1文字で細切れに対応してしまうため、語のまとまりを保つ。
_TOKEN_PATTERN = re.compile(r"[A-Za-z0-9]+|[ァ-ヺー]+|.", re.DOTALL)
# 直す対象になりうる語。数字で始まる語は量や版の番号が多いので含めない。
_KATAKANA_WORD = re.compile(r"[ァ-ヺー]+")
_LATIN_WORD = re.compile(r"[A-Za-z][A-Za-z0-9]*")
# 認識文に表記がある語でも、これより短いカタカナの語は戻さない。用語のヒントを渡した2回目の認識は
# 「バッチ」「パース」のような普通の語まで英字で書くことがあり、整形がカタカナへ直した方が正しい場合があるため。
MIN_RECOGNIZED_READING_LENGTH = 4
# 英字の語の根拠にする読みの、長音を除いた最小の文字数。1文字では語を特定できない。
MIN_SOURCE_READING_LENGTH = 2
# 対応する部分の両端から外す、整形が足し引きする句読点と空白。
_EDGE_PUNCTUATION = " 　、。，．,.?!？！"


def _aligned_source(tokens: list[str], index: int, asr_text: str) -> str:
    """整形文の1語だけに置き換わった認識文の部分を返す。前後の語と一緒に変わった場合は空にする。"""
    source_tokens = _TOKEN_PATTERN.findall(asr_text)
    matcher = SequenceMatcher(None, source_tokens, tokens, autojunk=False)
    for tag, source_start, source_end, start, end in matcher.get_opcodes():
        if tag == "replace" and start <= index < end:
            if "".join(tokens[start:end]).strip(_EDGE_PUNCTUATION) == tokens[index]:
                return "".join(source_tokens[source_start:source_end]).strip(_EDGE_PUNCTUATION)
    return ""


def _has_exact_reading(entry: GlossaryEntry, text: str) -> bool:
    """文の全体が、長音と中黒の揺れを除いて用語の読みのどれかと一致するかを返す。"""
    return any(normalize_kana(reading) == normalize_kana(text) for reading in entry.readings)


def _is_written_in(surface: str, asr_texts: Sequence[str]) -> bool:
    """用語の表記が、長い英字の語の一部ではない形で認識文のどれかにあるかを返す。"""
    # 個数は「3Task」のように空白なしで前に付くので、前の数字は許す。
    pattern = re.compile(rf"(?<![A-Za-z]){re.escape(surface)}(?![A-Za-z0-9])")
    return any(pattern.search(asr_text) for asr_text in asr_texts)


def restore_recognized_terms(
    text: str, entries: Sequence[GlossaryEntry], asr_texts: Sequence[str]
) -> str:
    """認識文に根拠がある一覧の語を、整形が別の語や読みで書いた箇所へ戻した文を返す。

    対象は、どの認識文にも無い英字の語（対応する認識文が一覧の1語の読みと一致する場合）と、
    カタカナの読みのまま残った語（その語の表記が認識文にある場合）だけとする。
    英字の語を一律に疑うと、認識文のカタカナを正しく英字へ直した語まで壊すため、読みの一致を条件にする。
    """
    tokens = _TOKEN_PATTERN.findall(text)
    recognized = normalize_latin(" ".join(asr_texts))
    # 整形が一覧から選んで書いた語（複数語の用語はその一部）は、認識文に無くても疑わない。
    listed_words = {word for entry in entries for word in _TOKEN_PATTERN.findall(entry.surface)}
    written = [entry for entry in entries if entry.surface not in text and _is_written_in(entry.surface, asr_texts)]
    for index, token in enumerate(tokens):
        if _KATAKANA_WORD.fullmatch(token) and len(token) >= MIN_RECOGNIZED_READING_LENGTH:
            matched = {entry.surface for entry in written if _has_exact_reading(entry, token)}
        elif _LATIN_WORD.fullmatch(token) and token not in listed_words and normalize_latin(token) not in recognized:
            sources = {_aligned_source(tokens, index, asr_text) for asr_text in asr_texts}
            matched = {
                entry.surface for entry in entries for source in sources
                if len(normalize_kana(source)) >= MIN_SOURCE_READING_LENGTH and _has_exact_reading(entry, source)
            }
        else:
            continue
        # 同じ読みの語が複数あると、どれを話したか決められないので変えない。
        if len(matched) == 1:
            tokens[index] = matched.pop()
    return "".join(tokens)


# 整形文の英字の語句。`Toggl Track`や`decode_token`のように、空白や記号でつながった語は一つにまとめて扱う。
_LATIN_PHRASE = re.compile(r"[A-Za-z][A-Za-z0-9]*(?:[ _\-./][A-Za-z0-9]+)*")
# 英字の語句を認識文のカタカナへ戻す、子音の並びの近さの上限（0〜1、1で一致）。0.6では「ハーネス→Harris」を戻せず、
# 0.76以上では「ナレッジ→knowledge」のような正しい語まで戻す（英語とカタカナの対170組と訂正で決定、2026-12-24）。
MIN_SOUND_SIMILARITY = 0.7
# 英語のつづりとカタカナの読みで、同じ音に当たる子音のつづり。長いつづりから順に置き換える。
_SOUND_SPELLINGS = (
    ("stion", "stn"), ("tion", "sn"), ("sion", "sn"), ("ture", "ta"), ("igh", "i"), ("tch", "t"), ("dge", "je"),
    ("alk", "ak"), ("wh", "w"), ("ph", "f"), ("sh", "s"), ("ch", "t"), ("ck", "k"), ("qu", "k"),
    ("x", "ks"), ("ce", "se"), ("ci", "si"), ("cy", "si"), ("ge", "je"), ("ts", "t"),
)
# 語によって読みが分かれるつづりと、当てはまりうる音（cache、branch、GitHubなど）。どれか1つでも近ければ近いとみなす。
_AMBIGUOUS_SPELLINGS = (("ch", ("t", "k", "s")), ("th", ("s", "t", "th")))
# 日本語の読みでは区別しにくい子音を、一つの文字にまとめる対応。
_MERGED_CONSONANTS = str.maketrans("cqlvfzjdgm", "kkrbhsstkn")


def _consonant_skeletons(text: str) -> set[str]:
    """英字のつづりとカタカナの読みを同じ基準で比べるため、母音を除いた子音の並びへ直す。読みが分かれるつづりは全通りを返す。"""
    text = unicodedata.normalize("NFKC", text).lower()
    if _KATAKANA_WORD.search(text):
        spellings = {_KATAKANA_WORD.sub(lambda match: _kana_to_romaji(match[0]), text)}
    else:
        spellings = {text}
        for spelling, sounds in _AMBIGUOUS_SPELLINGS:
            spellings = {item.replace(spelling, sound) for item in spellings for sound in sounds}
    skeletons = set()
    for item in spellings:
        for spelling, sound in _SOUND_SPELLINGS:
            item = item.replace(spelling, sound)
        # 母音の後のrは、カタカナでは長音になる（Serverのrはどちらも読まない）。
        item = re.sub(r"(?<=[aeiou])r(?![aeiouy])", "", item)
        consonants = re.sub(r"[^a-z]|[aeiouyw]", "", item.translate(_MERGED_CONSONANTS))
        skeletons.add(re.sub(r"(.)\1+", r"\1", consonants))
    return skeletons


def _sound_similarity(left: str, right: str) -> float:
    """2つの語句の子音の並びの近さを、0〜1で返す。"""
    return max(
        Levenshtein.normalized_similarity(left_sound, right_sound)
        for left_sound in _consonant_skeletons(left)
        for right_sound in _consonant_skeletons(right)
    )


def revert_unheard_latin(
    text: str, entries: Sequence[GlossaryEntry], combined_text: str, asr_texts: Sequence[str]
) -> str:
    """採否後の認識文ではカタカナ1語なのに、整形が音の離れた英字の語句へ変えた箇所を、カタカナへ戻した文を返す。

    整形は知らない語を、つづりの似た別の英語で書くことがある（ハーネス → Harris）。認識文にも一覧にも無い語を
    すべて戻すと、正しく英字へ直した語（リードミー → read me）まで失うため、子音の並びが近い語は残す。
    前後の語とまとめて変わった箇所は、戻す範囲を決められないので変えない。
    """
    recognized = normalize_latin(" ".join(asr_texts))
    listed_words = {normalize_latin(word) for entry in entries for word in _TOKEN_PATTERN.findall(entry.surface)}

    def is_unheard(phrase: str) -> bool:
        """認識文にも一覧にも根拠が無く、認識文と音を比べられる英字の語句かを返す。"""
        if normalize_latin(phrase) in recognized:
            return False
        words = re.findall(r"[A-Za-z0-9]+", phrase)
        # 略語と数字はアルファベットや数の名前で読むので、子音では比べられない。1文字の語も比べる材料が足りない。
        if any(word.isupper() or not word.isalpha() for word in words):
            return False
        # 一覧の語を含む語句は、残りの語が無くても正しいことが多い（GitHub Actionsなど）。
        return not any(normalize_latin(word) in listed_words for word in words)

    # 語句を1つの要素にして対応づける。数字や英字に続く部分は、語の途中から切り出さない。
    pattern = re.compile(rf"(?<![A-Za-z0-9]){_LATIN_PHRASE.pattern}|{_TOKEN_PATTERN.pattern}", re.DOTALL)
    tokens = pattern.findall(text)
    for index, token in enumerate(tokens):
        if not _LATIN_PHRASE.fullmatch(token) or not is_unheard(token):
            continue
        source = _aligned_source(tokens, index, combined_text)
        if not _KATAKANA_WORD.fullmatch(source):
            continue
        # 採否後の文が聞き違えていることもあるので、どれか1つの認識文と音が近ければ残す。
        heard = {source, *(_aligned_source(tokens, index, asr_text) for asr_text in asr_texts)}
        if max(_sound_similarity(token, item) for item in heard) < MIN_SOUND_SIMILARITY:
            tokens[index] = source
    return "".join(tokens)

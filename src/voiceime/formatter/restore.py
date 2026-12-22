"""整形の出力で使われなかった用語を、渡した用語一覧の表記へ戻す。

整形LLMは、学習で見たことのない用語を一覧から写さず、カタカナの読みのまま出すことがある
（`docs/results.csv`の`2026-11-23-restore-readings`）。一覧にある語に限って読みを表記へ戻し、取りこぼしを減らす。
一覧にも認識文にも無い英字の語を書くこともあるため、認識文の読みを根拠に一覧の表記へ直す処理も置く。
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from difflib import SequenceMatcher

from voiceime.formatter.glossary import GlossaryEntry, normalize_kana, normalize_latin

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

"""ASRの出力のうち漢字を含む語を読み（カタカナ）に直し、辞書の候補選びで照合できるようにする。

ASRが用語を漢字で書く（ヨロ→「夜」、パイトーチ→「バイト落ち」）と、読みと英字で照合する辞書の候補に入らない。
macOS標準の`CFStringTokenizer`（日本語の単語区切りとローマ字の読み）を、Python標準の`ctypes`から呼んで読みを得る。
新しい外部依存は足さない。macOS以外や読みを取れない場合は、元の文をそのまま返す。
"""

from __future__ import annotations

import ctypes
import ctypes.util
import re
import threading
from typing import Literal

# 読みへの直し方。kanjiは漢字を含む語だけを直す（案A）。kanji_hiraはそれに続く短いひらがなの語もカタカナにして、
# 「大の」→ダイノのように漢字とひらがなにまたがる読みを1つのカタカナの区切りにする（案B）。
KanjiReadingMode = Literal["none", "kanji", "kanji_hira"]
KANJI_READING_MODES: tuple[KanjiReadingMode, ...] = ("none", "kanji", "kanji_hira")
# 案Bで漢字の語に続けてカタカナにする、ひらがなだけの語の最大の長さ。助詞と短い送り仮名に限る。
TRAILING_HIRAGANA_MAX_LENGTH = 2

_KANJI = re.compile(r"[㐀-䶿一-鿿豈-﫿々〆]")
_HIRAGANA_ONLY = re.compile(r"[ぁ-ゖー]+")
# CFStringTokenizerの定数（CFStringTokenizer.h）。
_UNIT_WORD_BOUNDARY = 4
_ATTRIBUTE_LATIN_TRANSCRIPTION = 1 << 16


class _CFRange(ctypes.Structure):
    """CoreFoundationの範囲（位置と長さ、UTF-16の単位）。"""

    _fields_ = [("location", ctypes.c_long), ("length", ctypes.c_long)]


class _CoreFoundation:
    """CoreFoundationの関数を一度だけ読み込み、型を宣言して保持する。読み込めない環境では`available`が偽になる。"""

    def __init__(self) -> None:
        path = ctypes.util.find_library("CoreFoundation")
        self.available = path is not None
        if not self.available:
            return
        cf = ctypes.CDLL(path)
        pointer = ctypes.c_void_p
        signatures = {
            "CFStringCreateWithCharacters": (pointer, [pointer, pointer, ctypes.c_long]),
            "CFLocaleCreate": (pointer, [pointer, pointer]),
            "CFStringTokenizerCreate": (pointer, [pointer, pointer, _CFRange, ctypes.c_ulong, pointer]),
            "CFStringTokenizerAdvanceToNextToken": (ctypes.c_ulong, [pointer]),
            "CFStringTokenizerGetCurrentTokenRange": (_CFRange, [pointer]),
            "CFStringTokenizerCopyCurrentTokenAttribute": (pointer, [pointer, ctypes.c_ulong]),
            "CFStringCreateMutableCopy": (pointer, [pointer, ctypes.c_long, pointer]),
            "CFStringTransform": (ctypes.c_bool, [pointer, pointer, pointer, ctypes.c_bool]),
            "CFStringGetLength": (ctypes.c_long, [pointer]),
            "CFStringGetCharacters": (None, [pointer, _CFRange, pointer]),
            "CFRelease": (None, [pointer]),
        }
        for name, (restype, argtypes) in signatures.items():
            function = getattr(cf, name)
            function.restype = restype
            function.argtypes = argtypes
        self.cf = cf
        self.latin_to_katakana = ctypes.c_void_p.in_dll(cf, "kCFStringTransformLatinKatakana")
        self.japanese = cf.CFLocaleCreate(None, self.string("ja"))

    def string(self, text: str) -> int:
        """Pythonの文字列からCFStringを作る。呼び出し側がCFReleaseする。"""
        data = text.encode("utf-16-le")
        buffer = ctypes.create_string_buffer(data)
        return self.cf.CFStringCreateWithCharacters(None, buffer, len(data) // 2)

    def to_python(self, reference: int) -> str:
        """CFStringをPythonの文字列へ写す。"""
        length = self.cf.CFStringGetLength(reference)
        buffer = ctypes.create_string_buffer(length * 2)
        self.cf.CFStringGetCharacters(reference, _CFRange(0, length), buffer)
        return buffer.raw.decode("utf-16-le")


_core_foundation: _CoreFoundation | None = None
# 初回の読み込みと、トークナイザの呼び出しを1件ずつにするためのロック（CoreFoundationの物は共有しない）。
_lock = threading.Lock()


def _tokens(text: str) -> list[tuple[str, str | None]]:
    """文を単語に区切り、各語と、漢字を含む語にだけその読み（カタカナ）を付けて返す。"""
    global _core_foundation
    with _lock:
        if _core_foundation is None:
            _core_foundation = _CoreFoundation()
        core = _core_foundation
        if not core.available:
            return [(text, None)]
        cf = core.cf
        units = text.encode("utf-16-le")
        source = core.string(text)
        tokenizer = cf.CFStringTokenizerCreate(
            None, source, _CFRange(0, len(units) // 2), _UNIT_WORD_BOUNDARY, core.japanese
        )
        tokens: list[tuple[str, str | None]] = []
        covered = 0
        try:
            while cf.CFStringTokenizerAdvanceToNextToken(tokenizer):
                token_range = cf.CFStringTokenizerGetCurrentTokenRange(tokenizer)
                # 区切りの間にある空白や記号も落とさないよう、前の語の終わりから続けて写す。
                if token_range.location > covered:
                    tokens.append((units[covered * 2 : token_range.location * 2].decode("utf-16-le"), None))
                end = token_range.location + token_range.length
                token = units[token_range.location * 2 : end * 2].decode("utf-16-le")
                covered = end
                reading = None
                if _KANJI.search(token):
                    latin = cf.CFStringTokenizerCopyCurrentTokenAttribute(tokenizer, _ATTRIBUTE_LATIN_TRANSCRIPTION)
                    if latin:
                        mutable = cf.CFStringCreateMutableCopy(None, 0, latin)
                        cf.CFStringTransform(mutable, None, core.latin_to_katakana, False)
                        reading = core.to_python(mutable)
                        cf.CFRelease(mutable)
                        cf.CFRelease(latin)
                tokens.append((token, reading))
            if covered < len(units) // 2:
                tokens.append((units[covered * 2 :].decode("utf-16-le"), None))
        finally:
            cf.CFRelease(tokenizer)
            cf.CFRelease(source)
        return tokens


def _hiragana_to_katakana(text: str) -> str:
    """ひらがなをカタカナへ1文字ずつ置き換える。"""
    return "".join(chr(ord(character) + 0x60) if "ぁ" <= character <= "ゖ" else character for character in text)


def kanji_reading_text(text: str, mode: KanjiReadingMode) -> str | None:
    """漢字を含む語を読みに直した文を返す。直す語が無い、または読みを取れない場合は`None`。

    `kanji_hira`では、読みに直した語のすぐ後ろに続くひらがなだけの短い語（2文字以下）もカタカナにする。
    """
    if mode == "none" or not _KANJI.search(text):
        return None
    tokens = _tokens(text)
    if not any(reading for _, reading in tokens):
        return None
    pieces: list[str] = []
    previous_converted = False
    for token, reading in tokens:
        if reading:
            pieces.append(reading)
            previous_converted = True
            continue
        if (
            mode == "kanji_hira"
            and previous_converted
            and len(token) <= TRAILING_HIRAGANA_MAX_LENGTH
            and _HIRAGANA_ONLY.fullmatch(token)
        ):
            pieces.append(_hiragana_to_katakana(token))
        else:
            pieces.append(token)
        previous_converted = False
    return "".join(pieces)


def with_kanji_readings(selection_text: str, mode: KanjiReadingMode) -> str:
    """候補選びに使う文の後ろに、読みに直した文を改行で足して返す。整形モデルに渡す文には使わない。"""
    converted = kanji_reading_text(selection_text, mode)
    return selection_text if converted is None else f"{selection_text}\n{converted}"

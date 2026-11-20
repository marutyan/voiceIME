"""整形モデルの出力が貼り付けに適した形かを判定する。"""

from __future__ import annotations

import re
import unicodedata

# 整形文の前に説明ラベルが付いた失敗を検出する。
_PREFACE_PATTERN = re.compile(
    r"^(?:整形結果|整形後(?:の文)?|回答|出力|結果)\s*[:：]"
    r"|^(?:here(?:'s| is)\s+)?(?:the\s+)?(?:formatted\s+(?:text|result)|result)\s*:",
    re.IGNORECASE,
)


def _normalized_length(text: str) -> int:
    """全角・互換文字をNFKCで揃え、空白を除いた文字数を返す。"""
    normalized = unicodedata.normalize("NFKC", text)
    return sum(not character.isspace() for character in normalized)


def is_valid_output(raw_text: str, formatted_text: str) -> bool:
    """整形後の長さと前置き・コードフェンスを確認する。

    検査を通った文だけを貼り付け候補として扱う。
    """
    candidate = formatted_text.lstrip()
    if candidate.startswith(("```", "~~~")) or _PREFACE_PATTERN.match(candidate):
        return False

    raw_length = _normalized_length(raw_text)
    formatted_length = _normalized_length(formatted_text)
    return not (formatted_length < raw_length * 0.15 or formatted_length > raw_length * 1.8 + 32)

"""直前の出力の訂正（Quick Fix）で使う、辞書の候補作り、記録の組み立て、ファイルへの書き出しを行う。

命令の受け付けと状態の管理は`voiceime.engine`が行い、ここには入出力を引数で受け取る小さな関数だけを置く。
"""

from __future__ import annotations

import json
import os
import re
import wave
from datetime import datetime
from difflib import SequenceMatcher
from pathlib import Path
from typing import Iterable, Sequence

# 辞書の読みとして受け付ける文字。辞書の追加読みの検査（`load_glossary`）と同じ範囲にそろえる。
KATAKANA_READING_PATTERN = re.compile(r"[ァ-ヺー]+")
# 英字の語の一部とみなす文字。語の途中だけが直された場合に、候補の表記を語全体へ広げるために使う。
_LATIN_WORD_CHARACTER = re.compile(r"[A-Za-z0-9._+-]")
# 表記に英字が含まれるかの判定。英字を含む直しだけを辞書の候補にする。
_ASCII_LETTER = re.compile(r"[A-Za-z]")
# 保存する音声の形式。アプリが書き出す区間WAV（16kHz、モノラル、16bit）と同じにする。
CORRECTION_AUDIO_RATE = 16000
CORRECTION_AUDIO_CHANNELS = 1
CORRECTION_AUDIO_SAMPLE_WIDTH = 2
# 訂正の記録、音声、本人用の辞書の`data/user/`内での名前。
CORRECTIONS_FILE_NAME = "corrections.jsonl"
CORRECTIONS_AUDIO_DIR_NAME = "corrections_audio"
# Quick Fixでの訂正有無に関係なく、resultを返した発話の音声を置くディレクトリ。
UTTERANCES_AUDIO_DIR_NAME = "utterances_audio"
USER_GLOSSARY_FILE_NAME = "glossary.jsonl"
# 音声のファイル名に使えない文字。session_idに`/`などが入っても保存先の外へ書かないようにする。
_UNSAFE_FILE_NAME_CHARACTER = re.compile(r"[^A-Za-z0-9._-]")


def is_katakana_reading(reading: object) -> bool:
    """辞書の読みとして受け付けるカタカナ（`ァ`〜`ヺ`と`ー`）だけの空でない文字列かを返す。"""
    return isinstance(reading, str) and KATAKANA_READING_PATTERN.fullmatch(reading) is not None


def _expand_latin_word(text: str, start: int, end: int) -> tuple[int, int]:
    """`text[start:end]`の前後に続く英字の語の文字まで範囲を広げる。"""
    while start > 0 and _LATIN_WORD_CHARACTER.fullmatch(text[start - 1]):
        start -= 1
    while end < len(text) and _LATIN_WORD_CHARACTER.fullmatch(text[end]):
        end += 1
    return start, end


def suggest_glossary_additions(
    before: str, after: str, known_surfaces: Iterable[str]
) -> list[dict]:
    """直す前と後の文を文字単位で比べ、英字を含む直しを辞書に足す語の候補として返す。

    置き換え・挿入の箇所ごとに、前後に続く英字の語の文字まで広げた直した後の部分を表記にする。
    読みは、直す前の対応する部分がカタカナだけならそれを1つ入れ、そうでなければ空にする。
    `known_surfaces`は今読み込んでいる辞書の表記で、`in_glossary`の判定に使う。
    """
    known = set(known_surfaces)
    suggestions: list[dict] = []
    seen: set[str] = set()
    matcher = SequenceMatcher(None, before, after, autojunk=False)
    for tag, before_start, before_end, after_start, after_end in matcher.get_opcodes():
        if tag not in {"replace", "insert"}:
            continue
        # 直した後で語の途中だけが変わった（Qwem→Qwen）場合も、語全体を表記にする。
        # 前後の一致部分は両方の文で同じ文字なので、直す前の範囲も同じ規則で広げる。
        after_start, after_end = _expand_latin_word(after, after_start, after_end)
        before_start, before_end = _expand_latin_word(before, before_start, before_end)
        surface = after[after_start:after_end].strip()
        if not _ASCII_LETTER.search(surface) or surface in seen:
            continue
        seen.add(surface)
        original = before[before_start:before_end].strip()
        suggestions.append(
            {
                "surface": surface,
                "readings": [original] if is_katakana_reading(original) else [],
                "in_glossary": surface in known,
            }
        )
    return suggestions


def parse_glossary_additions(value: object) -> list[dict]:
    """`correction_commit`の`glossary_additions`を検査し、`{"surface", "readings"}`の一覧に整えて返す。

    表記が空、読みがカタカナでないなど、辞書に書けない値があれば理由を日本語で書いたValueErrorを出す。
    """
    if not isinstance(value, list):
        raise ValueError("glossary_additionsは配列で指定する")
    additions: list[dict] = []
    for item in value:
        if not isinstance(item, dict):
            raise ValueError("glossary_additionsの各項目はsurfaceとreadingsを持つobjectで指定する")
        surface = item.get("surface")
        readings = item.get("readings")
        if not isinstance(surface, str) or not surface.strip():
            raise ValueError("glossary_additionsのsurfaceが空")
        if not isinstance(readings, list):
            raise ValueError(f"glossary_additionsのreadingsは配列で指定する: {surface}")
        for reading in readings:
            if not is_katakana_reading(reading):
                raise ValueError(f"読みはカタカナだけで書く: {surface} の {reading!r}")
        additions.append({"surface": surface.strip(), "readings": list(readings)})
    return additions


def correction_audio_name(timestamp: datetime, session_id: str) -> str:
    """保存する音声のファイル名（`<YYYYmmddTHHMMSS>-<session_id>.wav`）を返す。

    session_idのうちファイル名に使えない文字は`_`に置き換え、保存先のディレクトリの外へ書かないようにする。
    """
    safe_session_id = _UNSAFE_FILE_NAME_CHARACTER.sub("_", session_id)
    return f"{timestamp.strftime('%Y%m%dT%H%M%S')}-{safe_session_id}.wav"


def build_correction_record(
    *,
    timestamp: datetime,
    session_id: str,
    audio_path: str | None,
    asr_primary: str,
    asr_primary_first_pass: str,
    asr_aux: str | None,
    candidates: Sequence[str],
    screen_text: str,
    model_output: str,
    user_corrected: str,
    format_ok: bool,
    added_to_glossary: Sequence[dict],
    app_name: str | None,
    formatter: str,
    glossary_files: Sequence[str | Path],
    replacement: dict | None = None,
) -> dict:
    """`corrections.jsonl`の1行を、通信形式の文書（`docs/engine-protocol.md`）に書いた項目の順で組み立てる。"""
    return {
        "timestamp": timestamp.isoformat(timespec="seconds"),
        "session_id": session_id,
        "audio_path": audio_path,
        "asr_primary": asr_primary,
        "asr_primary_first_pass": asr_primary_first_pass,
        "asr_aux": asr_aux,
        "candidates": list(candidates),
        "screen_text": screen_text,
        "model_output": model_output,
        "user_corrected": user_corrected,
        "format_ok": format_ok,
        "added_to_glossary": [dict(item) for item in added_to_glossary],
        "app_name": app_name,
        "formatter": formatter,
        "glossary_files": [str(path) for path in glossary_files],
        # アプリが元の欄を置き換えた結果と、その時の宛先・前面アプリ・欄の状態。置き換えられない原因の切り分けに使う。
        "replacement": dict(replacement) if replacement is not None else None,
    }


def append_private_jsonl(path: Path, rows: Iterable[dict]) -> None:
    """JSONの行を、本人だけが読み書きできる`0600`のままファイルへ追記する。ファイルが無ければ作る。

    履歴、訂正の記録、本人用の辞書で同じ書き方を使う。呼び出し側がロックで直列化する。
    """
    data = "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows).encode("utf-8")
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    try:
        os.fchmod(descriptor, 0o600)
        remaining = memoryview(data)
        while remaining:
            written = os.write(descriptor, remaining)
            remaining = remaining[written:]
    finally:
        os.close(descriptor)


def prepare_private_dir(path: Path) -> None:
    """保存先のディレクトリを作り、本人だけが開ける`0700`にそろえる。"""
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(path, 0o700)


def concatenate_wavs(wav_paths: Sequence[Path], output_path: Path) -> None:
    """区間WAVを渡された順に1本へつなぎ、`0600`で書き出す。

    どれかが無い、または16kHz・モノラル・16bitでない場合は、何も書かずにOSErrorかValueErrorを出す。
    """
    if not wav_paths:
        raise ValueError("つなぐ区間WAVが無い")
    frames: list[bytes] = []
    for wav_path in wav_paths:
        with wave.open(str(wav_path), "rb") as source:
            if (
                source.getframerate() != CORRECTION_AUDIO_RATE
                or source.getnchannels() != CORRECTION_AUDIO_CHANNELS
                or source.getsampwidth() != CORRECTION_AUDIO_SAMPLE_WIDTH
            ):
                raise ValueError(f"区間WAVが16kHz・モノラル・16bitでない: {wav_path}")
            frames.append(source.readframes(source.getnframes()))
    descriptor = os.open(output_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, "wb") as raw_output, wave.open(raw_output, "wb") as output:
        os.fchmod(descriptor, 0o600)
        output.setnchannels(CORRECTION_AUDIO_CHANNELS)
        output.setsampwidth(CORRECTION_AUDIO_SAMPLE_WIDTH)
        output.setframerate(CORRECTION_AUDIO_RATE)
        output.writeframes(b"".join(frames))

"""用語集の読み込みと、ASRの出力に近い語だけを選ぶ絞り込み。

用語集全体（数百〜数千語）をプロンプトへ入れると整形が遅くなるため、
ASRの出力にカタカナの読みか英字の表記が近い語だけを選んでLLMへ渡す。
`python -m voiceime.formatter.glossary` で、絞り込みの取りこぼしの割合を測れる。
"""

from __future__ import annotations

import argparse
import difflib
import json
import re
import statistics
import time
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Literal

from rapidfuzz import fuzz

# プロンプトへ渡す用語の最大件数。件数が増えるほど整形の入力が長くなり遅くなる。
DEFAULT_MAX_ENTRIES = 20
# 部分一致の類似度（0〜100）の下限。4文字の読みで1文字違い（75）までを拾う値にしている。
DEFAULT_MIN_SCORE = 75.0
# この文字数以下の読み・表記は曖昧一致だと誤検出が多いため、完全な部分文字列の一致だけを認める。
SHORT_KEY_LENGTH = 2

# 略語の一字読みを用語集へ補う。読みのない略語でもASRの候補にできる。
_ENGLISH_LETTER_READINGS = {
    "A": "エー", "B": "ビー", "C": "シー", "D": "ディー", "E": "イー",
    "F": "エフ", "G": "ジー", "H": "エイチ", "I": "アイ", "J": "ジェー",
    "K": "ケー", "L": "エル", "M": "エム", "N": "エヌ", "O": "オー",
    "P": "ピー", "Q": "キュー", "R": "アール", "S": "エス", "T": "ティー",
    "U": "ユー", "V": "ブイ", "W": "ダブリュー", "X": "エックス", "Y": "ワイ",
    "Z": "ゼット",
}
# 数字を含む略語は、各数字を英語で読む形を一字読みへ加える。
_DIGIT_READINGS = {
    "0": "ゼロ", "1": "ワン", "2": "ツー", "3": "スリー", "4": "フォー",
    "5": "ファイブ", "6": "シックス", "7": "セブン", "8": "エイト", "9": "ナイン",
}
_ASCII_TOKEN_PATTERN = re.compile(r"[A-Za-z0-9]+")
_UPPERCASE_SEQUENCE_PATTERN = re.compile(r"[A-Z]{2,}")


@dataclass(frozen=True)
class GlossaryEntry:
    """用語集の1語。`surface`は出力表記、`readings`は読み、`replace_from`は明示置換候補。"""

    surface: str
    readings: tuple[str, ...]
    replace_from: tuple[str, ...] = ()


def add_abbreviation_readings(
    entries: Iterable[GlossaryEntry], *, enabled: bool = True
) -> list[GlossaryEntry]:
    """略語の一字読みを、用語集ファイルを変えずに読み込み結果へ加える。"""
    result: list[GlossaryEntry] = []
    for entry in entries:
        tokens = _ASCII_TOKEN_PATTERN.findall(entry.surface)
        has_abbreviation_token = any(
            any(character.isdigit() for character in token)
            or _UPPERCASE_SEQUENCE_PATTERN.search(token)
            for token in tokens
        )
        all_tokens_are_abbreviations = bool(tokens) and all(
            any(character.isdigit() for character in token)
            or _UPPERCASE_SEQUENCE_PATTERN.search(token)
            or len(token) == 1
            for token in tokens
        )
        if not enabled or not has_abbreviation_token or not all_tokens_are_abbreviations:
            result.append(entry)
            continue

        spelled_reading = "".join(
            _ENGLISH_LETTER_READINGS.get(character.upper(), _DIGIT_READINGS.get(character, ""))
            for token in tokens
            for character in token
        )
        readings = list(entry.readings)
        if spelled_reading and spelled_reading not in readings:
            readings.append(spelled_reading)
        result.append(
            GlossaryEntry(entry.surface, tuple(readings), entry.replace_from)
        )
    return result


def entry_from_record(record: dict) -> GlossaryEntry:
    """JSONの1件を用語に変換する。旧形式の`reading`と任意の確定置換欄にも対応する。"""
    readings = record.get("readings")
    if readings is None:
        readings = [record["reading"]] if record.get("reading") else []
    elif isinstance(readings, str):
        readings = [readings]
    replace_from = record.get("replace_from", [])
    if isinstance(replace_from, str) or not isinstance(replace_from, list):
        raise ValueError("replace_fromは文字列の配列で指定する")
    if not all(isinstance(value, str) for value in replace_from):
        raise ValueError("replace_fromは文字列の配列で指定する")
    return GlossaryEntry(
        surface=record["surface"], readings=tuple(readings), replace_from=tuple(replace_from)
    )


def merge_entries(entries: Iterable[GlossaryEntry]) -> list[GlossaryEntry]:
    """同じ表記の語をまとめ、読みと確定置換候補の順序付き和集合を作る。"""
    readings_by_surface: dict[str, list[str]] = {}
    replacements_by_surface: dict[str, list[str]] = {}
    for entry in entries:
        merged = readings_by_surface.setdefault(entry.surface, [])
        merged.extend(r for r in entry.readings if r not in merged)
        replacements = replacements_by_surface.setdefault(entry.surface, [])
        replacements.extend(alias for alias in entry.replace_from if alias not in replacements)
    return [
        GlossaryEntry(surface, tuple(readings), tuple(replacements_by_surface[surface]))
        for surface, readings in readings_by_surface.items()
    ]


def load_term_list(path: str | Path) -> set[str]:
    """1行1語のテキストファイルから用語表記の集合を読み込む。空行は無視し、前後の空白を除く。"""
    text = Path(path).read_text(encoding="utf-8")
    return {stripped for line in text.splitlines() if (stripped := line.strip())}


def exclude_glossary(
    entries: Iterable[GlossaryEntry], exclude_terms: Iterable[str] | None
) -> list[GlossaryEntry]:
    """指定した表記の語を用語集から除き、残りの順序を保って返す。"""
    if not exclude_terms:
        return list(entries)
    excluded = exclude_terms if isinstance(exclude_terms, (set, frozenset)) else set(exclude_terms)
    return [entry for entry in entries if entry.surface not in excluded]


def load_glossary(
    *paths: str | Path,
    exclude_terms: Iterable[str] | None = None,
    expand_abbreviation_readings: bool = False,
) -> list[GlossaryEntry]:
    """用語集のファイル（1行1語のJSONL、または配列のJSON）を読み込む。

    複数のファイル（学習用の用語集と本人用の用語集など）を渡すと、指定の順に並べ、同じ表記の語は読みをまとめる。
    `exclude_terms`を指定すると、該当する`surface`の語を読み込み結果から除く。
    """
    if not paths:
        raise ValueError("用語集のファイルを1つ以上指定する")
    records = []
    for path in paths:
        text = Path(path).read_text(encoding="utf-8")
        if text.lstrip().startswith("["):
            records.extend(json.loads(text))
        else:
            records.extend(json.loads(line) for line in text.splitlines() if line.strip())
    entries = merge_entries(entry_from_record(r) for r in records)
    if expand_abbreviation_readings:
        entries = add_abbreviation_readings(entries)
    return exclude_glossary(entries, exclude_terms)


def glossary_from_rows(
    rows: Iterable[dict],
    *,
    exclude_terms: Iterable[str] | None = None,
    expand_abbreviation_readings: bool = False,
) -> list[GlossaryEntry]:
    """manifestの各行の`glossary`を合わせて、全体の用語集として使う。`exclude_terms`で指定語を除ける。"""
    entries = merge_entries(
        entry_from_record(g) for row in rows for g in row.get("glossary", [])
    )
    if expand_abbreviation_readings:
        entries = add_abbreviation_readings(entries)
    return exclude_glossary(entries, exclude_terms)


def to_katakana(text: str) -> str:
    """ひらがなをカタカナへ1文字ずつ置き換える。文字数は変えない（置換位置の対応を保つため）。"""
    return "".join(chr(ord(c) + 0x60) if "ぁ" <= c <= "ゖ" else c for c in text)


# 読みの揺れ（長音、中黒、空白）で一致が落ちないよう、比較の前に取り除く文字。
_KANA_IGNORED = str.maketrans("", "", "ー・ 　-")
# 英字の表記の揺れ（空白、ハイフン、ピリオドなど）を無視するために取り除く文字。
_LATIN_IGNORED = str.maketrans("", "", " 　-_.・")
# カタカナ区間の正規化で読みの揺れとして除く文字。
_KANA_IGNORED_CHARS = frozenset("ー・ 　-")
# 英数字区間の正規化で表記の揺れとして除く文字。
_LATIN_IGNORED_CHARS = frozenset(" 　-_.・")
# 用語の読みと英字表記を元文の別々の連続区間で照合する。
TextScript = Literal["kana", "latin"]


@dataclass(frozen=True)
class TextMatch:
    """照合に成功した元の文の範囲と類似度。"""

    start: int
    end: int
    score: float


@dataclass(frozen=True)
class _TextRun:
    """ひとつながりのカタカナまたは英数字と、元の文字位置との対応。"""

    text: str
    start: int
    end: int
    source_starts: tuple[int, ...]
    source_ends: tuple[int, ...]


def normalize_kana(text: str, ignore_long_vowel: bool = True) -> str:
    """用語読みをNFKC・カタカナへ揃え、必要に応じて長音や区切り記号を無視する。"""
    normalized = to_katakana(unicodedata.normalize("NFKC", text))
    if ignore_long_vowel:
        return normalized.translate(_KANA_IGNORED)
    return normalized.translate(str.maketrans("", "", "・ 　-"))


def normalize_latin(text: str) -> str:
    """英字表記をNFKC・小文字へ揃え、空白や区切り記号を比較から外す。"""
    return unicodedata.normalize("NFKC", text).lower().translate(_LATIN_IGNORED)


def _is_script_character(character: str, script: TextScript) -> bool:
    """元の文の文字がカタカナ区間または英数字区間に属するかを調べる。"""
    if script == "kana":
        normalized = unicodedata.normalize("NFKC", character)
        return bool(normalized) and all(
            "\u30a1" <= item <= "\u30ff" or "\u31f0" <= item <= "\u31ff" or unicodedata.combining(item)
            for item in normalized
        )
    normalized = unicodedata.normalize("NFKC", character)
    return bool(normalized) and all(item.isascii() and item.isalnum() for item in normalized)


def _normalized_run(raw: str, start: int, script: TextScript, ignore_long_vowel: bool) -> _TextRun:
    """連続部分を正規化し、合成文字があっても元位置へ戻せる対応表を作る。"""
    expanded_chars: list[str] = []
    expanded_starts: list[int] = []
    expanded_ends: list[int] = []
    for offset, character in enumerate(raw):
        normalized = unicodedata.normalize("NFKC", character)
        normalized = to_katakana(normalized) if script == "kana" else normalized.lower()
        expanded_chars.extend(normalized)
        expanded_starts.extend([start + offset] * len(normalized))
        expanded_ends.extend([start + offset + 1] * len(normalized))

    normalized = unicodedata.normalize("NFKC", raw)
    normalized = to_katakana(normalized) if script == "kana" else normalized.lower()
    expanded = "".join(expanded_chars)
    if expanded == normalized:
        normalized_starts = expanded_starts
        normalized_ends = expanded_ends
    else:
        normalized_starts = []
        normalized_ends = []
        matcher = difflib.SequenceMatcher(a=expanded, b=normalized, autojunk=False)
        for tag, source_start, source_end, target_start, target_end in matcher.get_opcodes():
            if tag == "equal":
                normalized_starts.extend(expanded_starts[source_start:source_end])
                normalized_ends.extend(expanded_ends[source_start:source_end])
                continue
            if source_start < source_end:
                original_start = min(expanded_starts[source_start:source_end])
                original_end = max(expanded_ends[source_start:source_end])
            else:
                original_start = start + min(source_start, len(raw) - 1)
                original_end = original_start + 1
            normalized_starts.extend([original_start] * (target_end - target_start))
            normalized_ends.extend([original_end] * (target_end - target_start))

    ignored = _KANA_IGNORED_CHARS if script == "kana" and ignore_long_vowel else frozenset("・ 　-")
    if script == "latin":
        ignored = _LATIN_IGNORED_CHARS
    kept_chars: list[str] = []
    kept_starts: list[int] = []
    kept_ends: list[int] = []
    for index, character in enumerate(normalized):
        if character in ignored:
            continue
        kept_chars.append(character)
        kept_starts.append(normalized_starts[index])
        kept_ends.append(normalized_ends[index])
    return _TextRun("".join(kept_chars), start, start + len(raw), tuple(kept_starts), tuple(kept_ends))


def _text_runs(text: str, script: TextScript, ignore_long_vowel: bool = False) -> list[_TextRun]:
    """指定した文字種の連続部分を正規化し、元の文字位置を保って返す。"""
    runs: list[_TextRun] = []
    run_start: int | None = None

    def save_run() -> None:
        """現在の文字種区間を保存して、一時状態を空にする。"""
        nonlocal run_start
        if run_start is not None:
            run = _normalized_run(text[run_start:index], run_start, script, ignore_long_vowel)
            if run.text:
                runs.append(run)
        run_start = None

    for index, character in enumerate(text):
        if not _is_script_character(character, script):
            save_run()
            continue
        run_start = index if run_start is None else run_start
    index = len(text)
    save_run()
    return runs


def _find_matches_in_runs(
    key: str,
    runs: list[_TextRun],
    script: TextScript,
    min_score: float,
    short_key_requires_whole_run: bool,
    ignore_long_vowel: bool = False,
    allow_shorter_run: bool = False,
    exact_only: bool = False,
) -> list[TextMatch]:
    """共有の文字種区間で、完全一致または指定された類似度以上の部分一致を探す。"""
    normalized_key = normalize_kana(key, ignore_long_vowel) if script == "kana" else normalize_latin(key)
    if not normalized_key:
        return []
    if exact_only:
        return [TextMatch(run.start, run.end, 100.0) for run in runs if run.text == normalized_key]
    matches: list[TextMatch] = []
    if len(normalized_key) <= SHORT_KEY_LENGTH:
        for run in runs:
            if short_key_requires_whole_run:
                if run.text == normalized_key:
                    matches.append(TextMatch(run.start, run.end, 100.0))
                continue
            offset = 0
            while (start := run.text.find(normalized_key, offset)) >= 0:
                end = start + len(normalized_key)
                matches.append(
                    TextMatch(run.source_starts[start], run.source_ends[end - 1], 100.0)
                )
                offset = end
        return matches

    for run in runs:
        if len(run.text) < len(normalized_key) and not allow_shorter_run:
            continue
        offset = 0
        while offset < len(run.text):
            if offset + len(normalized_key) > len(run.text) and not allow_shorter_run:
                break
            alignment = fuzz.partial_ratio_alignment(
                normalized_key,
                run.text[offset:],
                score_cutoff=min_score,
            )
            if alignment is None:
                break
            start = offset + alignment.dest_start
            end = offset + alignment.dest_end
            if end <= start:
                break
            missing = len(normalized_key) - (end - start)
            if missing > 0:
                expand_left = min(start - offset, missing)
                start -= expand_left
                missing -= expand_left
                end += min(len(run.text) - end, missing)
            matches.append(
                TextMatch(run.source_starts[start], run.source_ends[end - 1], alignment.score)
            )
            if allow_shorter_run:
                break
            offset = max(end, start + 1)
    return matches


def find_term_matches(
    key: str,
    text: str,
    min_score: float = DEFAULT_MIN_SCORE,
    script: TextScript = "kana",
    short_key_requires_whole_run: bool = True,
    ignore_long_vowel: bool = False,
    exact_only: bool = False,
) -> list[TextMatch]:
    """元の文の指定文字種区間で用語を探し、置換可能な元位置を返す。

    `exact_only`では長音を保ち、正規化後の区間全体が読みと一致した場合だけ返す。
    """
    if exact_only:
        ignore_long_vowel = False
    return _find_matches_in_runs(
        key,
        _text_runs(text, script, ignore_long_vowel),
        script,
        min_score,
        short_key_requires_whole_run,
        ignore_long_vowel,
        exact_only=exact_only,
    )


def score_entry(
    entry: GlossaryEntry,
    text: str,
    kana_runs: list[_TextRun],
    latin_runs: list[_TextRun],
) -> float:
    """読みはカタカナ区間、英字の表記は英数字区間で照合して最高点を返す。"""
    scores = [
        match.score
        for reading in entry.readings
        for match in _find_matches_in_runs(reading, kana_runs, "kana", 0.0, True, True, True)
    ]
    if entry.surface in text:
        scores.append(100.0)
    else:
        scores.extend(
            match.score
            for match in _find_matches_in_runs(entry.surface, latin_runs, "latin", 0.0, False)
        )
    return max(scores, default=0.0)


def score_entry_in_text(entry: GlossaryEntry, text: str) -> float:
    """用語集選択と同じ正規化・類似度で、1語と全文の一致点を返す。"""
    return score_entry(
        entry,
        text,
        _text_runs(text, "kana", ignore_long_vowel=True),
        _text_runs(text, "latin"),
    )


def score_entry_readings(entry: GlossaryEntry, text: str) -> float:
    """surface一致を除き、用語の読みだけでASR出力との類似度を返す。"""
    kana_runs = _text_runs(text, "kana", ignore_long_vowel=True)
    return max(
        (
            match.score
            for reading in entry.readings
            for match in _find_matches_in_runs(
                reading, kana_runs, "kana", 0.0, True, True, True
            )
        ),
        default=0.0,
    )


def select_glossary(
    text: str,
    entries: list[GlossaryEntry],
    max_entries: int = DEFAULT_MAX_ENTRIES,
    min_score: float = DEFAULT_MIN_SCORE,
) -> list[GlossaryEntry]:
    """ASRの出力`text`に近い語を類似度の高い順に最大`max_entries`件選ぶ。同点は用語集の順を保つ。"""
    kana_runs = _text_runs(text, "kana", ignore_long_vowel=True)
    latin_runs = _text_runs(text, "latin")
    scored = [(score_entry(entry, text, kana_runs, latin_runs), i, entry) for i, entry in enumerate(entries)]
    kept = sorted((s for s in scored if s[0] >= min_score), key=lambda s: (-s[0], s[1]))
    return [e for _, _, e in kept[:max_entries]]


def _is_ascii_word_character(character: str) -> bool:
    """英字用語の単語境界で語中とみなすASCII英数字と下線を判定する。"""
    return character == "_" or (character.isascii() and character.isalnum())


def select_screen_glossary(screen_text: str, entries: list[GlossaryEntry]) -> list[GlossaryEntry]:
    """画面文字列にsurfaceが現れる用語集項目を、用語集の順で返す。"""
    # 未登録語は読みが無く、ASRへ渡せない。
    # 読みを得る手段を用意した段階で、対象を広げる。
    normalized_screen = screen_text.casefold()
    selected: list[GlossaryEntry] = []
    for entry in entries:
        surface = entry.surface.casefold()
        if not surface:
            continue
        has_english = any(
            character.isascii() and character.isalpha() for character in entry.surface
        )
        offset = 0
        while (start := normalized_screen.find(surface, offset)) >= 0:
            end = start + len(surface)
            # ASCII英数字と下線で英字の語中を防ぎ、日本語の助詞は境界として扱う。
            if not has_english or (
                (start == 0 or not _is_ascii_word_character(normalized_screen[start - 1]))
                and (end == len(normalized_screen) or not _is_ascii_word_character(normalized_screen[end]))
            ):
                selected.append(entry)
                break
            offset = start + 1
    return selected


def select_glossary_with_priority(
    text: str,
    entries: list[GlossaryEntry],
    priority_entries: list[GlossaryEntry],
    max_entries: int = DEFAULT_MAX_ENTRIES,
    min_score: float = DEFAULT_MIN_SCORE,
) -> list[GlossaryEntry]:
    """優先用語を先頭に置き、通常の絞り込み結果を補って上限件数を守る。"""
    priority = select_glossary(text, priority_entries, max_entries, min_score)
    selected = select_glossary(text, entries, max_entries, min_score)
    result: list[GlossaryEntry] = []
    seen: set[str] = set()
    for entry in (*priority, *selected):
        if entry.surface in seen:
            continue
        seen.add(entry.surface)
        result.append(entry)
        if len(result) == max_entries:
            break
    return result


def measure_selection(
    rows: list[dict],
    entries: list[GlossaryEntry],
    input_field: str,
    max_entries: int,
    min_score: float,
) -> dict:
    """各行の正解の用語（`glossary`の表記）が絞り込みで選ばれた割合と、選ばれた件数・時間を測る。

    用語集全体に無い正解の用語は、絞り込みでは拾えないため分母から外し、件数を別に数える。
    """
    known = {e.surface for e in entries}
    hit = total = missing_from_glossary = 0
    counts, elapsed_ms, misses = [], [], []
    for row in rows:
        start = time.perf_counter()
        selected = select_glossary(row[input_field], entries, max_entries, min_score)
        elapsed_ms.append((time.perf_counter() - start) * 1000)
        counts.append(len(selected))
        chosen = {e.surface for e in selected}
        for g in row.get("glossary", []):
            if g["surface"] not in known:
                missing_from_glossary += 1
                continue
            total += 1
            if g["surface"] in chosen:
                hit += 1
            else:
                misses.append({"id": row["id"], "surface": g["surface"], "text": row[input_field]})
    return {
        "n_rows": len(rows),
        "glossary_size": len(entries),
        "max_entries": max_entries,
        "min_score": min_score,
        "gold_terms": total,
        "recall": hit / total if total else None,
        "miss_rate": 1 - hit / total if total else None,
        "gold_terms_not_in_glossary": missing_from_glossary,
        "mean_selected": statistics.mean(counts) if counts else 0,
        "median_ms": statistics.median(elapsed_ms) if elapsed_ms else 0,
        "misses": misses,
    }


def _read_jsonl(path: str | Path) -> list[dict]:
    """1行1件のJSONLを読み込む。"""
    with open(path, encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def main() -> None:
    """絞り込みの取りこぼしの割合をmanifestで測り、JSONで標準出力へ書く。"""
    parser = argparse.ArgumentParser(description="用語集の絞り込みの取りこぼしの割合を測る")
    parser.add_argument("--manifest", required=True, help="`glossary`と入力の欄を持つJSONL")
    parser.add_argument(
        "--glossary", nargs="+", help="用語集全体（複数可）。省略時はmanifestの全行の`glossary`の和集合"
    )
    parser.add_argument("--input-field", default="spoken_text")
    parser.add_argument("--asr-run", help="ASRの推論結果（`hyp`を入力に使う）")
    parser.add_argument("--max-entries", type=int, default=DEFAULT_MAX_ENTRIES)
    parser.add_argument("--min-score", type=float, default=DEFAULT_MIN_SCORE)
    args = parser.parse_args()

    rows = _read_jsonl(args.manifest)
    entries = load_glossary(*args.glossary) if args.glossary else glossary_from_rows(rows)
    input_field = args.input_field
    if args.asr_run:
        hyp_by_id = {r["id"]: r["hyp"] for r in _read_jsonl(args.asr_run)}
        rows = [dict(r, asr_hyp=hyp_by_id[r["id"]]) for r in rows if r["id"] in hyp_by_id]
        input_field = "asr_hyp"
    result = measure_selection(rows, entries, input_field, args.max_entries, args.min_score)
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()

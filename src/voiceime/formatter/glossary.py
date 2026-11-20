"""用語集の読み込みと、ASRの出力に近い語だけを選ぶ絞り込み。

用語集全体（数百〜数千語）をプロンプトへ入れると整形が遅くなるため、
ASRの出力にカタカナの読みか英字の表記が近い語だけを選んでLLMへ渡す。
`python -m voiceime.formatter.glossary` で、絞り込みの取りこぼしの割合を測れる。
"""

from __future__ import annotations

import argparse
import json
import statistics
import time
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

from rapidfuzz import fuzz

# プロンプトへ渡す用語の最大件数。件数が増えるほど整形の入力が長くなり遅くなる。
DEFAULT_MAX_ENTRIES = 20
# 部分一致の類似度（0〜100）の下限。4文字の読みで1文字違い（75）までを拾う値にしている。
DEFAULT_MIN_SCORE = 75.0
# この文字数以下の読み・表記は曖昧一致だと誤検出が多いため、完全な部分文字列の一致だけを認める。
SHORT_KEY_LENGTH = 2


@dataclass(frozen=True)
class GlossaryEntry:
    """用語集の1語。`surface`は出力表記、`readings`は読み、`replace_from`は明示置換候補。"""

    surface: str
    readings: tuple[str, ...]
    replace_from: tuple[str, ...] = ()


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


def load_glossary(path: str | Path) -> list[GlossaryEntry]:
    """用語集のファイル（1行1語のJSONL、または配列のJSON）を読み込む。"""
    text = Path(path).read_text(encoding="utf-8")
    if text.lstrip().startswith("["):
        records = json.loads(text)
    else:
        records = [json.loads(line) for line in text.splitlines() if line.strip()]
    return merge_entries(entry_from_record(r) for r in records)


def glossary_from_rows(rows: Iterable[dict]) -> list[GlossaryEntry]:
    """manifestの各行の`glossary`を合わせて、全体の用語集として使う。"""
    return merge_entries(entry_from_record(g) for row in rows for g in row.get("glossary", []))


def to_katakana(text: str) -> str:
    """ひらがなをカタカナへ1文字ずつ置き換える。文字数は変えない（置換位置の対応を保つため）。"""
    return "".join(chr(ord(c) + 0x60) if "ぁ" <= c <= "ゖ" else c for c in text)


# 読みの揺れ（長音、中黒、空白）で一致が落ちないよう、比較の前に取り除く文字。
_KANA_IGNORED = str.maketrans("", "", "ー・ 　-")
# 英字の表記の揺れ（空白、ハイフン、ピリオドなど）を無視するために取り除く文字。
_LATIN_IGNORED = str.maketrans("", "", " 　-_.・")


def normalize_kana(text: str) -> str:
    """読みの比較用に、NFKC、カタカナ化、長音・中黒・空白の除去を行う。"""
    return to_katakana(unicodedata.normalize("NFKC", text)).translate(_KANA_IGNORED)


def normalize_latin(text: str) -> str:
    """表記の比較用に、NFKC、小文字化、空白・記号の除去を行う。"""
    return unicodedata.normalize("NFKC", text).lower().translate(_LATIN_IGNORED)


def _match_score(key: str, text: str) -> float:
    """`key`が`text`のどこかに近い形で現れる度合い（0〜100）。短い`key`は完全一致だけを認める。"""
    if not key:
        return 0.0
    if len(key) <= SHORT_KEY_LENGTH:
        return 100.0 if key in text else 0.0
    return fuzz.partial_ratio(key, text)


def score_entry(entry: GlossaryEntry, kana_text: str, latin_text: str) -> float:
    """1語について、読みの一致と表記の一致のうち高い方の類似度を返す。引数の文は正規化済みとする。"""
    scores = [_match_score(normalize_kana(r), kana_text) for r in entry.readings]
    scores.append(_match_score(normalize_latin(entry.surface), latin_text))
    return max(scores)


def select_glossary(
    text: str,
    entries: list[GlossaryEntry],
    max_entries: int = DEFAULT_MAX_ENTRIES,
    min_score: float = DEFAULT_MIN_SCORE,
) -> list[GlossaryEntry]:
    """ASRの出力`text`に近い語を類似度の高い順に最大`max_entries`件選ぶ。同点は用語集の順を保つ。"""
    kana_text = normalize_kana(text)
    latin_text = normalize_latin(text)
    scored = [(score_entry(e, kana_text, latin_text), i, e) for i, e in enumerate(entries)]
    kept = sorted((s for s in scored if s[0] >= min_score), key=lambda s: (-s[0], s[1]))
    return [e for _, _, e in kept[:max_entries]]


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
    parser.add_argument("--glossary", help="用語集全体。省略時はmanifestの全行の`glossary`の和集合")
    parser.add_argument("--input-field", default="spoken_text")
    parser.add_argument("--asr-run", help="ASRの推論結果（`hyp`を入力に使う）")
    parser.add_argument("--max-entries", type=int, default=DEFAULT_MAX_ENTRIES)
    parser.add_argument("--min-score", type=float, default=DEFAULT_MIN_SCORE)
    args = parser.parse_args()

    rows = _read_jsonl(args.manifest)
    entries = load_glossary(args.glossary) if args.glossary else glossary_from_rows(rows)
    input_field = args.input_field
    if args.asr_run:
        hyp_by_id = {r["id"]: r["hyp"] for r in _read_jsonl(args.asr_run)}
        rows = [dict(r, asr_hyp=hyp_by_id[r["id"]]) for r in rows if r["id"] in hyp_by_id]
        input_field = "asr_hyp"
    result = measure_selection(rows, entries, input_field, args.max_entries, args.min_score)
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()

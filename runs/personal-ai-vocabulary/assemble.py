"""選んだ頻用語と一般会話から、既存の整形学習器が読むデータを組み立てる。"""

from __future__ import annotations

import argparse
from collections import Counter
import json
from pathlib import Path
import random
import re
import unicodedata

from prepare import read_jsonl, write_jsonl
from voiceime.formatter.glossary import GlossaryIndex, load_glossary, select_glossary_with_priority

# 既存の実験で使った、整形に渡す用語件数の上限。
MAX_GLOSSARY = 48
# ドット付き識別子に加え、用語表にない英字語が教師文へ混ざるのを検出する。
ASCII_WORD = re.compile(r"[A-Za-z][A-Za-z0-9_-]*")


def text_key(text: str) -> str:
    """表記幅、空白、句読点の違いだけで重複をすり抜けないようにする。"""
    return "".join(char for char in unicodedata.normalize("NFKC", text).lower() if char.isalnum())


def index_rows(path: Path) -> dict[str, dict]:
    """認識出力の行IDに重複がないことを確認して照合用の辞書を作る。"""
    rows = read_jsonl(path)
    index = {row["id"]: row for row in rows}
    if len(rows) != len(index):
        raise ValueError(f"行IDが重複しています: {path}")
    return index


def clean(text: str, allowed: set[str]) -> bool:
    """正解や台本に承認対象外の英字語が入った例を採用しない。"""
    normalized = unicodedata.normalize("NFKC", text)
    return all(word in allowed for word in ASCII_WORD.findall(normalized))


def main() -> None:
    """新しい分割を既存素材から作り、整形学習器用の入力に変換する。"""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--work", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--data", type=Path, default=Path("data"))
    args = parser.parse_args()
    work = args.work
    captured = index_rows(work / "captured.jsonl")
    glossary = load_glossary(work / "glossary.jsonl")
    args.out.mkdir(parents=True, exist_ok=False)
    write_jsonl(args.out / "glossary.jsonl", read_jsonl(work / "glossary.jsonl"))
    glossary_index = GlossaryIndex(glossary)
    records = {entry.surface: {"surface": entry.surface, "readings": list(entry.readings)} for entry in glossary}
    allowed = {word for term in records for word in ASCII_WORD.findall(term)}
    rng = random.Random(0)
    used_utterances: set[str] = set()
    for path in ("test-scripted.jsonl", "dev-scripted.jsonl", "train-scripted.jsonl"):
        used_utterances.update(text_key(row["target_text"]) for row in read_jsonl(work / path))
    # アプリ回帰比較に使う150件は開発セットと学習セットから除く。
    protected = args.data / "general-text/chat/say-manifest.jsonl"
    protected_targets = {text_key(row["target_text"]) for row in read_jsonl(protected)}
    used_utterances.update(protected_targets)
    summary: dict[str, dict[str, int]] = {}
    train_glossary = set(records)

    for split, output in (("dev", "val"), ("train", "train")):
        scripted = read_jsonl(work / f"{split}-scripted.jsonl")
        examples = [(r, captured[r["id"]], "new_asr") for r in scripted]
        general = args.data / "general-text"
        old = "val" if split == "dev" else "train"
        previous_asr = index_rows(general / f"keep-asr-triples-{old}.jsonl")
        general_rows = read_jsonl(general / "chat" / f"chatkeep-{old}.jsonl")
        rng.shuffle(general_rows)
        # 初回は頻用語を含む新規例の比率を確保しつつ、一般会話も十分に含める。
        general_limit = 40 if split == "dev" else 360
        general_count = 0
        for row in general_rows:
            key = text_key(row["target_text"])
            asr = previous_asr.get(row["id"], {}).get("input")
            if key in used_utterances or not asr or not all(asr.get(field) for field in (
                "first_pass", "combined_text", "qwen_hypothesis",
            )) or not clean(row["target_text"], allowed) or not clean(row["spoken_text"], allowed):
                continue
            # 以前の辞書で得た音声認識の3入力は保持し、整形候補は今回の辞書から選び直す。
            selected = select_glossary_with_priority(
                "\n".join(asr[field] for field in ("first_pass", "combined_text", "qwen_hypothesis")), glossary, [],
                MAX_GLOSSARY, selection_index=glossary_index,
            )
            examples.append((row, {**asr, "glossary": [records[entry.surface] for entry in selected]}, "general_asr"))
            used_utterances.add(key)
            general_count += 1
            if general_count == general_limit:
                break
        if general_count != general_limit:
            raise ValueError(f"一般文の件数が不足しています: {split} {general_count}")

        if split == "train":
            previous_rows = read_jsonl(args.data / "text/v3/train.jsonl")
            rng.shuffle(previous_rows)
            reused_count = 0
            for row in previous_rows:
                used_terms = set(row["terms"]) | set(row["planned_terms"])
                used_terms.update(entry["surface"] for entry in row["omitted_terms"])
                used_terms.update(re.findall(r"\[\[([^|\]]+)\|", row.get("spoken_marked", "")))
                key = text_key(row["target_text"])
                if row["domain"] != "ml-research" or not used_terms or not used_terms <= train_glossary:
                    continue
                if key in used_utterances or not clean(row["target_text"], allowed) or not clean(row["spoken_text"], allowed):
                    continue
                row["glossary"] = [records[term] for term in sorted(used_terms)]
                examples.append((row, None, "reused_text"))
                used_utterances.add(key)
                reused_count += 1
                if reused_count == 550:
                    break

        out_rows = []
        parts = {name: [] for name in ("first_pass", "combined_text", "qwen_hypothesis", "glossary")}
        sources: Counter[str] = Counter()
        for row, source, origin in examples:
            if not clean(row["target_text"], allowed) or not clean(row["spoken_text"], allowed):
                raise ValueError(f"台本に辞書外の英字語があります: {row['id']}")
            if {entry["surface"] for entry in row["glossary"]} - train_glossary:
                raise ValueError(f"辞書外の正解用語があります: {row['id']}")
            out_rows.append(row)
            sources[origin] += 1
            if source is None:
                continue
            for field, records_for_field in parts.items():
                value = source[field]
                if field == "glossary":
                    if len(value) > MAX_GLOSSARY or any(entry["surface"] not in train_glossary for entry in value):
                        raise ValueError(f"辞書外の候補または候補数超過: {row['id']}")
                # 補助認識が空だった場合は、実際の欠損を保持するために空文字を記録する。
                records_for_field.append({"id": row["id"], "glossary" if field == "glossary" else "hyp":
                                          value if value is not None else ""})
                if field == "qwen_hypothesis" and not value:
                    raise ValueError(f"補助ASRが空です: {row['id']}")
        if len({row["id"] for row in out_rows}) != len(out_rows):
            raise ValueError(f"分割のIDが重複: {split}")
        write_jsonl(args.out / f"{output}.jsonl", out_rows)
        for field, rows in parts.items():
            write_jsonl(args.out / f"{output}-{field}.jsonl", rows)
        summary[output] = dict(sources)
    (args.out / "dataset-summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n")
    print(json.dumps(summary, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()

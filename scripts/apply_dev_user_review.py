"""本人が直した`data/dev-user/review.md`を、`data/dev-user/manifest.jsonl`へ戻す。

review.mdの各件（`## <id>`の見出しから次の見出しまで）から、`spoken_text:`と`target_text:`の直後の```text```の中身と、
`- terms:`、`- fillers:`、`- tags:`の行を読み、manifestの同じidの行を書き換える。
`glossary`は`terms`の語を用語集（`data/text/glossary.jsonl`）の表記と読みで作り直す。ただし読み上げの行は、
台本の用語集（文に出ない語を混ぜたもの）を残し、足りない語だけを加える。
読み上げの行の`spoken_text`を変えた場合は、元の台本を`script_spoken_text`に残す。
書き換える前に、元のmanifestを`manifest.before-review-<日時>.jsonl`として保存する。

実行（手元のMac、作業ツリーで）：
    uv run python scripts/apply_dev_user_review.py
    uv run python scripts/apply_dev_user_review.py --dry-run   # 書き換えずに変更点だけ表示する
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
from datetime import datetime
from pathlib import Path

DATA_DIR = Path("/Users/marutyan/PrivateDev/voiceIME/data/dev-user")
GLOSSARY_PATH = Path("/Users/marutyan/PrivateDev/voiceIME/data/text/glossary.jsonl")
# `docs/PLAN.md`で定めた発話の種類。これ以外のtagは打ち間違いとして止める。
ALLOWED_TAGS = {"self_correction", "no_change", "instruction_like", "list", "english_phrase"}

SECTION = re.compile(r"^## (\S+)\s*$", re.MULTILINE)
TEXT_BLOCK = re.compile(r"^(spoken_text|target_text):\s*\n```text\n(.*?)\n```", re.MULTILINE | re.DOTALL)
FIELD_LINE = re.compile(r"^- (terms|fillers|tags):[ \t]*(.*)$", re.MULTILINE)


def parse_review(text: str) -> dict[str, dict]:
    """review.mdを件ごとの{spoken_text, target_text, terms, fillers, tags}に分ける。欠けている項目は誤りとして止める。"""
    matches = list(SECTION.finditer(text))
    entries = {}
    for i, match in enumerate(matches):
        body = text[match.end() : matches[i + 1].start() if i + 1 < len(matches) else len(text)]
        item_id = match.group(1)
        blocks = {name: value for name, value in TEXT_BLOCK.findall(body)}
        fields = {name: value.strip() for name, value in FIELD_LINE.findall(body)}
        missing = [k for k in ("spoken_text", "target_text") if k not in blocks]
        missing += [k for k in ("terms", "fillers", "tags") if k not in fields]
        if missing:
            raise ValueError(f"{item_id}: {', '.join(missing)}が読めない")
        if not fields["fillers"].isdigit():
            raise ValueError(f"{item_id}: fillersは0以上の整数で書く（{fields['fillers']!r}）")
        tags = [t.strip() for t in fields["tags"].split(",") if t.strip()]
        if unknown := sorted(set(tags) - ALLOWED_TAGS):
            raise ValueError(f"{item_id}: 未知のtag {unknown}")
        entries[item_id] = {
            "spoken_text": blocks["spoken_text"].strip(),
            "target_text": blocks["target_text"].strip(),
            "terms": [t.strip() for t in fields["terms"].split(",") if t.strip()],
            "fillers": int(fields["fillers"]),
            "tags": tags,
        }
    return entries


def rebuild_glossary(row: dict, terms: list[str], glossary: dict[str, dict]) -> list[dict]:
    """行の`glossary`を`terms`に合わせる。読み上げの行は台本の語を残し、自由発話の行は`terms`の語だけにする。"""
    kept = row.get("glossary", []) if row.get("prompt_kind") == "scripted" else []
    present = {entry["surface"] for entry in kept}
    added = [
        {"surface": term, "readings": glossary[term]["readings"]} for term in terms if term not in present
    ]
    return kept + added


def apply(entries: dict[str, dict], rows: list[dict], glossary: dict[str, dict]) -> list[str]:
    """manifestの行を書き換え、変更点の説明を返す。用語集に無い語、target_textに無い語は誤りとして止める。"""
    by_id = {row["id"]: row for row in rows}
    changes = []
    for item_id, entry in entries.items():
        if item_id not in by_id:
            raise ValueError(f"{item_id}: manifestに無いid")
        row = by_id[item_id]
        for term in entry["terms"]:
            if term not in glossary:
                raise ValueError(f"{item_id}: 用語集に無い語 {term!r}")
            if term not in entry["target_text"]:
                raise ValueError(f"{item_id}: target_textに無い語 {term!r}")
        if row.get("prompt_kind") == "scripted" and entry["spoken_text"] != row["spoken_text"]:
            row.setdefault("script_spoken_text", row["spoken_text"])
        changed = [key for key in ("spoken_text", "target_text", "terms", "fillers", "tags") if row.get(key) != entry[key]]
        row.update(entry)
        row["glossary"] = rebuild_glossary(row, entry["terms"], glossary)
        row["review_status"] = "reviewed"
        changes.append(f"{item_id}: {', '.join(changed) if changed else '変更なし'}")
    return changes


def main() -> None:
    parser = argparse.ArgumentParser(description="review.mdの正解文をdev-userのmanifestへ戻す")
    parser.add_argument("--review", type=Path, default=DATA_DIR / "review.md")
    parser.add_argument("--manifest", type=Path, default=DATA_DIR / "manifest.jsonl")
    parser.add_argument("--dry-run", action="store_true", help="manifestを書き換えずに変更点だけ表示する")
    args = parser.parse_args()

    entries = parse_review(args.review.read_text(encoding="utf-8"))
    rows = [json.loads(line) for line in args.manifest.read_text(encoding="utf-8").splitlines() if line.strip()]
    glossary = {}
    for line in GLOSSARY_PATH.read_text(encoding="utf-8").splitlines():
        record = json.loads(line)
        glossary[record["surface"]] = record
    changes = apply(entries, rows, glossary)
    print("\n".join(changes))
    if args.dry_run:
        return
    backup = args.manifest.with_name(f"manifest.before-review-{datetime.now():%Y%m%d-%H%M%S}.jsonl")
    shutil.copy2(args.manifest, backup)
    with open(args.manifest, "w", encoding="utf-8") as f:
        for row in rows:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
    print(f"{len(entries)}件をmanifestへ戻した（元のmanifestは{backup}）")


if __name__ == "__main__":
    main()

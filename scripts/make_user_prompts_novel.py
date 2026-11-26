"""本人の録音の2回目（dev-user2）で読む台本を作る。

学習に無い用語（test-novel）と、言い直しの型ごとの文（val-selfcorr）を本人の声で測るための台本。
読み間違いを防ぐため、用語の直後に読んでほしい読みを括弧で併記する。
"""

from __future__ import annotations

import json
import random
import re
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
NOVEL_PATH = ROOT / "data/text/v3/test-novel.jsonl"
# 言い直しの評価用の集合（型1〜5と型6）。facultyの作業場から写したもの。
SELFCORR_PATHS = [
    ROOT / "data/user-prompts/sources/val-selfcorr.jsonl",
    ROOT / "data/user-prompts/sources/val-selfcorr-t6.jsonl",
]
OUT_PATH = ROOT / "data/user-prompts/dev-user2.jsonl"
OUT_MD_PATH = ROOT / "data/user-prompts/dev-user2.md"

# 読み上げにかかる秒数の範囲。短すぎる文と、一息で読めない長い文を避ける。
MIN_SECONDS, MAX_SECONDS = 4.0, 15.0
# test-novelから発話の種類ごとに選ぶ件数（合計20件）。
NOVEL_COUNTS = {"none": 8, "self_correction": 5, "instruction_like": 3, "english_phrase": 2, "list": 2}
# 言い直しの型ごとに選ぶ件数（型1〜6、合計12件）。
SELFCORR_PER_TYPE = 2
SEED = 0

# `[[表記|読み]]` の印。台本では「表記（読み）」に直す。
TERM_MARK = re.compile(r"\[\[([^|\]]+)\|([^\]]+)\]\]")
# `{えーと}` のようなフィラーの印。台本では括弧を外してそのまま読んでもらう。
FILLER_MARK = re.compile(r"\{([^}]+)\}")


def load_jsonl(path: Path) -> list[dict]:
    """JSONLを読み込んで辞書のリストを返す。"""
    with path.open(encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def display_text(spoken_marked: str) -> str:
    """印つきの話し言葉を、用語に読みを併記した読み上げ用の文に直す。"""
    text = TERM_MARK.sub(lambda m: f"{m.group(1)}（{m.group(2)}）", spoken_marked)
    return FILLER_MARK.sub(lambda m: m.group(1), text)


def in_range(row: dict) -> bool:
    """読み上げやすい長さの行かどうかを返す。"""
    return MIN_SECONDS <= row.get("est_seconds", 0) <= MAX_SECONDS


def pick_novel(rows: list[dict], rng: random.Random) -> list[dict]:
    """発話の種類ごとに、対象の未知語が重ならないようにtest-novelの行を選ぶ。"""
    buckets: dict[str, list[dict]] = defaultdict(list)
    for row in rows:
        if in_range(row):
            buckets[(row.get("tags") or ["none"])[0]].append(row)
    picked: list[dict] = []
    used_terms: set[str] = set()
    for tag, count in NOVEL_COUNTS.items():
        rng.shuffle(buckets[tag])
        taken = 0
        for row in buckets[tag]:
            terms = set(row.get("novel_terms") or [])
            if taken < count and terms and not terms & used_terms:
                picked.append(row)
                used_terms |= terms
                taken += 1
    return picked


def pick_selfcorr(rows: list[dict], rng: random.Random) -> list[dict]:
    """言い直しの型ごとに同じ件数を選ぶ。"""
    by_type: dict[int, list[dict]] = defaultdict(list)
    for row in rows:
        if in_range(row):
            by_type[int(row["selfcorr_type"])].append(row)
    picked: list[dict] = []
    for kind in sorted(by_type):
        rng.shuffle(by_type[kind])
        picked.extend(by_type[kind][:SELFCORR_PER_TYPE])
    return picked


def to_prompt(row: dict, new_id: str) -> dict:
    """元の行に、録音用のidと読み上げ用の文を付ける。"""
    prompt = dict(row)
    prompt["source_id"] = row["id"]
    prompt["id"] = new_id
    prompt["spoken_text"] = display_text(row["spoken_marked"])
    prompt["prompt_kind"] = "scripted"
    return prompt


def main() -> None:
    """台本（録音用のJSONLと、目で確かめるためのMarkdown）を書き出す。"""
    rng = random.Random(SEED)
    novel = pick_novel(load_jsonl(NOVEL_PATH), rng)
    selfcorr = pick_selfcorr([r for p in SELFCORR_PATHS for r in load_jsonl(p)], rng)
    prompts = [to_prompt(r, f"dev-user2-n{i:03d}") for i, r in enumerate(novel)]
    prompts += [to_prompt(r, f"dev-user2-c{i:03d}") for i, r in enumerate(selfcorr)]
    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    with OUT_PATH.open("w", encoding="utf-8") as f:
        for prompt in prompts:
            f.write(json.dumps(prompt, ensure_ascii=False) + "\n")
    with OUT_MD_PATH.open("w", encoding="utf-8") as f:
        f.write("# 本人の録音2回目の台本\n\n括弧の中は読み方です。括弧の中は読まず、用語をその読みで1回だけ読んでください。")
        f.write("「えーと」や言い直しは書いてあるとおりに読んでください。\n\n")
        for prompt in prompts:
            f.write(f"## {prompt['id']}\n\n読む文：{prompt['spoken_text']}\n\n期待する出力：{prompt['target_text']}\n\n")
    print(f"{len(prompts)}件を書き出しました: {OUT_PATH}")


if __name__ == "__main__":
    main()

"""整形モデルに「直前の文脈」を学習させるため、学習データの各行に付ける文脈の候補を作る（2段目、2026-12-13）。

文脈は、本人が同じアプリで直前に入力した文の代わりとして、学習データの他の行の正解文を使う。3種類を作る。
- related：その行の用語を1つ以上含む別の行の文。文脈に出た語を手がかりに正しい表記を選ぶ例になる。
- collision：その行が話している一般語（例：データ）と読みが重なる用語（例：DETR）を含む別の行の文。
  文脈に用語があっても、話していない用語に書き換えない例になる（話していない語の挿入を防ぐ）。
- unrelated：ランダムな別の行の文。文脈が話題と関係ない場合の例になる。
学習のときに、どれを付けるか（付けないか）を確率で選ぶ（学習スクリプトの`--context-file`、`--context-prob`）。

実行例（専用GPUサーバの作業場で、CPUだけ）：
    python3 build_context.py --train train.jsonl --glossary glossary.jsonl [...] --out contexts.jsonl --seed 0
"""

from __future__ import annotations

import argparse
import json
import random
import re
from collections import defaultdict
from pathlib import Path

# 文脈1件あたりの最大文字数。推論時にエンジンが渡す文脈（末尾300字）と同じ長さにそろえる。
CONTEXT_MAX_CHARS = 300
# 文脈に入れる文の数の上限。本人の直前の発話1〜2件を想定する。
SENTENCES_PER_CONTEXT = 2
# 衝突を探すときに使う読みの最短の長さ。2文字以下（サム、ヨロ）は一般語と偶然重なりすぎるため除く。
MIN_COLLISION_READING = 3
# カタカナの読みだけを照合に使う（辞書の読みの書式）。
KATAKANA = re.compile(r"^[ァ-ヺー]+$")


def read_jsonl(path: Path) -> list[dict]:
    """JSONLを読む。"""
    with open(path, encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def to_katakana(text: str) -> str:
    """ひらがなをカタカナに直す。話し言葉の読み（spoken_text_kana）と辞書の読みを同じ字で比べるため。"""
    return "".join(chr(ord(c) + 0x60) if "ぁ" <= c <= "ゖ" else c for c in text)


def build_reading_index(glossary_paths: list[Path]) -> dict[str, set[str]]:
    """辞書の読み（3文字以上のカタカナ）から表記の集合への索引を作る。"""
    index: dict[str, set[str]] = defaultdict(set)
    for path in glossary_paths:
        for entry in read_jsonl(path):
            for reading in entry.get("readings") or [entry.get("reading", "")]:
                if reading and len(reading) >= MIN_COLLISION_READING and KATAKANA.match(reading):
                    index[reading].add(entry["surface"])
    return index


def collision_surfaces(row: dict, reading_index: dict[str, set[str]], max_len: int) -> set[str]:
    """行の話し言葉に読みが現れるが、その行の用語ではない辞書の表記を返す（話していない用語の候補）。"""
    spoken = to_katakana(row.get("spoken_text_kana") or row.get("spoken_text") or "")
    own = set(row.get("terms") or [])
    found: set[str] = set()
    for start in range(len(spoken)):
        for length in range(MIN_COLLISION_READING, max_len + 1):
            surfaces = reading_index.get(spoken[start:start + length])
            if surfaces:
                found |= surfaces - own
    # 正解文に表記がそのまま出る語は、話していない語ではない。
    target = row.get("target_text", "")
    return {s for s in found if s not in target}


def join_context(sentences: list[str]) -> str:
    """文を古い順に改行でつなぎ、推論時と同じく末尾の上限文字数に切る。"""
    return "\n".join(sentences)[-CONTEXT_MAX_CHARS:]


def main() -> None:
    """各行の文脈の候補を作り、`{"id", "related", "collision", "unrelated", "collision_terms"}`の行で書き出す。"""
    parser = argparse.ArgumentParser()
    parser.add_argument("--train", type=Path, required=True)
    parser.add_argument("--glossary", type=Path, nargs="+", required=True, help="衝突を探す辞書（学習の辞書と同じもの）")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--seed", type=int, default=0)
    args = parser.parse_args()
    rng = random.Random(args.seed)

    rows = read_jsonl(args.train)
    # 文脈の文には、用語を正しく書いた正解文を使う（本人が直前に入力した文の代わり）。
    texts = [row["target_text"] for row in rows]
    rows_by_term: dict[str, list[int]] = defaultdict(list)
    for i, row in enumerate(rows):
        for term in set(row.get("terms") or []):
            rows_by_term[term].append(i)
    reading_index = build_reading_index(args.glossary)
    max_len = max(len(reading) for reading in reading_index)

    counts = {"related": 0, "collision": 0}
    with open(args.out, "w", encoding="utf-8") as out:
        for i, row in enumerate(rows):
            record = {"id": row["id"]}
            terms = [t for t in dict.fromkeys(row.get("terms") or []) if len(rows_by_term[t]) > 1]
            if terms:
                term = rng.choice(terms)
                others = [j for j in rows_by_term[term] if j != i]
                picked = rng.sample(others, min(SENTENCES_PER_CONTEXT, len(others)))
                record["related"] = join_context([texts[j] for j in picked])
                record["related_term"] = term
                counts["related"] += 1
            collisions = [s for s in sorted(collision_surfaces(row, reading_index, max_len)) if rows_by_term.get(s)]
            if collisions:
                term = rng.choice(collisions)
                j = rng.choice(rows_by_term[term])
                filler = rng.randrange(len(rows))
                # 用語を含む文を直前（最後）に置き、もう1文は無関係な文にする。
                record["collision"] = join_context([texts[filler], texts[j]])
                record["collision_term"] = term
                counts["collision"] += 1
            record["unrelated"] = join_context([texts[rng.randrange(len(rows))] for _ in range(SENTENCES_PER_CONTEXT)])
            out.write(json.dumps(record, ensure_ascii=False) + "\n")
    print(json.dumps({"rows": len(rows), **counts}, ensure_ascii=False))


if __name__ == "__main__":
    main()

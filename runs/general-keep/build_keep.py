"""一般の話題の文から、整形モデルに「書き換えない」ことを教える学習例と評価例を作る。

整形モデルは技術の話題の文だけで学習しており、一般の話題の文では地名やふつうのカタカナ語を技術用語へ書き換える
（「バルセロナ」→「Vercel」）。カタカナ語を含む一般の文を、正解を元の文のままにした行として足すために使う。
入力は記事ごとの本文（JSONL、`id`・`text`）。出力の欄は、既存の音声の無い学習行（用語なし）と同じにする。
"""
from __future__ import annotations

import argparse
import json
import random
import re
import sys
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "selfcorrection-patterns"))
from build_rules import FILLERS, render  # noqa: E402

# 文として使う長さ（文字数）。短すぎる見出しや、読み上げに長すぎる文を除く。
MIN_LENGTH, MAX_LENGTH = 20, 80
# カタカナ語として数える最短の長さ。地名・人名・外来語を含む文だけを使う。
KATAKANA_WORD = re.compile(r"[ァ-ヴー]{3,}")
# 書き言葉に特有で、話し言葉の入力には現れにくい文字（括弧、引用符、英字、記号）。含む文は使わない。
UNSPOKEN = re.compile(r"[A-Za-zＡ-Ｚａ-ｚ（）()「」『』［］\[\]【】〈〉《》＝=：:;；／/\\|*＊#＃@＠%％&＆〜~→←…・]")
# 文の途中にフィラーを差し込める位置（読点の直後）。
CLAUSE_BREAK = "、"
# フィラーを入れない行の割合。読み上げたままの文でも書き換えないことを教える。
PLAIN_RATIO = 0.4


def load_term_forms(paths: list[Path]) -> list[str]:
    """用語集の表記と読み（3文字以上）を集める。これらを含む文は、正解が用語の英字表記になりうるので使わない。"""
    forms: set[str] = set()
    for path in paths:
        for line in path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            entry = json.loads(line)
            for form in [entry["surface"], *entry.get("readings", [])]:
                if len(form) >= 3:
                    forms.add(form)
    return sorted(forms)


def sentences(text: str) -> list[str]:
    """本文を句点で文に分け、条件に合う文だけを返す。見出しや箇条書きの行は句点が無いので落ちる。"""
    found = []
    for line in text.split("\n"):
        for sentence in re.findall(r"[^。]+。", line):
            sentence = sentence.strip()
            if not MIN_LENGTH <= len(sentence) <= MAX_LENGTH:
                continue
            if UNSPOKEN.search(sentence) or not KATAKANA_WORD.search(sentence):
                continue
            found.append(sentence)
    return found


def with_fillers(sentence: str, rng: random.Random) -> tuple[str, int]:
    """文頭と読点の直後に、フィラーを1〜3個、印（{...}）つきで差し込む。差し込んだ数も返す。"""
    parts = sentence.split(CLAUSE_BREAK)
    # 位置0は文頭、位置kは k 番目の読点の直後。
    positions = list(range(len(parts)))
    chosen = set(rng.sample(positions, min(len(positions), rng.randint(1, 3))))
    out = []
    for index, part in enumerate(parts):
        out.append(f"{{{rng.choice(FILLERS)}}}{CLAUSE_BREAK}{part}" if index in chosen else part)
    return CLAUSE_BREAK.join(out), len(chosen)


def make_row(sentence: str, article_id: str, split: str, number: int, rng: random.Random,
             source: str, id_prefix: str) -> dict:
    """1文から1行を作る。正解は元の文のまま。"""
    plain = rng.random() < PLAIN_RATIO
    marked, fillers = (sentence, 0) if plain else with_fillers(sentence, rng)
    kana, mixed = render(marked)
    prefix = f"{id_prefix}-train" if split == "train" else f"val{id_prefix}"
    return {
        "id": f"{prefix}-{number:05d}", "split": split, "spoken_text": kana, "spoken_text_kana": kana,
        "spoken_text_mixed": mixed, "target_text": sentence, "terms": [], "glossary": [],
        "source": source, "domain": "general", "fillers": fillers,
        "tags": ["no_change"] if plain else [], "usecase": "general-keep", "spoken_marked": marked,
        "est_seconds": round(len(re.sub(r"[、。，．,.!?！？\s]", "", kana)) / 6.0, 1), "article_id": article_id,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--articles", type=Path, required=True)
    parser.add_argument("--glossary", type=Path, nargs="+", required=True)
    parser.add_argument("--out-train", type=Path, required=True)
    parser.add_argument("--out-val", type=Path, required=True)
    parser.add_argument("--train-count", type=int, default=3000)
    parser.add_argument("--val-count", type=int, default=300)
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--source", default="wikipedia-ja-20231101", help="行の source 欄に書く、元の文の出どころ")
    parser.add_argument("--id-prefix", default="keep", help="行の id の頭。元の文の種類ごとに変えて重複を避ける")
    args = parser.parse_args()
    rng = random.Random(args.seed)
    forms = load_term_forms(args.glossary)
    term_pattern = re.compile("|".join(re.escape(form) for form in forms))

    # 記事ごとに1文だけ使う。同じ記事の文が学習と評価の両方に入らないようにし、話題の偏りも抑える。
    candidates: list[tuple[str, str]] = []
    articles = with_term = 0
    with args.articles.open(encoding="utf-8") as source:
        for line in source:
            article = json.loads(line)
            articles += 1
            found = sentences(article["text"])
            clean = [s for s in found if not term_pattern.search(s)]
            with_term += len(found) - len(clean)
            if clean:
                candidates.append((str(article["id"]), rng.choice(clean)))
    seen: set[str] = set()
    unique = [(a, s) for a, s in candidates if not (s in seen or seen.add(s))]
    rng.shuffle(unique)
    need = args.train_count + args.val_count
    if len(unique) < need:
        raise SystemExit(f"候補が足りない: {len(unique)} < {need}")
    val, train = unique[:args.val_count], unique[args.val_count:need]
    for path, split, picked in ((args.out_train, "train", train), (args.out_val, "val-keep", val)):
        rows = [make_row(s, a, split, n, rng, args.source, args.id_prefix) for n, (a, s) in enumerate(picked, 1)]
        path.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8")
    print(json.dumps({"articles": articles, "candidate_articles": len(candidates), "unique_sentences": len(unique),
                      "sentences_dropped_for_terms": with_term, "train_rows": len(train), "val_rows": len(val),
                      "seed": args.seed}, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()

"""ASRの出力（ヒントなし）から、エンジンと同じ候補選びで、正解の用語が整形の候補に入るかを数える。

ASRが用語を英字で書けなくても、読みで書けば辞書の照合で候補に入り、整形モデルが正しい表記に直せる。
主ASRを替える価値があるかは、CERより「正解の語が候補に入る割合」で決まるため、これを測る。
辞書・除く語・候補の上限（`DEFAULT_FORMATTER_MAX_GLOSSARY`）・照合のしきい値は、アプリが引数なしで起動したときの既定と同じにする。

実行例（手元のMac、リポジトリの直下で）：
    PYTHONPATH=src .venv/bin/python scripts/eval/candidate_recall.py haas-q8 kanaria-greedy ...
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from voiceime.engine import select_glossary_with_priority
from voiceime.engine.__main__ import (
    DEFAULT_EXCLUDED_TERMS,
    DEFAULT_FORMATTER_MAX_GLOSSARY,
    _default_glossaries,
)
from voiceime.formatter.glossary import GlossaryIndex, load_glossary, load_term_list

REPO = Path(__file__).resolve().parents[2]
IN_DIR = REPO / "data/asr-kanaria-cohere"


def main(systems: list[str]) -> None:
    """ASRごとに、正解の語のうち候補に入った数と、候補の平均の数を出す。"""
    glossary = load_glossary(*_default_glossaries(), exclude_terms=load_term_list(DEFAULT_EXCLUDED_TERMS))
    index = GlossaryIndex(glossary)
    print("| ASR | 正解の語が候補に入った数 | 候補の平均の数 |")
    print("|---|---:|---:|")
    for system in systems:
        rows = [
            json.loads(line)
            for line in open(IN_DIR / f"{system}.jsonl", encoding="utf-8")
        ]
        rows = [r for r in rows if r["set"].startswith("dev-user") and not r["id"].startswith("dev-user-f")]
        hit = total = n_selected = 0
        for row in rows:
            selected = select_glossary_with_priority(
                row["hypothesis"], glossary, [], DEFAULT_FORMATTER_MAX_GLOSSARY, selection_index=index
            )
            surfaces = {entry.surface.casefold() for entry in selected}
            n_selected += len(selected)
            for term in row["terms"]:
                total += 1
                hit += term.casefold() in surfaces
        print(f"| {system} | {hit}/{total} | {n_selected / len(rows):.1f} |")


if __name__ == "__main__":
    main(sys.argv[1:])

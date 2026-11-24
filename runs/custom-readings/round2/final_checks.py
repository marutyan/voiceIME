"""第2回の学習材料について、件数、仮説の欠け、評価セットとの文・語の重なり、規則読みの混入を数える。

audit_training.py が全件の照合で止まらなかった後に実行する。結果は train-final-checks.json に書く。
"""
from __future__ import annotations

import json
import re
import unicodedata
from collections import Counter

from prepare import NOVEL, VAL, key
from teacher import read
from teacher_round2 import WORK

# 評価専用の集合。学習材料と文が重なってはならない。
EVAL_SETS = ("val-custom", "novel-custom", "add-custom")
TRAIN_SETS = ("train-custom", "add-train")
HYPOTHESES = ("first_pass", "combined_text", "qwen_hypothesis", "asrft_b_hypothesis")
# 頭字語の規則が小書き仮名などを出した読みの一覧。手元で辞書から抜き出して置いたもの。
RULE_ONLY = WORK / "acronym-rule-only.json"


def sentence_key(text: str) -> str:
    """全半角・大小文字・空白と句読点の差を無視して同じ文を見つける。"""
    text = unicodedata.normalize("NFKC", text).casefold()
    return re.sub(r"[\s、。,.!?！？「」『』()（）・:：;；\"']", "", text)


def check(split: str, eval_sentences: dict[str, set[str]], novel_terms: set[str], suspect: set) -> dict:
    """1つの学習集合について、2形式の件数と重なりを数える。"""
    folder = WORK / "train-material" / split
    train = read(folder / "train.jsonl")
    asr = read(folder / "asr-train.jsonl")
    excluded = read(folder / "excluded.jsonl")
    empty = {field: sum(not r[field].strip() for r in train) for field in HYPOTHESES}
    overlaps = {}
    for name, sentences in eval_sentences.items():
        overlaps[name] = sum(sentence_key(r["target_text"]) in sentences for r in train)
    train_terms = {key(t) for r in train for t in (*r["terms"], r["custom"]["surface"])}
    suspect_rows = [r["id"] for r in train if (r["custom"]["surface"], r["custom"]["reading"]) in suspect]
    return {
        "train_rows": len(train), "asr_rows": len(asr), "excluded_rows": len(excluded),
        "excluded_reasons": dict(Counter(r["reason"] for r in excluded)),
        "same_ids": [r["id"] for r in train] == [r["id"] for r in asr],
        "term_types": len({r["custom"]["surface"] for r in train}),
        "forms": dict(Counter(r["custom"].get("form", "custom") for r in train)),
        "empty_hypotheses": empty,
        "sentence_overlap_with": overlaps,
        "test_novel_term_overlap": len(train_terms & novel_terms),
        "rule_only_reading_rows": len(suspect_rows),
        "rule_only_reading_ids": suspect_rows,
    }


def main() -> None:
    """評価セットの文と語を集め、2つの学習集合を検査する。"""
    eval_sentences = {name: {sentence_key(r["target_text"]) for r in read(WORK / f"{name}-input.jsonl")}
                      for name in EVAL_SETS}
    eval_sentences["val"] = {sentence_key(r["target_text"]) for r in read(VAL)}
    eval_sentences["test-novel"] = {sentence_key(r["target_text"]) for r in read(NOVEL)}
    novel_terms = {key(t) for r in read(NOVEL) for t in r["terms"]}
    suspect = {(o["surface"], o["reading"]) for o in json.loads(RULE_ONLY.read_text())}
    result = {split: check(split, eval_sentences, novel_terms, suspect) for split in TRAIN_SETS}
    # add-customの語はadd-trainの語と同じで、文だけを分けている。語の重なりは設計どおりなので数だけ残す。
    add_eval_terms = {key(r["custom"]["surface"]) for r in read(WORK / "add-custom-input.jsonl")}
    add_train_terms = {key(r["custom"]["surface"]) for r in read(WORK / "train-material/add-train/train.jsonl")}
    result["add_custom_terms_also_in_add_train"] = len(add_eval_terms & add_train_terms)
    (WORK / "train-final-checks.json").write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n")
    print(json.dumps({s: {k: v for k, v in r.items() if k != "rule_only_reading_ids"} if isinstance(r, dict) else r
                      for s, r in result.items()}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()

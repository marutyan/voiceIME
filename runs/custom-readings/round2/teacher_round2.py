"""第2回の教師要求を作り、表記とカナの回答だけを採る。"""
from __future__ import annotations

import json
import random
import re
import sys
from pathlib import Path

from teacher import kana, read, request, write
from prepare import key

WORK = Path.home() / "voiceime-work-custom/round2"
BASE = Path.home() / "voiceime-work-asr/data/glossary"
ROOT = Path.home() / "voiceime-work-custom"


def base_rows() -> list[dict]:
    """第1版と第2版の両方を読む。"""
    return [r for name in ("glossary.jsonl", "glossary-v2.jsonl") for r in read(BASE / name)]


def request_batches(stage: str, items: list, batch_size: int, instruction: str, tokens: int) -> None:
    """同じ条件の項目を固定順にまとめる。"""
    rows = []
    for start in range(0, len(items), batch_size):
        batch = items[start:start + batch_size]
        text = "\n".join(f"{i}: " + " / ".join(item) for i, item in enumerate(batch, 1))
        rows.append(request(str(start // batch_size), instruction + "\n" + text, batch, tokens))
    write(WORK / f"{stage}-requests.jsonl", rows)


def response_lines(stage: str):
    """全要求を応答と照合し、打ち切りでない応答の番号付き行を返す。"""
    requests, responses = (read(WORK / f"{stage}-{part}.jsonl") for part in ("requests", "responses"))
    lookup = {r["id"]: r for r in responses}
    if set(lookup) != {r["id"] for r in requests} or len(responses) != len(lookup):
        raise ValueError(f"{stage}: 教師応答のIDが揃っていません")
    for query in requests:
        response = lookup[query["id"]]
        if response["finish_reason"] != "stop":
            continue
        for line in response["text"].splitlines():
            match = re.fullmatch(r"\s*(\d+)\s*[:：]\s*(.+?)\s*", line)
            if match and 1 <= int(match[1]) <= len(query["items"]):
                yield query["items"][int(match[1]) - 1], match[2]


def prepare_requests() -> None:
    """種20語を教師への例示から外し、資料の読みもこの20語と照合して隠す。"""
    raw = [line.split("\t") for line in (ROOT / "seed.tsv").read_text().splitlines() if line.strip()]
    rng = random.Random(0)
    rng.shuffle(raw)
    held, shown = raw[:20], raw[20:]
    held_keys = {key(surface) for surface, _ in held}
    examples = [(surface, readings) for surface, readings in shown]
    sources = read(WORK / "sources/wiki.jsonl")
    existing = {key(row["surface"]) for row in base_rows()}
    picks = [r for r in sources if key(r["surface"]) in existing and key(r["surface"]) not in held_keys
             and "英字の直後" in r.get("evidence", "")]
    dictionary_examples = []
    for source_path in sorted((WORK / "sources").glob("*.jsonl")):
        if source_path.stem.startswith("wdic-") or source_path.stem == "wiki":
            continue
        dictionary_examples.extend(r for r in read(source_path)
                                   if key(r["surface"]) in existing and key(r["surface"]) not in held_keys)
    evidence = rng.sample(picks, min(12, len(picks))) + rng.sample(dictionary_examples, min(12, len(dictionary_examples)))
    examples.extend((r["surface"], r["reading"]) for r in evidence)
    (WORK / "seed-split.json").write_text(json.dumps({"seed":0,"held":held,"seed_examples":shown,
                                                   "source_examples":evidence}, ensure_ascii=False, indent=2)+"\n")
    prompt = ("日本のIT・研究分野の会話で実際に使われる可能性が高い読みを1語最大3件挙げて。"
              "慣習的な頭字語読み、通称、略称、日本語化した発音を含めてよい。"
              "既存の一字読みの繰り返しは避け、根拠のない読みは出さない。"
              "各行を 番号:カタカナ,カタカナ の形式で出し、無ければ省略。説明不要。\n"
              "手本\n" + "\n".join(f"{s}: {r}" for s,r in examples) + "\n対象（表記 / 既存読み）")
    base = {}
    for row in base_rows():
        if re.search("[A-Za-z]", key(row["surface"])):
            base.setdefault(row["surface"], {}).update(dict.fromkeys(row["readings"]))
    request_batches("propose", [[s, ",".join(r)] for s,r in sorted(base.items())], 32, prompt, 1050)


def prepare_verify() -> None:
    """候補ごとに明らかな誤読かを問う。"""
    proposals = {}
    for (surface, _), response in response_lines("propose"):
        for reading in re.split("[,，、]", response)[:3]:
            reading = reading.strip()
            if re.fullmatch("[ァ-ヺー・ ]{2,80}", reading):
                values = proposals.setdefault(surface,{})
                if len(values) < 3:
                    values.setdefault(kana(reading), reading)
    candidates = [[s,r] for s,rs in sorted(proposals.items()) for r in rs.values()]
    write(WORK / "proposals.jsonl", [{"surface":s,"reading":r} for s,r in candidates])
    request_batches("verify", candidates, 40,
        "IT・研究の表記に対する読み候補です。表記の対象と明らかに別のもの、発音として明らかに"
        "間違っているものだけ誤りとしてください。ありうる、判断できない候補は保留です。"
        "各行は 番号:誤り または 番号:保留 だけ。", 750)


def finish() -> None:
    """明示的な棄却を記録する。種の採点には統合前の教師出力を使う。"""
    proposals = read(WORK / "proposals.jsonl")
    reject = {(s,r) for (s,r), judgement in response_lines("verify") if judgement.strip("。. ") == "誤り"}
    accepted = [r for r in proposals if (r["surface"],r["reading"]) not in reject]
    write(WORK / "teacher-accepted.jsonl", accepted)
    lookup = {(key(r["surface"]),kana(r["reading"])) for r in accepted}
    split = json.loads((WORK / "seed-split.json").read_text())
    scores = [{"surface":s,"expected":rs.split(","),"found":[r for r in rs.split(",")
               if (key(s),kana(r)) in lookup]} for s,rs in split["held"]]
    write(WORK / "seed-held-results.jsonl", scores)
    summary = {"proposed":len(proposals),"rejected":len(reject),"accepted":len(accepted),
               "held_words":len(scores),"held_words_hit":sum(bool(r["found"]) for r in scores),
               "held_readings":sum(len(r["expected"]) for r in scores),
               "held_readings_hit":sum(len(r["found"]) for r in scores)}
    (WORK / "teacher-summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2)+"\n")


if __name__ == "__main__":
    {"prepare":prepare_requests, "verify":prepare_verify, "finish":finish}[sys.argv[1]]()

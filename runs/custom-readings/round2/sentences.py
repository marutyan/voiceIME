"""新しい用語の音声化用の短い文を教師に求め、評価と学習を分ける。"""
from __future__ import annotations

import hashlib
import json
import random
import re
import subprocess
import sys
from collections import Counter, defaultdict
from pathlib import Path

from prepare import key
from sentence_prompts import USECASES
from teacher import kana, read, write
from teacher_round2 import WORK, request_batches, response_lines

# 6枠の1番を評価予約し、2〜3番を初回学習、4〜6番を追加学習とする。
USES = tuple(USECASES)
MARKER = "【語】"
VOICES = Path.home() / "voiceime-work-tts/datagen/tts/voices.json"


def checked_sentence(text: str) -> str | None:
    """教師文の対象位置が1箇所で、他の英字語が混ざらないことを確かめる。"""
    text = text.strip(" \"「」")
    if text.count(MARKER) == 1 and 12 <= len(text) <= 75 and not re.search("[a-z]", key(text)):
        return text
    return None


def uses(surface: str) -> list[str]:
    """用語ごとに用途の順序を固定し、同じ用途への偏りを弱める。"""
    order = list(USES)
    random.Random(int.from_bytes(hashlib.sha256(surface.encode()).digest()[:8], "big")).shuffle(order)
    return order[:6]


def prepare() -> None:
    """表記と意味の根拠を添えて、用途別に6文を要求する。"""
    additions = read(WORK / "glossary-v3-additions.jsonl")
    items = [[r["surface"], ",".join(uses(r["surface"])),
              re.sub(r"https?://\S+", "", r["evidence"][0]["evidence"])[:90]] for r in additions]
    request_batches("sentences", items, 10,
        "ITの技術用語を実際に使う場面の自然な日本語の短文を、各語について用途順に6つ作ってください。"
        "対象語を文中に1回だけ入れ、その箇所は実際の英字の代わりに「【語】」と書く。"
        "他の英字、別の製品名や略語、固有名詞、フィラー、改行は入れない。"
        "1文は15〜55字で、実用の話題を変えてください。公開資料の文章は写さない。"
        "用途=" + "、".join(f"{k}は{v}" for k,v in USECASES.items()) +
        "。出力は入力ごとに 番号:文1｜文2｜文3｜文4｜文5｜文6 のみ。", 2500)


def parsed() -> dict[str, dict[int, str]]:
    """文の数、対象語の位置、英字の混入、重複を確認する。"""
    result = defaultdict(dict)
    for (surface, _, _), text in response_lines("sentences"):
        for slot, part in enumerate(re.split("[｜|]", text)[:6], 1):
            if (accepted := checked_sentence(part)) and accepted not in result[surface].values():
                result[surface].setdefault(slot, accepted)
    return result


def repair() -> None:
    """欠けた枠だけに、用途を固定した新しい短文を要求する。"""
    data = parsed()
    items = [[r["surface"], str(slot), uses(r["surface"])[slot-1]]
             for r in read(WORK / "glossary-v3-additions.jsonl")
             for slot in range(1,7) if slot not in data[r["surface"]]]
    request_batches("repair", items, 24,
        "指定されたIT用語を使う普通の短い日本語の文を、用途に従い一行につき一文作る。"
        "語の位置に【語】を一度だけ書く。ほかに英字、製品名、人名を出さない。"
        "回答は番号:短文だけで、12〜65文字。", 1600)


def row_for(surface: str, pronunciation: str, text: str, slot: int, mode: str,
            vocabulary: dict, evaluation: bool) -> dict:
    """タグ、話者、正解表記と、用語区間を含むTTSの標準行を作る。"""
    tag = hashlib.sha256(surface.encode()).hexdigest()[:16]
    split = "test-synth" if evaluation else "train"
    pool = [r["speaker"] for r in vocabulary["voices"]
            if r["use"] == ("test-synth" if evaluation else "train-val")]
    speaker = pool[int(tag,16) % len(pool)]
    left, right = text.split(MARKER)
    read_text = left + pronunciation + right
    target = left + surface + right
    return {
        "id":f"add-r2-{tag}-{slot}-{mode}", "split":split,
        "speaker":speaker,"source":"synthetic-tts-ja",
        "spoken_marked":left+f"[[{surface}|{pronunciation}]]"+right,
        "spoken_text":read_text,"spoken_text_kana":read_text,"spoken_text_mixed":read_text,
        "target_text":target,"terms":[surface],"glossary":[{"surface":surface,"readings":[pronunciation]}],
        "usecase":uses(surface)[slot-1],
        "custom":{"source_id":f"add-r2-{tag}-{slot}","surface":surface,"reading":pronunciation,
                  "form":mode,"context":{"ja":[left,right],"multi":[left,right]}},
    }


def finish() -> None:
    """評価文の組を固定し、残りの文の通常読みと慣習読みを出す。"""
    calls = parsed()
    if (WORK / "repair-responses.jsonl").exists():
        for (surface, index, _), part in response_lines("repair"):
            if (accepted := checked_sentence(part)) and accepted not in calls[surface].values():
                calls[surface].setdefault(int(index), accepted)
    pronunciations = {r["surface"]:r for r in read(WORK / "pronunciations.jsonl") if r["new"]}
    available = sorted(s for s in pronunciations if 1 in calls[s])
    selected_eval = set(random.Random(0).sample(available, min(500,len(available))))
    voice_rows = {"voices":json.loads(VOICES.read_text())}
    eval_rows, train_rows = [], []
    for surface, values in sorted(pronunciations.items()):
        for slot, sentence in sorted(calls[surface].items()):
            if surface in selected_eval and slot == 1:
                eval_rows.append(row_for(surface, values["reading"], sentence, slot, "custom", voice_rows, True))
            else:
                modes = [("custom", values["reading"])]
                if kana(values["regular"]) != kana(values["reading"]):
                    modes.append(("regular", values["regular"]))
                else:
                    modes = [("shared", values["reading"])]
                train_rows.extend(row_for(surface, reading, sentence, slot, mode, voice_rows, False)
                                  for mode,reading in modes)
    write(WORK / "add-custom-input.jsonl", eval_rows)
    write(WORK / "add-train-input.jsonl", train_rows)
    summary = {"added_terms":len(pronunciations),"valid_sentences":sum(map(len,calls.values())),
               "terms_with_six_sentences":sum(len(v) == 6 for v in calls.values()),
               "eval_rows":len(eval_rows),"train_audio_rows":len(train_rows),
               "train_sentences":len({r["custom"]["source_id"] for r in train_rows}),
               "train_with_two_readings":sum(r["custom"]["form"] == "regular" for r in train_rows),
               "train_shared_reading_rows":sum(r["custom"]["form"] == "shared" for r in train_rows)}
    (WORK / "sentence-summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2)+"\n")
    print(summary, flush=True)
    # 既存valだけで1,000文に足りない場合は、同じ教師の稼働中に学習済み語を補う。
    cpu_python = Path.home() / "voiceime-work-asr/.venv/bin/python"
    subprocess.run([str(cpu_python), __file__, "val-support"], check=True)


def val_support() -> None:
    """学習済み語でvalの不足を補い、元の文と合計して1語3文までに抑える。"""
    import asyncio
    from audio_round2 import val_plan
    from client import run

    original, _, aliases = val_plan()
    missing = 1000 - len(original)
    if missing <= 0:
        write(WORK / "val-supplement.jsonl", [])
        return
    counts = Counter(key(row["custom"]["surface"]) for row in original)
    raw = [r for r in read(WORK / "pronunciations.jsonl") if not r["new"] and r["surface"] in aliases]
    key_order = random.Random(0)
    key_order.shuffle(raw)
    items = [[r["surface"], r["reading"], use] for offset in range(3)
             for r in raw if counts[key(r["surface"])] + offset < 3
             for use in [uses(r["surface"])[offset]]]
    inputs = items[: max(missing + 200, int(missing * 1.35))]
    request_batches("val-support", inputs, 28,
        "学習済みのIT用語を使う自然な短い日本語の文を用途に従って書いてください。"
        "対象語の位置ちょうど1箇所に【語】と書く。対象のほかに英字、人名、製品名を入れない。"
        "各行は 番号:短文 だけ。15〜55字。", 1500)
    if inputs:
        asyncio.run(run(WORK / "val-support-requests.jsonl", WORK / "val-support-responses.jsonl",
                        "http://127.0.0.1:18771/v1", "custom-teacher", concurrency=96, retries=2, timeout=240))
    voice_rows = {"voices":json.loads(VOICES.read_text())}
    candidates = [] if not inputs else response_lines("val-support")
    chosen = []
    pairs = {(r["target_text"], key(r["custom"]["surface"])) for r in original}
    for (surface, reading, use), part in candidates:
        k = key(surface)
        if counts[k] >= 3 or not (accepted := checked_sentence(part)):
            continue
        sample = row_for(surface, reading, accepted, uses(surface).index(use)+1, "custom", voice_rows, False)
        pair = (sample["target_text"], k)
        if pair in pairs:
            continue
        pairs.add(pair)
        counts[k] += 1
        sample["id"] = sample["id"].replace("add-r2-", "val-support-r2-", 1)
        sample["custom"]["source_id"] = sample["custom"]["source_id"].replace("add-r2-", "val-support-r2-", 1)
        sample["split"] = "val"
        chosen.append(sample)
        if len(chosen) == missing:
            break
    write(WORK / "val-supplement.jsonl",chosen)
    print(f"val補充 {len(chosen)}/{missing}", flush=True)


if __name__ == "__main__":
    {"prepare":prepare, "repair":repair, "finish":finish, "val-support":val_support}[sys.argv[1]]()

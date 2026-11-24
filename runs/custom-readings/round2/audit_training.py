"""第2回の学習材料2形式を、計画・音声・3種のASR結果と照合する。"""
from __future__ import annotations

import json
import wave
from collections import Counter
from pathlib import Path

from prepare import NOVEL, file_hash, heldout_pattern, key
from teacher import read
from teacher_round2 import WORK

# 学習に出すASR入力。Haasの採否後は条件D用に加える。
HYPOTHESES = {
    "first-pass":"first_pass",
    "segment-merge":"combined_text",
    "qwen06-hypothesis":"qwen_hypothesis",
    "asrft-b-hypothesis":"asrft_b_hypothesis",
}


def indexed(path: Path) -> dict:
    """IDの一致を確認できるように読み、重複を拒む。"""
    rows = read(path)
    records = {r["id"]:r for r in rows}
    if len(records) != len(rows):
        raise ValueError(f"IDが重複: {path}")
    return records


def audit(split: str, eval_rows: list[dict], novel: set[str]) -> dict:
    """文・語の分離、音声形式、正解とASRごとのIDを全件確認する。"""
    dest = WORK / "train-material" / split
    tts = WORK / "tts" / split
    asr = WORK / "asr" / split
    plan = indexed(WORK / f"{split}-input.jsonl")
    manifest = indexed(tts / "manifest.jsonl")
    standard = indexed(asr / "combined.jsonl")
    adapted = indexed(asr / "asrft/predictions.jsonl")
    train = indexed(dest / "train.jsonl")
    audio_train = indexed(dest / "asr-train.jsonl")
    omitted = indexed(dest / "excluded.jsonl")
    if set(manifest) != set(standard) or set(manifest) != set(adapted) or not set(manifest) <= set(plan):
        raise ValueError(f"{split}: TTSとASRの対象IDが不一致")
    if set(train) != set(audio_train) or (set(train) | set(omitted)) != set(manifest) or set(train) & set(omitted):
        raise ValueError(f"{split}: 学習・除外・生成済み音声の仕分けが不一致")
    for filename, field in HYPOTHESES.items():
        if read(dest / f"{filename}.jsonl") != [{"id":i,"hyp":r[field]} for i,r in train.items()]:
            raise ValueError(f"{split}: 学習行と{filename}の内容が不一致")
    if read(dest / "formatter-glossary.jsonl") != [{"id":i,"glossary":r["glossary"]} for i,r in train.items()]:
        raise ValueError(f"{split}: 学習行と用語一覧の内容が不一致")

    pattern = heldout_pattern(novel)
    reserved_ids = {r["custom"]["source_id"] for r in eval_rows}
    reserved_pairs = {(r["target_text"],key(r["custom"]["surface"])) for r in eval_rows}
    terms, forms = Counter(), Counter()
    duration = 0.0
    for i,row in train.items():
        truth = plan[i]
        meta = truth["custom"]
        surface = key(meta["surface"])
        term = meta["surface"]
        terms[surface] += 1
        forms[meta.get("form","custom")] += 1
        if row["source_id"] in reserved_ids or (row["target_text"],surface) in reserved_pairs:
            raise ValueError(f"{i}: 評価文が含まれている")
        if row["target_text"] != truth["target_text"] or row["terms"] != truth["terms"] or term not in row["target_text"]:
            raise ValueError(f"{i}: 正解の用語か文が変化")
        if any(row[k] != manifest[i][k] for k in ("spoken_text","spoken_marked")):
            raise ValueError(f"{i}: 条件Dで参照する発話文が一致しません")
        if any(key(value) in novel for value in row["terms"]) or any(key(e["surface"]) in novel for e in row["glossary"]):
            raise ValueError(f"{i}: test-novel語が正解か用語一覧に含まれている")
        expected = {
            "first_pass":standard[i]["first_pass"],"combined_text":standard[i]["custom"]["combined_text"],
            "qwen_hypothesis":standard[i]["qwen_hypothesis"],"asrft_b_hypothesis":adapted[i]["hyp"],
        }
        counterpart = audio_train[i]
        if any(row[field] != value or counterpart[field] != value for field,value in expected.items()):
            raise ValueError(f"{i}: 保存済みのASR結果と不一致")
        text = term.join(meta["context"]["multi"])
        if counterpart["text"] != text or any(pattern.search(key(s)) for s in (text,row["target_text"],*expected.values())):
            raise ValueError(f"{i}: 書き起こしの表記かtest-novelの分離を検査できません")
        audio = Path(counterpart["audio"])
        if audio != tts / manifest[i]["audio_path"] or not audio.is_relative_to(tts):
            raise ValueError(f"{i}: 音声パスの出所が異なる")
        with wave.open(str(audio)) as sample:
            if (sample.getframerate(),sample.getnchannels(),sample.getsampwidth()) != (16000,1,2):
                raise ValueError(f"{i}: TTS音声の形式が異なる")
            duration += sample.getnframes()/sample.getframerate()

    if split == "train-custom" and (len(train) > 40_000 or max(terms.values(),default=0) > 8):
        raise ValueError("既存用語の4万文または1語8文の上限を超過")
    return {"planned":len(plan),"tts_and_three_asr":len(manifest),"tts_missing":len(plan)-len(manifest),
            "kept":len(train),"excluded":len(omitted),"term_types":len(terms),"forms":dict(forms),
            "duration_hours":duration/3600,"sha256":{f:file_hash(dest/f) for f in ("train.jsonl","asr-train.jsonl")}}


if __name__ == "__main__":
    evaluated = [r for split in ("val-custom","novel-custom","add-custom")
                 for r in read(WORK / f"{split}-input.jsonl")]
    novel = {key(t) for r in read(NOVEL) for t in r["terms"]}
    summary = {"evaluation_pairs_checked":len(evaluated),"test_novel_terms_checked":len(novel),
               "splits":{name:audit(name,evaluated,novel) for name in ("train-custom","add-train")}}
    content = json.dumps(summary,ensure_ascii=False,indent=2)+"\n"
    (WORK / "train-audit.json").write_text(content)
    print(content,flush=True)

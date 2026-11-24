"""確定済みの評価文を保ち、教師文の欠けた学習枠を埋める。"""
from __future__ import annotations

import json
import re
import sys
import unicodedata

from prepare import key
from sentences import MARKER, VOICES, checked_sentence, row_for, uses
from teacher import kana, read, write
from teacher_round2 import WORK, request_batches, response_lines

# 先頭枠を含めた計6枠。既存の学習音声・評価文のIDを保持する。
SUPPLEMENT_STAGES = ("train-fill", "train-fill-2", "train-fill-3", "train-fill-4")
FIRST_PLAN = WORK / "add-train-original-input.jsonl"

# 教師文に残った周囲の技術略語を日本語へ置き換え、対象語だけを英字に保つ。
CONTEXT_WORDS = {
    "pom.xml": "ポムファイル", "pom": "ポム", "APIキー": "接続用のキー",
    "API連携": "外部連携", "API仕様": "外部連携の仕様", "API制限": "外部連携の制限",
    "APIエンドポイント": "接続先", "最新OS": "最新の基本ソフト",
    "API": "外部連携", "UI": "操作画面", "OS": "基本ソフト",
}
CONTEXT_PATTERN = re.compile("|".join(map(re.escape, CONTEXT_WORDS)))


def normalize_marker(text: str, surface: str) -> str | None:
    """教師が対象語を一度だけ原表記で出した場合は、位置の印へ戻す。"""
    if MARKER in text:
        return checked_sentence(text)
    text, surface = (unicodedata.normalize("NFKC", value) for value in (text, surface))
    spelling = re.escape(surface)
    tagged = list(re.finditer(f"【{spelling}】", text, re.IGNORECASE))
    matches = tagged or list(re.finditer(
        rf"(?<![A-Za-z0-9_]){spelling}(?![A-Za-z0-9_])", text, re.IGNORECASE))
    if len(matches) != 1:
        return None
    start, end = matches[0].span()
    return checked_sentence(text[:start] + MARKER + text[end:])


def source_sentences():
    """既存の教師応答から、まだ採っていない整形可能な短文を順番に得る。"""
    for (surface, _, _), text in response_lines("sentences"):
        for slot, value in enumerate(re.split("[｜|]", text)[:6], 1):
            yield surface, slot, value
    for stage in ("repair", *SUPPLEMENT_STAGES):
        answer = WORK / f"{stage}-responses.jsonl"
        queries = WORK / f"{stage}-requests.jsonl"
        # 中断した追加要求は、次回も同じIDで送信し終えるまで回収に含めない。
        if answer.is_file() and queries.is_file() and (
            {r["id"] for r in read(answer)} == {r["id"] for r in read(queries)}
        ):
            for (surface, slot, *_), value in response_lines(stage):
                yield surface, int(slot), value


def recover(cleanup: bool = False) -> tuple[list[dict], list[list[str]], dict]:
    """確定済みの各枠と照合し、訓練に使える教師文だけを追加する。"""
    baseline = read(FIRST_PLAN if FIRST_PLAN.exists() else WORK / "add-train-input.jsonl")
    reserved = read(WORK / "add-custom-input.jsonl")
    pronunciation = {r["surface"]:r for r in read(WORK / "pronunciations.jsonl") if r["new"]}
    used = {s:{} for s in pronunciation}
    for row in baseline + reserved:
        provenance = row["custom"]
        surface = provenance["surface"]
        slot = int(provenance["source_id"].rsplit("-",1)[1])
        display = MARKER.join(provenance["context"]["ja"])
        if used[surface].setdefault(slot, display) != display:
            raise ValueError("同じ用語・枠に異なる文が入っています")
    voices = {"voices":json.loads(VOICES.read_text())}
    appended = []
    replacements = []
    proposals = list(source_sentences())
    for allow_cleanup in ((False, True) if cleanup else (False,)):
        for surface, slot, value in proposals:
            if surface not in pronunciation or slot not in range(1,7) or slot in used[surface]:
                continue
            text = value
            if allow_cleanup and MARKER in value:
                if kana(pronunciation[surface]["reading"]) in kana(value.replace(MARKER,"")):
                    continue
                text = CONTEXT_PATTERN.sub(lambda match:CONTEXT_WORDS[match[0]],value)
            sentence = normalize_marker(text, surface)
            if sentence is None or key(sentence) in {key(s) for s in used[surface].values()}:
                continue
            used[surface][slot] = sentence
            info = pronunciation[surface]
            forms = ([("shared",info["reading"])] if kana(info["reading"]) == kana(info["regular"])
                     else [("custom",info["reading"]),("regular",info["regular"])])
            appended.extend(row_for(surface, reading, sentence, slot, form, voices, False)
                            for form, reading in forms)
            if text != value:
                replacements.append({"surface":surface,"slot":slot,"before":value,"after":text})
    missing = [[surface, str(slot), uses(surface)[slot-1],
                "／".join(words.values())] for surface, words in sorted(used.items())
               for slot in range(1,7) if slot not in words]
    all_rows = baseline + appended
    reserved_ids = {r["custom"]["source_id"] for r in reserved}
    reserved_pairs = {(r["target_text"],key(r["custom"]["surface"])) for r in reserved}
    if any(r["custom"]["source_id"] in reserved_ids
           or (r["target_text"],key(r["custom"]["surface"])) in reserved_pairs for r in all_rows):
        raise ValueError("追加した学習文が確定済みの評価文と重なっています")
    if len({r["id"] for r in all_rows}) != len(all_rows):
        raise ValueError("追加した音声のIDが重複しました")
    counts = {"terms":len(used),"eval_sentences":len(reserved),"train_audio_rows":len(all_rows),
              "train_sentences":len({r["custom"]["source_id"] for r in all_rows}),
              "added_train_audio_rows":len(appended),
              "context_cleanup":replacements,
              "remaining_sentence_slots":len(missing),
              "terms_with_six_sentences":sum(len(rows)==6 for rows in used.values())}
    return all_rows, missing, counts


def main() -> None:
    """CPU回収の計数、教師への追加要求、学習入力の確定を分けて実行する。"""
    command = sys.argv[1]
    if command == "stages":
        print(*SUPPLEMENT_STAGES, sep="\n")
        return
    all_rows, missing, stats = recover(cleanup=command == "apply")
    if command in SUPPLEMENT_STAGES:
        request_batches(command, missing, 12,
            "各行のIT用語を用いた短い日本語の用例を、指定の用途に沿って1文作る。"
            "既にある用例とは違う内容にする。用語を入れる位置を【語】だけで示し、"
            "他の英字は書かない。例「手元の検証で【語】の動きを確認します。」"
            "回答は 番号:短文 だけ。", 1300)
    elif command == "apply":
        existing = read(WORK / "add-train-input.jsonl")
        if all_rows[:len(existing)] != existing:
            raise ValueError("確定済みの学習入力を変更できません")
        if (WORK / "tts/add-train").exists() or (WORK / "asr/add-train").exists():
            raise ValueError("追加語の音声生成が始まっています")
        if not FIRST_PLAN.exists():
            write(FIRST_PLAN,existing)
        write(WORK / "add-train-input.jsonl",all_rows)
    elif command != "count":
        raise ValueError(f"不明な処理: {command}")
    (WORK / f"train-recovery-{command}.json").write_text(json.dumps(stats,ensure_ascii=False,indent=2)+"\n")
    print(stats,flush=True)


if __name__ == "__main__":
    main()

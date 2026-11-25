"""選び方を変えてHaasへのヒントが変わった発話だけ、2回目の認識と区間の採否をやり直す（専用評価3集合）。

F3-customの rerun_haas.py と同じ規則（ヒントは一覧の先頭16語の「表記=先頭の読み」、Haas初回とQwenの文は保存済み）。
第2回の保存済みのヒントと同じ行は保存済みの採否後の文を、F3-customの再認識と同じヒントの行はその結果を使い、
残りの（発話, ヒント）の組だけを認識する。`--plan` はGPUを使わず、認識する組の数だけを数える。
通常のvalとtest-novelの本評価は、F3-customの評価と同じく保存済みの採否後の文を固定する。ここでは参考の測定として、
4条件すべての行を各条件のヒントで認識し直した文も作る（保存済みの文は元の辞書のヒントで作られており、混ぜると条件がそろわないため）。
"""
from __future__ import annotations

import json
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor

from check_selection import regular_inputs
from f3_common import DATA as F3_DATA, HOME, ROUND2, read, write
from sel_common import CUSTOM_SETS, DATA, RULES, selection

WORKERS = 8
# 再認識の揺れを測る対照の行数（集合ごと）。
CONTROL = 100
REGULAR = ("val", "test-novel")
# 通常文の合成音声（第2回の2パス認識 multiasr_runner.py と同じ置き場所）。
REGULAR_AUDIO = {
    "val": HOME / "voiceime-work-qwenasr/exp-2026-11-21-qwen3asr-e2e/data/tts/val",
    "test-novel": HOME / "voiceime-work-tts/outputs/r3-test-novel-20261122",
}


def sources(name: str) -> tuple[dict, dict, dict]:
    """行ごとの第2回の保存（ヒント・採否後の文）と、F3-customの再認識の結果。"""
    saved = {r["id"]: r for r in read(ROUND2 / "asr" / name / "combined.jsonl")}
    f3 = {r["id"]: r for r in read(F3_DATA / "haas-rerun" / f"{name}.jsonl")}
    chosen = {rule: {r["id"]: r["hints"] for r in read(DATA / "selection" / rule / f"{name}.jsonl")} for rule in RULES}
    return saved, f3, chosen


def plan(name: str) -> tuple[list[tuple[str, list[dict]]], dict]:
    """再認識が要る（発話, ヒント）の組と、条件ごとの内訳。"""
    saved, f3, chosen = sources(name)
    todo: dict[tuple[str, str], list[dict]] = {}
    counts = {}
    for rule, hints_by_id in chosen.items():
        c = {"same_as_round2": 0, "reuse_f3_rerun": 0, "rerun": 0}
        for sample_id, hints in hints_by_id.items():
            if hints == saved[sample_id]["custom"]["hints"]:
                c["same_as_round2"] += 1
            elif sample_id in f3 and f3[sample_id]["hints"] == hints:
                c["reuse_f3_rerun"] += 1
            else:
                c["rerun"] += 1
                todo[(sample_id, json.dumps(hints, ensure_ascii=False))] = hints
        counts[rule] = c
    return [(i, h) for (i, _), h in todo.items()], counts


def decode(part: list[dict]) -> list[dict]:
    """1つのworkerで割り当てた行を認識し、確実に停止する。"""
    import train_pipeline as prior_asr
    from voiceime.asr.base import Term, load_audio
    from voiceime.engine import merge_two_pass_text

    class NamedSpeechWorker(prior_asr.SpeechWorker):
        """第2回と同じspeech.cppのworkerを、この実験のプロセス名で起動する。"""

        def __init__(self, threads: int) -> None:
            self.process = subprocess.Popen(
                ["voiceime-select-haas-worker", "worker", str(prior_asr.SPEECH_MODEL), "--device", "gpu",
                 "--threads", str(threads), "--no-warmup", "--decode-on-cpu"],
                executable=str(prior_asr.SPEECH), stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=None,
                text=True, encoding="utf-8", bufsize=1,
            )
            self.next_id = 0
            ready = self._read_message()
            if ready.get("type") != "ready":
                raise RuntimeError(f"speech.cpp workerの起動応答が不正: {ready}")

    worker = NamedSpeechWorker(2)
    try:
        results = []
        for item in part:
            terms = [Term(t["surface"], t["reading"]) for t in item["hints"]]
            if terms:
                second = worker.transcribe(load_audio(item["audio"]), terms).text
            else:
                # 第2回と同じく、ヒントが無ければ2回目は初回の文と同じにする。
                second = item["first_pass"]
            merged = merge_two_pass_text(item["first_pass"], second, item["entries"]).text
            results.append({"id": item["id"], "hints": item["hints"], "second_pass": second, "combined_text": merged})
        return results
    finally:
        worker.close()


def sources_of(name: str) -> tuple[dict, dict]:
    """発話ごとの音声と、Haas初回の文。通常文はF3-customの一覧の選択と同じ初回の文を使う。"""
    if name in REGULAR:
        tts = REGULAR_AUDIO[name]
        audio = {r["id"]: tts / r["audio_path"] for r in read(tts / "manifest.jsonl")}
        first = {i: text.split("\n", 1)[0] for i, text in regular_inputs(name)}
        return audio, first
    tts = ROUND2 / "tts" / name
    audio = {r["id"]: tts / r["audio_path"] for r in read(tts / "manifest.jsonl")}
    first = {r["id"]: r["first_pass"] for r in read(ROUND2 / "asr" / name / "combined.jsonl")}
    return audio, first


def run(name: str, todo: list[tuple[str, list[dict]]]) -> list[dict]:
    """組ごとに音声・初回の文・採否に使う語を揃え、WORKERS本のworkerで認識する。"""
    by_surface = {e.surface: e for e in selection(name, RULES["current"]).entries}
    audio, first = sources_of(name)
    items = [{"id": i, "audio": audio[i], "first_pass": first[i], "hints": hints,
              "entries": [by_surface[t["surface"]] for t in hints]} for i, hints in todo]
    if not items:
        return []
    count = max(1, min(WORKERS, len(items)))
    with ThreadPoolExecutor(max_workers=count) as pool:
        grouped = list(pool.map(decode, (items[i::count] for i in range(count))))
    return [r for group in grouped for r in group]


def plan_regular(name: str) -> list[tuple[str, list[dict]]]:
    """参考の測定：通常文は4条件すべての行を、その条件のヒントで認識し直す（重複する組は1回）。"""
    todo: dict[tuple[str, str], list[dict]] = {}
    for rule in RULES:
        for r in read(DATA / "selection" / rule / f"{name}.jsonl"):
            todo[(r["id"], json.dumps(r["hints"], ensure_ascii=False))] = r["hints"]
    return [(i, h) for (i, _), h in todo.items()]


def recognize_missing(name: str, path, todo: list[tuple[str, list[dict]]]) -> None:
    """保存済みの結果に無い（発話, ヒント）の組だけを認識し、後ろに足して保存する（条件を後から足した場合）。"""
    rows = read(path) if path.exists() else []
    done = {(r["id"], json.dumps(r["hints"], ensure_ascii=False)) for r in rows}
    missing = [(i, h) for i, h in todo if (i, json.dumps(h, ensure_ascii=False)) not in done]
    if missing or not path.exists():
        write(path, rows + run(name, missing))


def main() -> None:
    """集合ごとに計画を数え、`--plan` でなければ再認識して data/haas-rerun/<集合>.jsonl へ保存する。"""
    only_plan = "--plan" in sys.argv
    out = DATA / "haas-rerun"
    out.mkdir(parents=True, exist_ok=True)
    summary = {}
    for name in CUSTOM_SETS:
        todo, counts = plan(name)
        summary[name] = {"by_rule": counts, "unique_pairs": len(todo)}
        print(name, summary[name], flush=True)
        if only_plan:
            continue
        path = out / f"{name}.jsonl"
        recognize_missing(name, path, todo)
        summary[name]["recognized"] = len(read(path))
        # 対照：第2回と同じヒントで先頭CONTROL行を認識し直し、保存済みの採否後の文と一致する割合を見る（再認識の揺れ）。
        control_path = out / f"control-{name}.jsonl"
        saved = {r["id"]: r for r in read(ROUND2 / "asr" / name / "combined.jsonl")}
        saved_text = {r["id"]: r["hyp"] for r in read(ROUND2 / "evaluation" / name / "custom-combined_text.jsonl")}
        if not control_path.exists():
            control = [(i, r["custom"]["hints"]) for i, r in saved.items() if r["custom"]["hints"]][:CONTROL]
            write(control_path, run(name, control))
        control_rows = read(control_path)
        summary[name]["control"] = {"rows": len(control_rows),
                                    "same_as_saved": sum(r["combined_text"] == saved_text[r["id"]] for r in control_rows)}
    for name in REGULAR:
        todo = plan_regular(name)
        summary[name] = {"unique_pairs": len(todo)}
        print(name, summary[name], flush=True)
        if only_plan:
            continue
        path = out / f"{name}.jsonl"
        recognize_missing(name, path, todo)
        summary[name]["recognized"] = len(read(path))
    (DATA / ("haas-rerun-plan.json" if only_plan else "haas-rerun-summary.json")).write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n")


if __name__ == "__main__":
    main()

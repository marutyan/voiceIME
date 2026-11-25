"""Gemma 4 E2B の学習・評価に使う「音声＋用語の一覧 → 正解文」の材料を作り、音声の有無と長さを監査する。GPUは使わない。

学習：F3b-sub の学習行（111,528行）のうち、合成音声がある行（実ASRの入力と selector の一覧を持つ82,086行）だけを使う。
音声は各合成の manifest から行IDで引き、manifest の spoken_text が学習行と同じことを確かめる。
評価：今の評価（F3の辞書、上限48、保存済みの一覧）と同じ一覧と、各評価集合の合成音声を行IDで結ぶ。
出力：data/train.jsonl、data/internal-val.jsonl、data/eval/<集合>.jsonl、data/audit.json。
"""
from __future__ import annotations

import json
import statistics
import sys
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import soundfile

HOME = Path.home()
WORK = HOME / "voiceime-work-gemma"
F3B_SUB = HOME / "voiceime-work-f3b/data/F3b-sub"
F3 = HOME / "voiceime-work-f3custom"
FR3 = HOME / "voiceime-work-fr3"
TTS = HOME / "voiceime-work-tts/outputs"
QWENASR_TTS = HOME / "voiceime-work-qwenasr/exp-2026-11-21-qwen3asr-e2e/data/tts"
ROUND2 = HOME / "voiceime-work-custom/round2"
# 学習行の音声を持つ合成の manifest。前にあるものを優先し、同じIDが複数にあれば spoken_text が一致するものを使う。
TRAIN_MANIFESTS = (
    TTS / "r3-train-20261122/manifest.jsonl",
    TTS / "r3-audio-topup-20261123/manifest.jsonl",
    QWENASR_TTS / "train/manifest.jsonl",
    TTS / "qwenasr-train-missing-20261122-8b2ccc9a-all/manifest.jsonl",
    ROUND2 / "tts/train-custom/manifest.jsonl",
    ROUND2 / "tts/add-train/manifest.jsonl",
)
# 評価集合ごとの音声つき manifest。採点の manifest（jobs.json）と行IDと正解文が一致することを確かめる。
EVAL_AUDIO = {
    "val": QWENASR_TTS / "val/manifest.jsonl",
    "test-novel": TTS / "r3-test-novel-20261122/manifest.jsonl",
    "val-custom": ROUND2 / "tts/val-custom/manifest.jsonl",
    "novel-custom": ROUND2 / "tts/novel-custom/manifest.jsonl",
    "add-custom": ROUND2 / "tts/add-custom/manifest.jsonl",
}
# 内部val（best の選択用）：今の整形モデルの学習と同じ val-select（val の970行）と、その学習で使った一覧（上限20）。
INTERNAL_VAL = FR3 / "inputs/val-select.jsonl"
INTERNAL_VAL_GLOSSARY = FR3 / "inputs/d-multiasr-20261123/val-runs/formatter-glossary.jsonl"
# 公式の手引きの上限（1件30秒）。超える行は切ると正解文と合わなくなるので学習から除く。
MAX_SECONDS = 30.0
# 学習行から材料へ写す欄。一覧の作り方（selector の一覧＋無作為の語）と正解文の規則は学習コードで当てる。
KEEP = ("target_text", "terms", "glossary", "spoken_text_kana", "spoken_text", "cue_rewrite", "katakana_terms", "tags", "f3_set")


def read(path: Path) -> list[dict]:
    """JSONLを順序どおりに読む。"""
    with path.open(encoding="utf-8") as source:
        return [json.loads(line) for line in source if line.strip()]


def write(path: Path, rows: list[dict]) -> None:
    """JSONLを1行1件で書く。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as sink:
        for row in rows:
            sink.write(json.dumps(row, ensure_ascii=False) + "\n")


def audio_index(manifests) -> dict[str, list[tuple[str, str]]]:
    """行ID → [(音声の絶対パス, manifest の spoken_text)] を作る。"""
    index: dict[str, list[tuple[str, str]]] = {}
    for manifest in manifests:
        for row in read(manifest):
            index.setdefault(row["id"], []).append((str(manifest.parent / row["audio_path"]), row["spoken_text"]))
    return index


def spoken_forms(row: dict) -> set[str]:
    """合成に使われうる発話文（かな・英字混じり・元の形）。合成の manifest によって使った形が違う。"""
    return {row[k] for k in ("spoken_text", "spoken_text_mixed", "spoken_text_kana") if row.get(k)}


def info(path: str) -> tuple[float, int, int] | None:
    """音声の（秒、標本化周波数、チャンネル数）。読めなければ None。"""
    try:
        i = soundfile.info(path)
    except Exception:
        return None
    return i.frames / i.samplerate, i.samplerate, i.channels


def durations(paths: list[str]) -> list[tuple[float, int, int] | None]:
    """音声のヘッダーを並列に読む。"""
    with ProcessPoolExecutor(32) as pool:
        return list(pool.map(info, paths, chunksize=256))


def describe(values: list[float]) -> dict:
    """長さの分布（秒）。"""
    q = statistics.quantiles(values, n=100)
    return {"n": len(values), "mean": round(statistics.mean(values), 2), "min": round(min(values), 2),
            "p10": round(q[9], 2), "median": round(statistics.median(values), 2), "p90": round(q[89], 2),
            "p99": round(q[98], 2), "max": round(max(values), 2),
            "histogram_5s": dict(sorted(Counter(min(int(v // 5) * 5, 60) for v in values).items()))}


def build_train() -> dict:
    """学習行を音声と結び、監査を返す。"""
    rows = read(F3B_SUB / "train.jsonl")
    selected = {r["id"]: r["glossary"] for r in read(F3B_SUB / "formatter-glossary.jsonl")}
    index = audio_index(TRAIN_MANIFESTS)
    linked, reasons = [], Counter()
    for row in rows:
        if row["id"] not in selected:
            reasons["実ASRの入力が無い（音声なしの行）"] += 1
            continue
        matches = [path for path, spoken in index.get(row["id"], []) if spoken in spoken_forms(row)]
        if not index.get(row["id"]):
            reasons["manifest に音声が無い"] += 1
            continue
        if not matches:
            reasons["manifest の発話文が学習行のどの形とも違う"] += 1
            continue
        record = {"id": row["id"], "audio": matches[0], "selected": selected[row["id"]],
                  "glossary_cap": row.get("glossary_cap", 20), **{k: row[k] for k in KEEP if k in row}}
        linked.append(record)
    infos = durations([r["audio"] for r in linked])
    kept, seconds = [], []
    for record, i in zip(linked, infos, strict=True):
        if i is None:
            reasons["音声を読めない"] += 1
            continue
        record["seconds"] = round(i[0], 3)
        seconds.append(record["seconds"])
        if record["seconds"] > MAX_SECONDS:
            reasons["30秒を超える"] += 1
            continue
        kept.append(record)
    formats = Counter(f"{i[1]}Hz/{i[2]}ch" for i in infos if i is not None)
    write(WORK / "data/train.jsonl", kept)
    by_set = Counter(r.get("f3_set", "full-scratch") for r in kept)
    return {
        "source_rows": len(rows), "rows_with_selector_list": len(selected), "linked_audio": len(linked),
        "used_rows": len(kept), "excluded": {k: v for k, v in reasons.items() if v},
        "over_30s": sum(s > MAX_SECONDS for s in seconds), "formats": dict(formats),
        "seconds_all_linked": describe(seconds), "seconds_used": describe([r["seconds"] for r in kept]),
        "hours_used": round(sum(r["seconds"] for r in kept) / 3600, 1), "by_set": dict(by_set),
        "tags": {t: sum(t in (r.get("tags") or []) for r in kept) for t in ("self_correction", "list")},
        "glossary_cap": dict(Counter(r["glossary_cap"] for r in kept)),
        "manifests": [str(p) for p in TRAIN_MANIFESTS],
    }


def build_eval(split: str, manifest_for_score: Path, glossary_path: Path, audio_manifest: Path) -> dict:
    """評価集合1つの音声・一覧・正解文を結ぶ。採点の manifest と行ID・正解文が全部一致しなければ止める。"""
    gold = read(manifest_for_score)
    audio = {r["id"]: r for r in read(audio_manifest)}
    lists = {r["id"]: r["glossary"] for r in read(glossary_path)}
    out = []
    for g in gold:
        a = audio.get(g["id"])
        if a is None or a["target_text"] != g["target_text"] or a["spoken_text"] not in spoken_forms(g):
            raise ValueError(f"{split} {g['id']}: 音声の manifest と採点の manifest が合わない")
        out.append({"id": g["id"], "audio": str(audio_manifest.parent / a["audio_path"]),
                    "glossary": lists[g["id"]], "target_text": g["target_text"]})
    infos = durations([r["audio"] for r in out])
    if any(i is None for i in infos):
        raise ValueError(f"{split}: 読めない音声がある")
    for r, i in zip(out, infos, strict=True):
        r["seconds"] = round(i[0], 3)
    write(WORK / "data/eval" / f"{split}.jsonl", out)
    secs = [r["seconds"] for r in out]
    return {"rows": len(out), "over_30s": sum(s > MAX_SECONDS for s in secs), "seconds": describe(secs),
            "max_list": max(len(r["glossary"]) for r in out), "audio_manifest": str(audio_manifest),
            "glossary": str(glossary_path)}


def build_internal_val() -> dict:
    """best の選択に使う内部val（val-select の970行）を、今の学習と同じ一覧（上限20）と音声で作る。"""
    rows = read(INTERNAL_VAL)
    lists = {r["id"]: r["glossary"] for r in read(INTERNAL_VAL_GLOSSARY)}
    audio = {r["id"]: r for r in read(EVAL_AUDIO["val"])}
    out = []
    for r in rows:
        a = audio[r["id"]]
        if a["target_text"] != r["target_text"]:
            raise ValueError(f"内部val {r['id']}: 正解文が音声の manifest と違う")
        out.append({"id": r["id"], "audio": str(EVAL_AUDIO["val"].parent / a["audio_path"]),
                    "glossary": lists[r["id"]], "target_text": r["target_text"]})
    infos = durations([r["audio"] for r in out])
    for r, i in zip(out, infos, strict=True):
        r["seconds"] = round(i[0], 3)
    write(WORK / "data/internal-val.jsonl", out)
    return {"rows": len(out), "over_30s": sum(r["seconds"] > MAX_SECONDS for r in out),
            "max_list": max(len(r["glossary"]) for r in out)}


def main() -> None:
    """学習・内部val・評価5集合の材料を作り、監査を data/audit.json に書く。"""
    jobs = json.loads((F3 / "evaluation/inputs/jobs.json").read_text())
    audit = {"train": build_train(), "internal_val": build_internal_val(), "eval": {}}
    for split, audio_manifest in EVAL_AUDIO.items():
        audit["eval"][split] = build_eval(split, Path(jobs[split]["manifest"]), Path(jobs[split]["glossary"]), audio_manifest)
    (WORK / "data/audit.json").write_text(json.dumps(audit, ensure_ascii=False, indent=2) + "\n")
    json.dump(audit, sys.stdout, ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()

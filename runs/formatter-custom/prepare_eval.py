"""評価5集合の入力（manifest、Haas初回、区間採否後の文、元のQwen、上限48の一覧）をF3の辞書で用意する。

通常のvalとtest-novelは第2回の評価と同じ保存済みのASR入力を使い、一覧だけF3の辞書で選んだものにする。
専用評価3集合は第2回の合成音声の認識結果を使い、ヒントが変わった行だけ再認識した区間採否後の文に差し替える。
"""
from __future__ import annotations

import json

from f3_common import CUSTOM_SETS, DATA, F3, HOME, FR3, NOVEL, ROUND2, read, write

ASR = HOME / "voiceime-work-asr/r3-multiasr-20261122/outputs"
VAL_RUNS = FR3 / "d-multiasr-20261123/val-runs"
INPUTS = F3 / "evaluation/inputs"


def regular(split: str) -> dict:
    """第2回の evaluate.regular_files と同じ入力ファイル。"""
    if split == "val":
        return {"manifest": FR3 / "manifest-val-no-audio.jsonl", "first": VAL_RUNS / "first-pass.jsonl",
                "combined": VAL_RUNS / "segment-merge.jsonl", "qwen": VAL_RUNS / "qwen06-hypothesis.jsonl",
                "exclude": "-"}
    return {"manifest": NOVEL / "test-novel.jsonl", "first": NOVEL / "a-plain.jsonl",
            "combined": ASR / "haas-plus-qwen06-test-novel-segment-merge.jsonl",
            "qwen": ASR / "multiasr-test-novel-qwen06-firstpass.jsonl", "exclude": str(NOVEL / "exclude-v2-83.txt")}


def main() -> None:
    """集合ごとに一覧と文を書き、評価スクリプトが読む jobs.json を作る。"""
    jobs = {}
    for split in ("val", "test-novel", *CUSTOM_SETS):
        folder = INPUTS / split
        folder.mkdir(parents=True, exist_ok=True)
        glossary = [{"id": r["id"], "glossary": r["glossary"]} for r in read(DATA / "selection" / f"{split}.jsonl")]
        write(folder / "glossary.jsonl", glossary)
        if split in CUSTOM_SETS:
            saved = ROUND2 / "evaluation" / split
            rerun = {r["id"]: r["combined_text"] for r in read(DATA / "haas-rerun" / f"{split}.jsonl")}
            combined = [{"id": r["id"], "hyp": rerun.get(r["id"], r["hyp"])}
                        for r in read(saved / "custom-combined_text.jsonl")]
            write(folder / "combined.jsonl", combined)
            files = {"manifest": ROUND2 / "tts" / split / "manifest.jsonl", "first": saved / "first_pass.jsonl",
                     "combined": folder / "combined.jsonl", "qwen": saved / "qwen_hypothesis.jsonl",
                     "exclude": str(NOVEL / "exclude-v2-83.txt") if split == "novel-custom" else "-"}
        else:
            files = regular(split)
        manifest_ids = [r["id"] for r in read(files["manifest"])]
        if manifest_ids != [r["id"] for r in glossary]:
            raise ValueError(f"{split}: 一覧とmanifestの行が一致しない")
        jobs[split] = {k: str(v) for k, v in files.items()} | {"glossary": str(folder / "glossary.jsonl")}
    (INPUTS / "jobs.json").write_text(json.dumps(jobs, ensure_ascii=False, indent=2) + "\n")
    print(json.dumps(jobs, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()

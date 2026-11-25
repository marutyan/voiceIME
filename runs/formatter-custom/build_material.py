"""F3-customの学習材料を、FULL-scratchの学習材料と同じ形式（学習行と4つのrunファイル）で書き出す。

FULL-scratchの95,931行と実ASRのrunはそのまま使い、第2回の学習材料（train-custom、add-train）を足す。
追加行の補助ASRの文は元のQwen 0.6B、一覧はF3の辞書で選び直した上限20、区間採否後の文はヒントが変わった行だけ
再認識した結果を使う。omitted語を持つ行には、FULL-scratchと同じfix1の規則（正解文の表記と読み）を当てる。
"""
from __future__ import annotations

import hashlib
import json
import re
import sys
from collections import Counter
from pathlib import Path

from f3_common import DATA, HELDOUT, HOME, NOVEL, ROUND2, TRAIN_SETS, TRAINING_POOL, key, read, write

sys.path.insert(0, str(HOME / "voiceime-work-wops/fix1"))
from fix_omitted_terms import fix_row, has_surface, surface_key  # noqa: E402  FULL-scratchと同じ規則

FULL = HOME / "voiceime-work-wops/full1/data"
FIX_AUG = HOME / "voiceime-work-wops/fix1/data/augmentation-fixed.jsonl"
OUT = DATA / "train"
RUNS = {"first-pass": "first_pass", "segment-merge": "combined_text",
        "qwen06-hypothesis": "qwen_hypothesis", "formatter-glossary": "glossary"}
# 抜き取り確認で明らかな誤りだった表記（第2回の記録の「読みの抜き取り確認」）。この語を対象に合成した行を除く。
WRONG_SURFACES = ("EAGAIN", "Ti''k''Z")


def digest(path: Path) -> str:
    """ファイルのSHA-256。"""
    return hashlib.sha256(path.read_bytes()).hexdigest()


def gold_glossary(row: dict) -> list[dict]:
    """正解の用語一覧に、実際に発音させた読み（慣習読みなど）を足す。学習コードはこの一覧の読みで正解語を判定する。"""
    meta = row["custom"]
    gold = [dict(e, readings=list(e["readings"])) for e in row["gold_glossary"]]
    for entry in gold:
        if entry["surface"] == meta["surface"] and meta["reading"] not in entry["readings"]:
            entry["readings"].append(meta["reading"])
    if meta["surface"] not in {e["surface"] for e in gold}:
        gold.append({"surface": meta["surface"], "readings": [meta["reading"]]})
    return gold


def custom_rows(name: str, rule_only: set[str], protected_keys: set[str], novel_pattern: re.Pattern,
                counts: Counter, reasons: Counter) -> tuple[list[dict], dict, list[dict]]:
    """1集合の追加行を、除外・一覧の差し替え・fix1の規則を当てて返す。"""
    material = read(ROUND2 / "train-material" / name / "train.jsonl")
    planned = {r["id"]: r for r in read(ROUND2 / f"{name}-input.jsonl")}
    selected = {r["id"]: r["glossary"] for r in read(DATA / "selection" / f"{name}.jsonl")}
    rerun = {r["id"]: r for r in read(DATA / "haas-rerun" / f"{name}.jsonl")}
    rows, runs, excluded = [], {n: [] for n in RUNS}, []
    for row in material:
        sample_id, meta = row["id"], row["custom"]
        reason = None
        if sample_id in rule_only:
            reason = "頭字語の規則だけが根拠の読みで合成"
        elif not row["first_pass"].strip():
            reason = "Haasの仮説が空"
        elif meta["surface"] in WRONG_SURFACES:
            reason = "抜き取りで明らかな誤りだった表記"
        if reason:
            excluded.append({"set": name, "id": sample_id, "reason": reason, "surface": meta["surface"]})
            counts[f"{name}:除外:{reason}"] += 1
            continue
        source = planned[sample_id]
        if source["target_text"] != row["target_text"]:
            raise ValueError(f"{sample_id}: 計画と学習材料で正解文が違う")
        glossary = selected[sample_id]
        combined = rerun[sample_id]["combined_text"] if sample_id in rerun else row["combined_text"]
        counts[f"{name}:区間採否の再認識"] += sample_id in rerun
        if any(key(e["surface"]) in protected_keys for e in glossary) or len(glossary) > 20:
            raise ValueError(f"{sample_id}: 一覧に除外語があるか上限超過")
        if any(novel_pattern.search(key(t)) for t in (combined, row["target_text"])):
            raise ValueError(f"{sample_id}: test-novelの表記が混入")
        spoken_kana = source.get("spoken_text_kana", row["spoken_text"])
        if meta["reading"] not in spoken_kana:
            raise ValueError(f"{sample_id}: 合成した読みが発話文に無い")
        built = {
            "id": sample_id, "split": "train", "source_id": meta["source_id"], "f3_set": name,
            "spoken_text": row["spoken_text"], "spoken_text_kana": spoken_kana,
            "spoken_text_mixed": source.get("spoken_text_mixed", row["spoken_text"]),
            "spoken_marked": row["spoken_marked"], "target_text": row["target_text"], "terms": row["terms"],
            "glossary": gold_glossary(row), "glossary_fixed": True, "tags": source.get("tags", []),
            "custom": meta,
        }
        if source.get("omitted_terms"):
            term, = source["omitted_terms"]
            built["omitted_terms"] = source["omitted_terms"]
            fixed, decision = fix_row(built, term, glossary, row["first_pass"], combined, row["qwen_hypothesis"],
                                      surface_key(term["surface"]) in protected_keys, "glossary")
            reasons[f"{name}:{decision}"] += 1
            if fixed is None:
                excluded.append({"set": name, "id": sample_id, "reason": f"fix1の規則で除外（{decision}）",
                                 "surface": meta["surface"]})
                counts[f"{name}:除外:fix1"] += 1
                continue
            counts[f"{name}:fix1で正解文を変更"] += fixed["target_text"] != built["target_text"]
            built = fixed
        rows.append(built)
        for run, field in RUNS.items():
            value = {"first_pass": row["first_pass"], "combined_text": combined,
                     "qwen_hypothesis": row["qwen_hypothesis"], "glossary": glossary}[field]
            runs[run].append({"id": sample_id, "glossary" if field == "glossary" else "hyp": value})
    counts[f"{name}:採用"] = len(rows)
    return rows, runs, excluded


def main() -> None:
    """学習行・runファイル・除外一覧・監査を data/train へ書く。既にあれば作り直さない。"""
    if (OUT / "material-audit.json").exists():
        print("作成済み", flush=True)
        return
    OUT.mkdir(parents=True, exist_ok=True)
    checks = json.loads((ROUND2 / "train-final-checks.json").read_text())
    rule_only = set(checks["train-custom"]["rule_only_reading_ids"])
    protected = {line.strip() for line in HELDOUT.read_text().splitlines() if line.strip()}
    novel_terms = {t for r in read(NOVEL / "test-novel.jsonl") for t in r["terms"]}
    protected_keys = {surface_key(t) for t in protected | novel_terms}
    novel_pattern = re.compile(r"(?<![a-z0-9_])(?:" + "|".join(
        re.escape(key(t)) for t in sorted(novel_terms, key=lambda t: (-len(t), t))) + r")(?![a-z0-9_])")
    base = read(FULL / "train-fixed.jsonl")
    base_runs = {n: read(FULL / "train-runs" / f"{n}.jsonl") for n in RUNS}
    counts, reasons = Counter(), Counter()
    rows, runs, excluded = list(base), {n: list(v) for n, v in base_runs.items()}, []
    for name in TRAIN_SETS:
        added, added_runs, dropped = custom_rows(name, rule_only, protected_keys, novel_pattern, counts, reasons)
        rows.extend(added)
        excluded.extend(dropped)
        for n in RUNS:
            runs[n].extend(added_runs[n])
    ids = [r["id"] for r in rows]
    if len(set(ids)) != len(ids):
        raise ValueError("学習行のIDが重複")
    pool = {r["surface"] for r in read(TRAINING_POOL)}
    missing = {e["surface"] for r in runs["formatter-glossary"] for e in r["glossary"]} - pool
    if missing:
        raise ValueError(f"学習用の用語集に無い一覧の語: {sorted(missing)[:5]}")
    write(OUT / "train.jsonl", rows)
    for n, values in runs.items():
        write(OUT / f"{n}.jsonl", values)
    write(OUT / "excluded.jsonl", excluded)
    (OUT / "augmentation.jsonl").symlink_to(FIX_AUG)
    audit = {
        "full_scratch_rows": len(base), "rows": len(rows), "real_asr_rows": len(runs["first-pass"]),
        "added_rows": len(rows) - len(base), "counts": dict(counts), "omitted_decisions": dict(reasons),
        "excluded_by_reason": dict(Counter(f"{e['set']}:{e['reason']}" for e in excluded)),
        "excluded_wrong_surface_rows": [e for e in excluded if e["reason"] == "抜き取りで明らかな誤りだった表記"],
        "augmentation_rows": len(read(FIX_AUG)),
        "sha256": {p.name: digest(p) for p in sorted(OUT.glob("*.jsonl")) if not p.is_symlink()},
    }
    (OUT / "material-audit.json").write_text(json.dumps(audit, ensure_ascii=False, indent=2) + "\n")
    print(json.dumps({k: v for k, v in audit.items() if k != "sha256"}, ensure_ascii=False, indent=2), flush=True)


if __name__ == "__main__":
    main()

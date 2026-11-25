"""F3b-sub・F3b-balの学習材料を、F3-customの学習材料から行の構成だけを変えて作り、行数と区分の割合を監査する。

F3-customの学習行（FULL-scratch 95,931行＋train-custom＋add-train）と4つのrunファイルを読み、
- F3b-sub：add-trainを語（custom.surface）ごとに最大2行へ間引く。
- F3b-bal：add-trainは全行のまま、FULL-scratchの行のうち言い直し・箇条書きの行を複製し、
  学習行に占める割合をFULL-scratchと同じにする。
割合の定義はF3-customの記録と同じで、学習行（train.jsonl、用語差し替えの拡張36,778行は含めない）のうち
`tags` に `self_correction`（言い直し）・`list`（箇条書き）を持つ行の割合。GPUは使わない。
"""
from __future__ import annotations

import hashlib
import json
import platform
import random
import statistics
from collections import Counter, defaultdict
from pathlib import Path

HOME = Path.home()
SOURCE = HOME / "voiceime-work-f3custom/data/train"
WORK = HOME / "voiceime-work-f3b"
RUNS = ("first-pass", "segment-merge", "qwen06-hypothesis", "formatter-glossary")
# F3-customの学習行の先頭95,931行がFULL-scratchの学習行（build_material.py が先頭に置いた）。
FULL_ROWS = 95931
TAGS = ("self_correction", "list")
SEED = 0
PER_WORD = 2
# 複製した行のIDに付ける接尾辞。学習コードはrunをIDで引き、重複IDを拒むため、複製には別のIDが要る。
DUP_SUFFIX = "~dup1"


def read(path: Path) -> list[dict]:
    """JSONLを順序どおりに読む。"""
    with path.open(encoding="utf-8") as source:
        return [json.loads(line) for line in source if line.strip()]


def write(path: Path, rows: list[dict]) -> None:
    """JSONLを1行1件で書く。"""
    with path.open("w", encoding="utf-8") as sink:
        for row in rows:
            sink.write(json.dumps(row, ensure_ascii=False) + "\n")


def has(row: dict, tag: str) -> bool:
    """行が区分 tag を持つか。"""
    return tag in (row.get("tags") or [])


def tag_stats(rows: list[dict]) -> dict:
    """行数、言い直し・箇条書きの行数と割合（%）、出所ごとの行数、教師文の平均文字数。"""
    n = len(rows)
    out = {"rows": n}
    for tag in TAGS:
        count = sum(has(r, tag) for r in rows)
        out[tag] = {"rows": count, "percent": round(100 * count / n, 3)}
    out["by_set"] = dict(Counter(r.get("f3_set", "full-scratch") for r in rows))
    out["mean_target_chars"] = round(statistics.mean(len(r["target_text"]) for r in rows), 2)
    return out


def subsample_add_train(add_rows: list[dict], rng: random.Random) -> set[str]:
    """add-trainを語ごとに最大2行へ間引き、残す行のIDを返す。

    慣習読み（custom）と通常の読み（regular）の両方を持つ語は、両方の読みを残すため各1行を選ぶ。
    それ以外の語（shared のみ）は2行を無作為に選ぶ。add-trainは全行が音声つき（TTS＋Haas・Qwenの仮説）なので、
    音声の有無による優先は付けない。
    """
    by_word: dict[str, list[dict]] = defaultdict(list)
    for row in add_rows:
        by_word[row["custom"]["surface"]].append(row)
    kept = set()
    for word in sorted(by_word):
        rows = by_word[word]
        forms = defaultdict(list)
        for row in rows:
            forms[row["custom"]["form"]].append(row)
        if "custom" in forms and "regular" in forms:
            picked = [rng.choice(forms["custom"]), rng.choice(forms["regular"])]
        else:
            picked = rng.sample(rows, min(PER_WORD, len(rows)))
        kept.update(r["id"] for r in picked)
    return kept


def duplication_counts(rows: list[dict], base: list[dict]) -> dict[str, int]:
    """FULL-scratchの割合に戻すために複製する行数を、区分の組（言い直しのみ・箇条書きのみ・両方）ごとに返す。

    言い直しの行はFULL-scratchの言い直し行全体から一様に選ぶ（両方を持つ行も元の比率で含む）ものとし、
    足りない箇条書きを箇条書きのみの行で補う。連立方程式の実数解の近くで、2つの割合の誤差の最大が最小の整数解を選ぶ。
    """
    p = sum(has(r, "self_correction") for r in base) / len(base)
    q = sum(has(r, "list") for r in base) / len(base)
    both_pool = sum(has(r, "self_correction") and has(r, "list") for r in base)
    share_both = both_pool / sum(has(r, "self_correction") for r in base)
    n0, s0, l0 = len(rows), sum(has(r, "self_correction") for r in rows), sum(has(r, "list") for r in rows)
    # a：複製する言い直し行、c：複製する箇条書きのみの行、N = n0 + a + c。
    # s0 + a = pN、l0 + share_both·a + c = qN を解く。
    total = (n0 - l0 - (1 - share_both) * s0) / (1 - q - (1 - share_both) * p)
    a_real = p * total - s0
    best = None
    for a in range(int(a_real) - 60, int(a_real) + 61):
        x_both = round(share_both * a)
        for c in range(0, 20000):
            n = n0 + a + c
            err_s = abs((s0 + a) / n - p)
            err_l = abs((l0 + x_both + c) / n - q)
            if (l0 + x_both + c) / n > q + 0.001:
                break
            score = max(err_s, err_l)
            if best is None or score < best[0]:
                best = (score, a, x_both, c)
    _, a, x_both, c = best
    return {"self_correction_only": a - x_both, "both": x_both, "list_only": c}


def duplicate_rows(base: list[dict], counts: dict[str, int], rng: random.Random) -> list[dict]:
    """区分の組ごとに、FULL-scratchの行を重複なしで無作為に選ぶ（各行は高々1回複製）。"""
    pools = {
        "self_correction_only": [r for r in base if has(r, "self_correction") and not has(r, "list")],
        "both": [r for r in base if has(r, "self_correction") and has(r, "list")],
        "list_only": [r for r in base if has(r, "list") and not has(r, "self_correction")],
    }
    picked = []
    for name in ("self_correction_only", "both", "list_only"):
        picked.extend(rng.sample(pools[name], counts[name]))
    return picked


def digest(path: Path) -> str:
    """ファイルのSHA-256。"""
    return hashlib.sha256(path.read_bytes()).hexdigest()


def save(name: str, rows: list[dict], runs: dict[str, list[dict]], extra: dict, reference: dict) -> dict:
    """1条件の学習行・runファイル・拡張へのリンク・監査を data/<name>/ へ書き、監査を返す。"""
    out = WORK / "data" / name
    out.mkdir(parents=True, exist_ok=False)
    ids = [r["id"] for r in rows]
    if len(set(ids)) != len(ids):
        raise ValueError(f"{name}: 学習行のIDが重複")
    row_ids = set(ids)
    for run, values in runs.items():
        run_ids = [v["id"] for v in values]
        if len(set(run_ids)) != len(run_ids) or not set(run_ids) <= row_ids:
            raise ValueError(f"{name}: {run} のIDが重複しているか、学習行に無いIDがある")
    if len({len(v) for v in runs.values()}) != 1:
        raise ValueError(f"{name}: runファイルの行数が揃っていない")
    write(out / "train.jsonl", rows)
    for run, values in runs.items():
        write(out / f"{run}.jsonl", values)
    (out / "augmentation.jsonl").symlink_to((SOURCE / "augmentation.jsonl").resolve())
    audit = {
        "condition": name, **tag_stats(rows), "real_asr_rows": len(runs["first-pass"]),
        "reference": reference, **extra,
        "augmentation": str((SOURCE / "augmentation.jsonl").resolve()),
        "sha256": {p.name: digest(p) for p in sorted(out.glob("*.jsonl")) if not p.is_symlink()},
    }
    (out / "material-audit.json").write_text(json.dumps(audit, ensure_ascii=False, indent=2) + "\n")
    return audit


def main() -> None:
    """F3-customの材料を読み、2条件の材料を作って監査を data/f3b-material-audit.json にまとめる。"""
    rows = read(SOURCE / "train.jsonl")
    runs = {n: read(SOURCE / f"{n}.jsonl") for n in RUNS}
    base = rows[:FULL_ROWS]
    if any("f3_set" in r for r in base) or any("f3_set" not in r for r in rows[FULL_ROWS:]):
        raise ValueError("先頭95,931行がFULL-scratchの行ではない")
    reference = {"FULL-scratch": tag_stats(base), "F3-custom": tag_stats(rows)}

    # F3b-sub：add-trainを語ごとに最大2行へ間引く。
    add_rows = [r for r in rows if r.get("f3_set") == "add-train"]
    kept = subsample_add_train(add_rows, random.Random(SEED))
    sub_rows = [r for r in rows if r.get("f3_set") != "add-train" or r["id"] in kept]
    sub_ids = {r["id"] for r in sub_rows}
    sub_runs = {n: [v for v in values if v["id"] in sub_ids] for n, values in runs.items()}
    words = Counter(r["custom"]["surface"] for r in sub_rows if r.get("f3_set") == "add-train")
    sub_extra = {
        "rule": "add-trainを語（custom.surface）ごとに最大2行。custom・regularの両形がある語は各1行、"
                "それ以外は2行を無作為（random.Random(0)、語は表記の昇順に処理）。全行が音声つきのため音声で優先しない",
        "add_train_rows_before": len(add_rows), "add_train_rows_after": len(kept),
        "add_train_words": len(words), "rows_per_word": dict(Counter(words.values())),
        "kept_forms": dict(Counter(r["custom"]["form"] for r in sub_rows if r.get("f3_set") == "add-train")),
        "add_train_rows_with_audio_before": len({r["id"] for r in add_rows} & {v["id"] for v in runs["first-pass"]}),
    }

    # F3b-bal：FULL-scratchの言い直し・箇条書きの行を複製して割合を戻す。
    counts = duplication_counts(rows, base)
    picked = duplicate_rows(base, counts, random.Random(SEED))
    run_by_id = {n: {v["id"]: v for v in values} for n, values in runs.items()}
    dup_rows, dup_runs = [], {n: [] for n in RUNS}
    for row in picked:
        new_id = row["id"] + DUP_SUFFIX
        dup_rows.append({**row, "id": new_id, "duplicate_of": row["id"]})
        for n in RUNS:
            if row["id"] in run_by_id[n]:
                dup_runs[n].append({**run_by_id[n][row["id"]], "id": new_id})
    bal_rows = rows + dup_rows
    bal_runs = {n: runs[n] + dup_runs[n] for n in RUNS}
    bal_extra = {
        "rule": "FULL-scratchの行から、言い直しのみ・両方・箇条書きのみの行を区分ごとに重複なしで無作為に選び"
                "（random.Random(0)）、IDに '~dup1' を付けた複製を末尾に足す。言い直し行は元の比率で両方を含め、"
                "残りの箇条書きを箇条書きのみの行で補う。複製の音声の有無は元の行のまま",
        "duplicated": counts, "duplicated_rows": len(dup_rows),
        "duplicated_with_audio": len(dup_runs["first-pass"]),
    }

    audits = {"python": platform.python_version(), "seed": SEED,
              "F3b-sub": save("F3b-sub", sub_rows, sub_runs, sub_extra, reference),
              "F3b-bal": save("F3b-bal", bal_rows, bal_runs, bal_extra, reference)}
    (WORK / "data/f3b-material-audit.json").write_text(json.dumps(audits, ensure_ascii=False, indent=2) + "\n")
    print(json.dumps({k: (v if not isinstance(v, dict) else {x: y for x, y in v.items() if x != "sha256"})
                      for k, v in audits.items()}, ensure_ascii=False, indent=2), flush=True)


if __name__ == "__main__":
    main()

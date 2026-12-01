"""用語Tを残す言い直しを、取り消す名詞がある型7・ない型8で作る。"""
from __future__ import annotations

import argparse
import json
import random
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

# 既存の型6と同じ生成関数を、リポジトリ内から読む。外部の作業場は使わない。
sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "selfcorrection-patterns"))
from build_rules import FILLERS, MARKERS_T3, TERM, finish, key, read  # noqa: E402

# 型8には取り消す名詞Aがないため、Aに直接続ける合図を使わない。
MARKERS_T8 = [cue for cue in MARKERS_T3 if cue != "じゃなくて"]

# 名詞句は「の」の直後から2〜10文字。長音・漢字の繰り返し記号と全角英数字も含む。
HEAD = re.compile(
    TERM.pattern + r"の(?P<noun>[一-龯々〇〆ァ-ヶーA-Za-z0-9Ａ-Ｚａ-ｚ０-９]{2,10})"
    r"(?P<tail>[をがはにでもと、])"
)
# finish が数え直す欄だけを取り込み、元の由来・用途・追加の欄は残す。
DERIVED_FIELDS = (
    "spoken_marked", "spoken_text", "spoken_text_kana", "spoken_text_mixed",
    "terms", "fillers", "est_seconds",
)


def collect_candidates(rows: list[dict], excluded_ids: set[str], excluded_targets: set[str]) -> tuple:
    """使える元の行と、他の行から選べる上位200種の名詞句を集める。"""
    candidates, frequencies, donors, terms = [], Counter(), defaultdict(set), set()
    seen_ids = set()
    for row in rows:
        if row["id"] in excluded_ids or row["target_text"] in excluded_targets:
            continue
        terms.update(key(surface) for surface, _ in TERM.findall(row["spoken_marked"]))
        if "self_correction" in (row.get("tags") or []) or row["id"] in seen_ids:
            continue
        seen_ids.add(row["id"])
        sites = list(HEAD.finditer(row["spoken_marked"]))
        if sites:
            candidates.append((row, sites))
        for site in sites:
            noun = site["noun"]
            frequencies[noun] += 1
            donors[noun].add(row["id"])
    # 同頻度は文字列順で固定する。上位200種を決めてから、用語を含む候補を除く。
    top = sorted(frequencies, key=lambda noun: (-frequencies[noun], noun))[:200]
    pool = [noun for noun in top if not any(term in key(noun) for term in terms)]
    return candidates, pool, donors, len(top)


def make_row(base: dict, site: re.Match, a: str, cue: str, repeated: bool,
             with_particle: bool, filler: str, number: int, rng: random.Random, kind: int = 7) -> dict:
    """名詞Bの前に言い直しを差し込み、元の欄を残して派生値を更新する。"""
    marked = base["spoken_marked"]
    head = marked[site.start():site.start("noun")]
    particle = site["tail"] if with_particle else ""
    correction = a + ("じゃなくて、" if cue == "じゃなくて" else f"{particle}、{cue}、")
    inserted = (f"、{head}" if repeated else "") + correction + filler
    pos = site.start("noun")
    new = marked[:pos] + inserted + marked[pos:]
    # 新しい用語を加えないため、finish は vocab を参照しない。辞書の外部ファイルも読まない。
    derived = finish(base, new, base["target_text"], str(kind), [], base.get("split", "train"), number, None, rng)
    row = dict(base)
    row.update({field: derived[field] for field in DERIVED_FIELDS})
    row.update({
        "id": f"sc{kind}-{number:05d}",
        "base_id": base["id"],
        "tags": list(base.get("tags") or []) + ["self_correction"],
        "selfcorr_type": kind,
        "selfcorr_head": {
            "start": site.start(), "term": site[1], "a": a, "b": site["noun"],
            "tail": site["tail"], "cue": cue, "repeated": repeated,
            "with_particle": with_particle, "filler_after": filler,
        },
    })
    return row


def check_row(row: dict, base: dict) -> list[str]:
    """追加した繰り返し・A・合図・フィラーだけを除き、元の文へ完全に戻ることを検査する。"""
    info = row["selfcorr_head"]
    site = HEAD.match(base["spoken_marked"], info["start"])
    if site is None:
        return ["invalid_site"]
    head = base["spoken_marked"][site.start():site.start("noun")]
    pattern = re.escape(head)
    if info["repeated"]:
        pattern += re.escape("、" + head)
    pattern += re.escape(info["a"])
    if info["cue"] == "じゃなくて":
        pattern += "じゃなくて、"
    else:
        pattern += re.escape((site["tail"] if info["with_particle"] else "") + "、" + info["cue"] + "、")
    pattern += re.escape(info["filler_after"])
    match = re.compile(pattern).match(row["spoken_marked"], site.start())
    bad = []
    if match is None:
        bad.append("invalid_insertion")
    else:
        restored = row["spoken_marked"][:match.start()] + head + row["spoken_marked"][match.end():]
        if restored != base["spoken_marked"]:
            bad.append("not_restored")
    if row["target_text"] != base["target_text"]:
        bad.append("target_changed")
    if info["with_particle"] and (site["tail"] == "、" or info["cue"] == "じゃなくて"):
        bad.append("invalid_particle")
    if row["selfcorr_type"] == 7 and key(info["a"]) in key(site["noun"]):
        bad.append("a_is_part_of_b")
    if row["selfcorr_type"] == 8 and (info["a"] or info["with_particle"] or info["cue"] not in MARKERS_T8):
        bad.append("invalid_type8_insertion")
    return bad


def build(rows: list[dict], count: int, seed: int, excluded_ids: set[str], excluded_targets: set[str],
          kind: int = 7) -> tuple:
    """元の行を重複させず、同じ用語は最大5行に抑えて型7・8を作り、全行を検査する。"""
    rng = random.Random(seed)
    candidates, pool, donors, top_count = collect_candidates(rows, excluded_ids, excluded_targets)
    rng.shuffle(candidates)
    selected, term_counts = [], Counter()
    skipped = Counter()
    for base, sites in candidates:
        if len(selected) >= count:
            break
        rng.shuffle(sites)
        for site in sites:
            if term_counts[key(site[1])] >= 5:
                continue
            a = ""
            if kind == 7:
                choices = [a for a in pool if key(a) not in key(site["noun"])
                           and donors[a] - {base["id"]}]
                if not choices:
                    continue
                a = rng.choice(choices)
            selected.append((base, site, a, rng.choice(MARKERS_T3 if kind == 7 else MARKERS_T8)))
            term_counts[key(site[1])] += 1
            break
        else:
            skipped["no_available_site_or_a"] += 1

    # 半分を繰り返し、約3割をフィラーつきにする。型7だけ約3割を助詞つきにする。
    size = len(selected)
    repeated = set(rng.sample(range(size), size // 2))
    particle_sites = [i for i, (_, site, _, cue) in enumerate(selected)
                      if kind == 7 and site["tail"] != "、" and cue != "じゃなくて"]
    with_particle = set(rng.sample(particle_sites, min(round(size * 0.3), len(particle_sites))))
    with_filler = set(rng.sample(range(size), round(size * 0.3)))
    output, failures = [], Counter()
    for i, (base, site, a, cue) in enumerate(selected):
        filler = f"{{{rng.choice(FILLERS)}}}、" if i in with_filler else ""
        row = make_row(base, site, a, cue, i in repeated, i in with_particle, filler, len(output) + 1, rng, kind)
        bad = check_row(row, base)
        failures.update(bad)
        if not bad:
            output.append(row)
    edits = [row["selfcorr_head"] for row in output]
    report = {
        "source_rows": len(rows), "candidate_rows": len(candidates),
        "top_noun_count": top_count, "a_pool_count": len(pool),
        "requested": count, "rows": len(output), "seed": seed,
        "repeated": dict(Counter("yes" if edit["repeated"] else "no" for edit in edits)),
        "with_particle": dict(Counter("yes" if edit["with_particle"] else "no" for edit in edits)),
        "with_filler": sum(bool(edit["filler_after"]) for edit in edits),
        "cues": dict(Counter(edit["cue"] for edit in edits)),
        "a_top20": Counter(edit["a"] for edit in edits).most_common(20),
        "checked_rows": size, "validation_failures": dict(failures), "skipped": dict(skipped),
    }
    return output, report


def main() -> int:
    """引数で指定したJSONLだけを読み、新しい出力先へ保存して集計を標準出力へ返す。"""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--count", type=int, default=1000)
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--type", type=int, choices=(7, 8), default=7)
    parser.add_argument("--exclude", type=Path, nargs="+", action="extend", default=[])
    args = parser.parse_args()
    if args.count < 0:
        parser.error("--count は0以上にしてください")
    if args.out.exists():
        parser.error("--out は既存ファイルを上書きしない、新しいパスを指定してください")
    excluded_ids, excluded_targets = set(), set()
    for path in args.exclude:
        for row in read(path):
            if row.get("id") is not None:
                excluded_ids.add(row["id"])
            if row.get("target_text") is not None:
                excluded_targets.add(row["target_text"])
    output, report = build(read(args.source), args.count, args.seed, excluded_ids, excluded_targets, args.type)
    if len(output) != args.count:
        print(json.dumps(report, ensure_ascii=False, indent=2))
        print("指定行数を満たせないため、出力ファイルは作成しません。", file=sys.stderr)
        return 1
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with args.out.open("x", encoding="utf-8") as stream:
        for row in output:
            stream.write(json.dumps(row, ensure_ascii=False) + "\n")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())

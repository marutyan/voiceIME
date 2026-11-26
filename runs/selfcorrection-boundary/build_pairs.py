"""型6（置き換えのある合図つきの言い直し）の行を、F4-sc の型3の行と同じ元の文・同じ位置から規則で作る（CPU、faculty）。

型3の行は「…[[T]]を、合図、続き…」（置き換えが無いので正解は T を残す）。これと対にして、
型6の行は「…[[X]]を、合図、[[T]]を続き…」（X を T に置き換えたので正解は X と合図を消し、それ以外はすべて残す）とする。
正解文は元の文のまま（型3の正解文と同じ）。合図とその後のフィラーは対の型3の行と同じにし、6行に1行だけ合図を
「やっぱり」か「いや、やっぱり」に替える（置き換えの後の「やっぱり」は訂正の意味に決まるため。型3は「やっぱり」を使っていない）。
「じゃなくて」は「[[X]]じゃなくて、[[T]]を」の形にする（名詞に直接付く）。
X は元の文と同じ分野で学習材料に現れる、使ってよい学習用の語（F4-sc の型5の A と同じ選び方）。
学習用は F4-sc の学習用の型3（1,000行）、評価用は val-selfcorr の型3（100行）と対にする。対の型3の位置が
「Tの、Tの、合図」「T、Tの、合図」のような同じ用語の繰り返しの中（直前40文字に同じ用語）か、X の候補が無い文は使わない。評価用は各型100行にそろえるため、足りない分を
val-selfcorr に使っていない val の文から型3と同じ規則（build_rules.make_t3）で位置を選んで作る（この行の型3は作らない）。
出力は ~/voiceime-work-f5sc/data/rules/<train か val>-t6.jsonl と report.json。
"""
from __future__ import annotations

import json
import random
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

HOME = Path.home()
F4 = HOME / "voiceime-work-f4sc"
sys.path.insert(0, str(F4 / "source"))
from build_rules import (FILLERS, MARKERS_T3, PARTICLES, TERM, TRAIN, VAL_ALL, VAL_EVAL, Vocabulary,  # noqa: E402
                         base_ok, finish, key, make_t3, read, write)

F5 = HOME / "voiceime-work-f5sc"
OUT = F5 / "data/rules"
# 置き換えの後に来る「やっぱり」。対の型3と合図が変わる行の割合は6行に1行。
YAPPARI = ("やっぱり", "いや、やっぱり")
YAPPARI_RATE = 1 / 6
# 合図の語を長い順に並べる（「あ、いや」を「いや」より先に照合する）。
CUES = sorted(MARKERS_T3, key=len, reverse=True)
AFTER = re.compile(r"(?:\{(" + "|".join(map(re.escape, FILLERS)) + r")\}、)?")


def locate(base: str, t3: str) -> tuple[re.Match, str, str, str]:
    """型3の行で合図を差し込んだ位置の用語、助詞、合図、合図の後のフィラーを、元の文との比較から取り出す。"""
    pos = next(i for i, (a, b) in enumerate(zip(base, t3)) if a != b)
    cue = next(w for w in CUES if t3.startswith(f"、{w}、", pos))
    rest = t3[pos + len(cue) + 2:]
    after = AFTER.match(rest).group(0)
    if rest[len(after):] != base[pos:]:
        raise ValueError("型3の行が元の文への差し込みになっていない")
    particle = base[pos - 1]
    term = next(m for m in TERM.finditer(base) if m.end() == pos - 1)
    if particle not in PARTICLES:
        raise ValueError("合図の直前が用語と助詞ではない")
    return term, particle, cue, after


def make_t6(base: dict, t3: dict, rng: random.Random, vocab: Vocabulary, by_domain: dict[str, list[str]]
            ) -> tuple[str, str, list[str], dict] | str:
    """型6の行の話し言葉、正解文、新しく話した語、作り方の記録を返す。作れない文は理由の文字列。"""
    marked, target = base["spoken_marked"], base["target_text"]
    term, particle, cue, after = locate(marked, t3["spoken_marked"])
    head = marked[:term.start()]
    # 「Tの、Tの、合図」のように同じ用語の繰り返しの直後は、Xを挟むと繰り返しと言い直しが混ざるので使わない
    # 「Tの、Tの、合図」「T、Tの」のように同じ用語の繰り返しの中は、Xを挟むと繰り返しと言い直しが混ざるので使わない
    if re.search(r"\]\]" + particle + r"、(?:\{[^{}]*\}、)?$", head) or f"[[{term.group(1)}|" in head[-40:]:
        return "repeat"
    spoken = [s for s, _ in TERM.findall(marked)]
    cands = [x for x in by_domain.get(base.get("domain"), [])
             if x not in spoken and x not in target
             and not any(key(x) in key(s) or key(s) in key(x) for s in spoken)]
    if not cands:
        return "no_x"
    x = rng.choice(cands)
    rx = vocab.readings[x][0]
    if not vocab.allowed(x, rx):
        return "no_x"
    cue6 = rng.choice(YAPPARI) if rng.random() < YAPPARI_RATE else cue
    # 直前に「やっぱり」を言った文では、合図の「やっぱり」が重なるので対の型3と同じ合図にする
    if "やっぱり" in cue6 and "やっぱり" in head[-20:]:
        cue6 = cue
    said = f"[[{x}|{rx}]]じゃなくて、" if cue6 == "じゃなくて" else f"[[{x}|{rx}]]{particle}、{cue6}、"
    new = head + said + after + marked[term.start():]
    info = {"x": x, "t": term.group(1), "particle": particle, "cue": cue6, "cue_t3": cue, "filler_after": after,
            "pair_id": t3["id"]}
    return new, target, [x], info


def check_t6(row: dict, base: dict, info: dict) -> list[str]:
    """型6の行の決まり：差し込みを除くと元の文に戻る、正解は元のまま、X は話し言葉に1回で正解に無い、合図の語は正解で増えない。"""
    bad = []
    said = (f"[[{info['x']}|" in row["spoken_marked"])
    if not said or row["spoken_marked"].count(f"[[{info['x']}|") != 1:
        bad.append("x_not_once")
    if info["x"] in row["target_text"]:
        bad.append("x_in_target")
    if row["target_text"] != base["target_text"]:
        bad.append("target_changed")
    restored = re.sub(r"\[\[" + re.escape(info["x"]) + r"\|[^\]]+\]\](?:じゃなくて|" + info["particle"] + "、"
                      + re.escape(info["cue"]) + ")、" + re.escape(info["filler_after"]), "", row["spoken_marked"], count=1)
    if restored != base["spoken_marked"]:
        bad.append("not_insertion")
    for w in ("じゃなくて", "訂正で", "いや", "違う", "間違えた", "っていうか", "やっぱり"):
        if row["target_text"].count(w) > base["target_text"].count(w):
            bad.append("cue_in_target")
    return bad


def main() -> None:
    """学習用と評価用の型6の行を、型3の行と対にして作り、検査して保存する。"""
    vocab = Vocabulary()
    train = read(TRAIN)
    # F4-sc の build_rules.main と同じ「学習材料に現れる使ってよい語」と分野ごとの一覧。
    usage = Counter(s for r in train for s in r.get("terms", []))
    known = {s for s, n in usage.items() if vocab.allowed(s)}
    by_domain = defaultdict(list)
    for r in train:
        if r["id"].startswith(("synth-train-", "train-v3-")):
            for s in r.get("terms", []):
                if s in known:
                    by_domain[r.get("domain")].append(s)
    by_domain = {d: sorted(set(v)) for d, v in by_domain.items()}
    bases = {"train": {r["id"]: r for r in train}, "val": {r["id"]: r for r in read(VAL_ALL)}}
    report = {}
    # 評価用の補充に使う val の文：val-selfcorr の元の文を除き、評価のvalに使っていない行を先に（F4-sc と同じ順の決め方）。
    eval_ids = {r["id"] for r in read(VAL_EVAL)}
    used_val = {r.get("base_id") for t in "12345" for r in read(F4 / f"data/rules/val-t{t}.jsonl")}
    spare = [r for r in read(VAL_ALL) if r["id"] not in used_val and base_ok(r, vocab)]
    srng = random.Random("f5sc-val-t6-spare")
    unused = [r for r in spare if r["id"] not in eval_ids]
    rest = [r for r in spare if r["id"] in eval_ids]
    srng.shuffle(unused)
    srng.shuffle(rest)
    spare = unused + rest
    for split in ("train", "val"):
        rng = random.Random(f"f5sc-{split}-t6")
        rows, skipped, bad, cues = [], Counter(), Counter(), Counter()

        def add(base: dict, t3: dict) -> bool:
            """対の型3（または規則で選んだ位置）から型6の行を1行作って検査し、使えたら加える。"""
            made = make_t6(base, t3, rng, vocab, by_domain)
            if isinstance(made, str):
                skipped[made] += 1
                return False
            marked, target, new_terms, info = made
            row = finish(base, marked, target, "6", new_terms, split, len(rows) + 1, vocab, rng)
            row["pair"] = info
            problems = check_t6(row, base, info)
            bad.update(problems)
            if problems:
                return False
            cues[info["cue"]] += 1
            rows.append(row)
            return True

        for t3 in read(F4 / f"data/rules/{split}-t3.jsonl"):
            add(bases[split][t3["base_id"]], t3)
        paired = len(rows)
        if split == "val":
            for base in spare:
                if len(rows) >= 100:
                    break
                site = make_t3(base, rng, vocab)
                if site is None:
                    continue
                if add(base, {"id": None, "spoken_marked": site[0]}):
                    rows[-1]["pair"]["pair_id"] = None
            if len(rows) < 100:
                raise ValueError(f"評価用の型6が {len(rows)}/100 行しか作れない")
        if sum(bad.values()):
            raise ValueError(f"{split} 型6の検査に違反: {dict(bad)}")
        write(OUT / f"{split}-t6.jsonl", rows)
        report[split] = {"rows": len(rows), "paired_with_t3": paired, "from_spare_bases": len(rows) - paired,
                         "skipped": dict(skipped), "cues": dict(cues)}
    (OUT / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=1) + "\n")
    print(json.dumps(report, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    sys.exit(main())

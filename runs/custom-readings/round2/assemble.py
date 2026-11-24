"""慣習読みを根拠の優先順位で統合し、分野外と同音の候補を分ける。"""
from __future__ import annotations

import csv
import io
import json
import random
import re
import sys
import zipfile
from collections import Counter, defaultdict

from prepare import NOVEL, key
from teacher import kana, read, write
from teacher_round2 import ROOT, WORK, base_rows, request_batches, response_lines
from voiceime.formatter.glossary import _ENGLISH_LETTER_READINGS, _KANA_ROMAJI, _KANA_ROMAJI_PAIRS

# 母音と子音をローマ字音節としてすべて消費できる短い頭字語だけを規則で読む。
ROMAJI = {roman: "".join(chr(ord(c) + 96) for c in hira)
          for hira, roman in (*_KANA_ROMAJI.items(), *_KANA_ROMAJI_PAIRS.items())}
ROMAJI["n"] = "ン"
ROMAN_SYLLABLE = re.compile("|".join(sorted(ROMAJI, key=lambda x: (-len(x), x))))


def acronym(surface: str) -> str | None:
    """単語形になりうる頭字語に、一字読みと異なる仮名の候補を返す。"""
    if not re.fullmatch(r"[A-Z]{3,7}", surface) or not 1 <= sum(c in "AEIOU" for c in surface) <= 4:
        return None
    word = surface.lower()
    parts = ROMAN_SYLLABLE.findall(word)
    if "".join(parts) != word or not any(len(p) >= 2 for p in parts):
        return None
    return "".join(ROMAJI[part] for part in parts)


def sources() -> tuple[dict, list]:
    """出典ごとの読みと根拠を保持し、WDIC由来を独立させる。"""
    allowed = defaultdict(list)
    wdic = []
    files = sorted((WORK / "sources").glob("*.jsonl"), key=lambda p: (p.stem != "wiki", p.name))
    for source in files:
        for row in read(source):
            if source.stem.startswith("wdic-"):
                wdic.append({**row, "restricted_source": "WDIC"})
            else:
                allowed[key(row["surface"])].append(row)
    return allowed, wdic


def new_candidates(base: dict, source: dict) -> dict:
    """通常辞書と試験語の表記を先に除き、資料由来の新規候補を取り出す。"""
    protected = {key(term) for row in read(NOVEL) for term in row["terms"]}
    return {s: rs for s, rs in source.items() if s not in base and s not in protected}


def classify() -> None:
    """公開資料から得た新規語に対し、分野外か判断するための要求を作る。"""
    base = {key(row["surface"]) for row in base_rows()}
    available, wdic = sources()
    write(WORK / "wdic-separate.jsonl", wdic)
    candidates = new_candidates(base, available)
    write(WORK / "new-candidates.jsonl", [{"key": s, "evidence": rs} for s, rs in candidates.items()])
    if (WORK / "domain-cpu.jsonl").exists():
        write(WORK / "domain-requests.jsonl", [])
        return
    request_batches("domain", [[s, rs[0]["surface"], re.sub(r"https?://\S+", "", rs[0]["evidence"])[:150]]
                    for s, rs in sorted(candidates.items())], 32,
        "表記と公開資料の短い根拠を見て、IT、計算機、ソフトウェア、研究用技術、電子通信機器の用語や"
        "製品名であれば採用。一般語、人名、会社・組織だけの名称、楽曲、ゲーム作品、芸能、"
        "スポーツ、化学物質、ニュースサイトは除外。わからなければ不明。"
        "出力は各行 番号:採用 または 番号:除外 または 番号:不明 のみ。", 700)


def common_kana(needles: set[str]) -> dict[str, set[str]]:
    """固定版Sudachiの一般語の見出し読みと一致する候補を記録する。"""
    found = defaultdict(set)
    for part in ("small_lex", "core_lex"):
        with zipfile.ZipFile(WORK / f"{part}.zip") as archive:
            with archive.open(f"{part}.csv") as source:
                records = csv.reader(io.TextIOWrapper(source, encoding="utf-8"))
                columns = next(records)
                if columns[4] != "Headword" or columns[11] != "ReadingForm":
                    raise ValueError("Sudachiの見出し・読み欄が変わりました")
                for row in records:
                    label, reading = row[4] or row[0], kana(row[11])
                    if reading not in needles or row[6] == "固有名詞" or not re.search("[ぁ-ヺ一-龯]", label):
                        continue
                    found[reading].add(label)
    return found


def assemble() -> None:
    """読みを種、資料、教師、規則の順に採り、選択用と音声用を別に作る。"""
    base = {}
    for row in base_rows():
        k = key(row["surface"])
        surface, readings = base.setdefault(k, (row["surface"], {}))
        readings.update(dict.fromkeys(row["readings"]))
    previous = {key(r["surface"]): r["readings"] for r in read(ROOT / "glossary-custom-readings.jsonl")}
    available, _ = sources()
    candidates = new_candidates(base, available)
    decisions = defaultdict(set)
    cpu = WORK / "domain-cpu.jsonl"
    if cpu.exists():
        decisions = {r["key"]:{"採用" if r["accepted"] else "除外"} for r in read(cpu)}
        if set(decisions) != set(candidates):
            raise ValueError("公開カテゴリの判定と新規候補が一致しません")
    else:
        for (k, _, _), answer in response_lines("domain"):
            decisions[k].add(answer.strip("。. "))
    new = {k: rs for k, rs in candidates.items() if decisions[k] == {"採用"}}
    if not new:
        raise ValueError("分野確認で採用された新語がありません")
    all_surface = {**{k:s for k,(s,_) in base.items()}, **{k:rs[0]["surface"] for k,rs in new.items()}}
    choices = defaultdict(dict)

    def add(surface: str, reading: str, source: str) -> None:
        """表記と正規化した音をキーに、優先度順と出典の和集合を保つ。"""
        k, r = key(surface), kana(reading)
        if k not in all_surface or not re.fullmatch(r"[ァ-ヺ]{2,80}", r):
            return
        item = choices[k].setdefault(r, {"reading": reading, "sources": []})
        if source not in item["sources"]:
            item["sources"].append(source)

    for line in (ROOT / "seed.tsv").read_text().splitlines():
        surface, readings = line.split("\t")
        for reading in readings.split(","):
            add(surface, reading, "seed")
    for k, rs in available.items():
        if k in all_surface:
            for row in rs:
                add(row["surface"], row["reading"], row["source"])
    for row in read(WORK / "teacher-accepted.jsonl"):
        add(row["surface"], row["reading"], "gemma4-round2")
    for k, readings in previous.items():
        if k in base:
            for reading in readings:
                add(base[k][0], reading, "gemma4-round1")
    for surface in all_surface.values():
        reading = acronym(surface)
        if reading:
            add(surface, reading, "acronym-rule")

    owners = defaultdict(set)
    for k, (surface, readings) in base.items():
        for reading in readings:
            owners[kana(reading)].add(k)
    for k, items in choices.items():
        for reading in items:
            owners[reading].add(k)
    common = common_kana(set(owners) & {r for items in choices.values() for r in items})
    regular, additions, collisions, pronunciation = [], [], [], []
    for k, items in sorted(choices.items()):
        surface = all_surface[k]
        known = {kana(r) for r in base[k][1]} if k in base else set()
        spoken, selected, provenance = [], [], {}
        for normalized, item in items.items():
            reading, source = item["reading"], item["sources"]
            others = sorted(all_surface[owner] for owner in owners[normalized] - {k})
            common_forms = sorted(common[normalized])
            if normalized not in known or "seed" in source:
                spoken.append(reading)
            if others or common_forms:
                collisions.append({"surface":surface,"reading":reading,"sources":source,
                                   "other_terms":others,"common_words":common_forms})
            elif normalized not in known and (len(normalized) >= 3 or k in new):
                selected.append(reading)
                provenance[reading] = source
        if selected and k in base:
            regular.append({"surface":surface,"readings":selected,"sources":provenance})
        if k in new:
            explicit = list(dict.fromkeys(r["reading"] for r in new[k] if kana(r["reading"]) in items))
            if not explicit:
                continue
            traditional = explicit[0]
            plain = next((r for r in explicit[1:] if kana(r) != kana(traditional)), traditional)
            if re.fullmatch("[A-Z]{2,9}", surface):
                letters = "".join(_ENGLISH_LETTER_READINGS[c] for c in surface)
                if kana(traditional) != kana(letters):
                    plain = letters
            additions.append({"surface":surface,"readings":selected,"category":"programming","split":"train",
                              "style":"latin","kind":"name","source":"custom-sources",
                              "sources":provenance,"evidence":new[k]})
        else:
            plain = next(iter(base[k][1]), "")
            traditional = next((r for r in spoken if kana(r) != kana(plain)), "")
        if traditional and plain and (k in new or kana(plain) != kana(traditional)):
            pronunciation.append({"surface":surface,"reading":traditional,"regular":plain,"new":k in new,
                                  "readings":spoken if k in base else [traditional]})
    for name, rows in (("glossary-custom-readings",regular),("glossary-v3-additions",additions),
                       ("reading-collisions",collisions),("pronunciations",pronunciation)):
        write(WORK / f"{name}.jsonl", rows)
    audit = random.Random(1).sample(additions, min(100,len(additions)))
    write(WORK / "additions-sample-100.jsonl",
          [{"surface":r["surface"],"source":r["evidence"][0]["source"],
            "evidence":r["evidence"][0]["evidence"]} for r in audit])
    summary = {"new_candidates":len(candidates),"new_added":len(additions),
               "domain_method":"public-categories" if cpu.exists() else "gemma4",
               "new_no_selection_reading":sum(not r["readings"] for r in additions),
               "new_with_two_pronunciations":sum(r["new"] and kana(r["reading"]) != kana(r["regular"]) for r in pronunciation),
               "new_decisions":dict(Counter("/".join(sorted(decisions[k])) or "unanswered" for k in candidates)),
               "existing_surfaces":len(regular),"existing_readings":sum(len(r["readings"]) for r in regular),
               "collisions":len(collisions),"common_collisions":sum(bool(r["common_words"]) for r in collisions),
               "cross_surface_collisions":sum(bool(r["other_terms"]) for r in collisions),
               "pronunciation_surfaces":len(pronunciation)}
    (WORK / "assembly-summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2)+"\n")
    print(summary, flush=True)


if __name__ == "__main__":
    {"classify":classify, "assemble":assemble}[sys.argv[1]]()

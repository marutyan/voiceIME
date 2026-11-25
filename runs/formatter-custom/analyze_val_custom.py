"""val-customで対象語が上限48の一覧に入らなかった行を、原因ごとに分類する（CPUだけ）。

第2回の統合辞書（562/999の条件）で、Haas初回＋元のQwenの文から選んだ一覧を対象にする。
分類は上から順に当てはめる。
  c  辞書に合成した読みが無い（同音で選択用から外した読みを含む）
  b1 読みは一致・近いが、上限48から押し出された（得点はしきい値75以上）
  b2 慣習読みが選択専用の読みのため、完全一致しか見ない規則で落ちた（通常の読みと同じあいまい照合なら75以上）
  b3 しきい値の直下（あいまい照合の得点が60以上75未満）
  a  仮説の読みが辞書の読みと離れている（得点60未満）。Haasと元のQwenでの書かれ方で分ける
選択の規則を変えた場合に拾える件数も、実装せずに同じ入力で見積もる。
"""
from __future__ import annotations

import json
import multiprocessing
from collections import Counter, defaultdict
from dataclasses import replace

from rapidfuzz.distance import Levenshtein

from evaluate import recognition_form
from voiceime.formatter import glossary
from voiceime.formatter.glossary import GlossaryIndex, _romanized_runs, _text_runs, normalize_kana

from f3_common import CUSTOM_SOURCE, DATA, EXTRA_SOURCE, ROUND2, merged_entries, read

CAP = 48
STATE = {}


def plain_entries(entries):
    """選択専用の読みを通常の読みへ移した辞書（あいまい照合の対象にする見積もり用）。"""
    return [replace(e, readings=tuple(dict.fromkeys(e.readings + e.alt_readings)), alt_readings=()) for e in entries]


def rank_of(index: GlossaryIndex, text: str, surface: str, cap: int, min_score: float = 75.0) -> int | None:
    """capまでの一覧での順位（無ければNone）。"""
    for position, entry in enumerate(index.select(text, max_entries=cap, min_score=min_score)):
        if entry.surface == surface:
            return position
    return None


def entry_score(entry, text: str) -> float:
    """その語だけを索引に入れ、通常の読みと表記のあいまい照合での最高得点を得る（しきい値0）。"""
    index = GlossaryIndex([entry])
    kana_runs = _text_runs(text, "kana", ignore_long_vowel=True)
    latin_runs = _text_runs(text, "latin")
    romanized = _romanized_runs(text)
    keys = index._candidate_key_indexes(kana_runs, latin_runs, romanized)
    return max((index._score_key(index.keys[k], kana_runs, latin_runs, romanized, 0.0) for k in keys), default=0.0)


def uncut_rank(index: GlossaryIndex, text: str, surface: str) -> int | None:
    """候補の取り出しで頻出n-gramを切り捨てない場合の、上限48での順位（見積もり用）。"""
    saved = (glossary.SELECTION_MAX_BIGRAM_POSTINGS, glossary.SELECTION_MAX_TRIGRAM_POSTINGS)
    glossary.SELECTION_MAX_BIGRAM_POSTINGS = glossary.SELECTION_MAX_TRIGRAM_POSTINGS = 10**9
    try:
        return rank_of(index, text, surface, CAP)
    finally:
        glossary.SELECTION_MAX_BIGRAM_POSTINGS, glossary.SELECTION_MAX_TRIGRAM_POSTINGS = saved


def analyze(row: dict) -> dict:
    """1行を分類し、規則を変えた場合の包含も求める。"""
    sample, asr = row["sample"], row["asr"]
    surface, reading = sample["custom"]["surface"], sample["custom"]["reading"]
    text = asr["first_pass"] + "\n" + asr["qwen_hypothesis"]
    entry = STATE["by_surface"].get(surface)
    included = surface in {e["surface"] for e in asr["custom"]["glossary"]}
    forms = {name: recognition_form(sample, asr[field]) for name, field in
             (("haas", "first_pass"), ("qwen", "qwen_hypothesis"))}
    out = {"id": sample["id"], "surface": surface, "reading": reading, "included": included,
           "forms": {k: {"category": v[0], "text": v[1]} for k, v in forms.items()}}
    # 規則を変えた場合の包含（現在の一覧に入っている行も含めて数える）。
    out["estimates"] = {
        "min70": rank_of(STATE["index"], text, surface, CAP, 70.0) is not None,
        "min65": rank_of(STATE["index"], text, surface, CAP, 65.0) is not None,
        "min60": rank_of(STATE["index"], text, surface, CAP, 60.0) is not None,
        "cap64": rank_of(STATE["index"], text, surface, 64) is not None,
        "cap96": rank_of(STATE["index"], text, surface, 96) is not None,
        "alt_fuzzy": rank_of(STATE["plain"], text, surface, CAP) is not None,
        "alt_fuzzy_cap96": rank_of(STATE["plain"], text, surface, 96) is not None,
        "with_homophone_readings": rank_of(STATE["homophone"], text, surface, CAP) is not None,
        "no_posting_cut": uncut_rank(STATE["index"], text, surface) is not None,
        "combined": rank_of(STATE["combined"], text, surface, CAP, 70.0) is not None,
        "list_size": len(asr["custom"]["glossary"]),
    }
    if entry is None:
        out["class"] = "c0"
        return out
    readings = {normalize_kana(r) for r in entry.readings + entry.alt_readings}
    is_alt = normalize_kana(reading) not in {normalize_kana(r) for r in entry.readings}
    out["reading_is_alt"] = is_alt
    # 実際の規則：通常の読みと表記はあいまい照合、選択専用の読みは完全一致だけ（得点99）。
    alt_hit = bool(GlossaryIndex([entry]).select(text, max_entries=1, min_score=99.0))
    out["score_actual"] = max(entry_score(replace(entry, alt_readings=()), text), 99.0 if alt_hit else 0.0)
    out["score_fuzzy"] = entry_score(plain_entries([entry])[0], text)
    # 仮名で書かれた区間は、合成した読みとの正規化編集距離（0は一致）も求める。
    distances = {}
    for name, (category, span) in forms.items():
        if span and all("゠" <= ch <= "ヿ" or "぀" <= ch <= "ゟ" for ch in span):
            a, b = normalize_kana(span), normalize_kana(reading)
            distances[name] = Levenshtein.normalized_distance(a, b)
    out["kana_distance"] = distances
    # 上限なしでの順位。Noneなら、候補の取り出し（頻出n-gramの切り捨て）か優先度の交互選択で落ちている。
    out["rank_uncapped"] = rank_of(STATE["index"], text, surface, 10**6)
    collision = STATE["collisions"].get((surface, normalize_kana(reading)))
    out["collision"] = collision
    if included:
        out["class"] = "included"
    elif normalize_kana(reading) not in readings:
        out["class"] = "c"
    elif out["score_actual"] >= 75:
        out["class"] = "b1"
    elif out["score_fuzzy"] >= 75:
        out["class"] = "b2"
    elif out["score_fuzzy"] >= 60:
        out["class"] = "b3"
    else:
        out["class"] = "a"
    return out


def main() -> None:
    """分類・見積もり・例を data/analysis/ に保存する。"""
    entries = merged_entries(set(), CUSTOM_SOURCE, EXTRA_SOURCE)
    homophones = defaultdict(list)
    for r in read(ROUND2 / "pronunciations.jsonl"):
        homophones[r["surface"]].extend(r["readings"])
    STATE["index"] = GlossaryIndex(entries)
    STATE["plain"] = GlossaryIndex(plain_entries(entries))
    STATE["homophone"] = GlossaryIndex([replace(e, alt_readings=tuple(dict.fromkeys(e.alt_readings + tuple(
        r for r in homophones.get(e.surface, ()) if r not in e.readings)))) for e in entries])
    # 見積もり「combined」：同音の読みも選択専用に足し、選択専用の読みもあいまい照合にし、しきい値を70にする。
    STATE["combined"] = GlossaryIndex(plain_entries([replace(e, alt_readings=tuple(dict.fromkeys(e.alt_readings + tuple(
        r for r in homophones.get(e.surface, ()) if r not in e.readings)))) for e in entries]))
    STATE["by_surface"] = {e.surface: e for e in entries}
    # 同音のため選択用から外した読み（一般語・別の用語）。
    STATE["collisions"] = {}
    for r in read(ROUND2 / "reading-collisions.jsonl"):
        kinds = [k for k, field in (("一般語", "common_words"), ("別の用語", "other_terms")) if r.get(field)]
        STATE["collisions"][(r["surface"], normalize_kana(r["reading"]))] = "・".join(kinds) or "その他"
    samples = read(ROUND2 / "tts/val-custom/manifest.jsonl")
    asr = {r["id"]: r for r in read(ROUND2 / "asr/val-custom/combined.jsonl")}
    rows = [{"sample": s, "asr": asr[s["id"]]} for s in samples]
    with multiprocessing.get_context("fork").Pool(32) as pool:
        results = pool.map(analyze, rows, chunksize=8)
    out = DATA / "analysis"
    out.mkdir(exist_ok=True)
    with (out / "val-custom-rows.jsonl").open("w") as sink:
        for r in results:
            sink.write(json.dumps(r, ensure_ascii=False) + "\n")
    classes = Counter(r["class"] for r in results)
    missing = [r for r in results if not r["included"]]
    by_form = Counter((r["forms"]["haas"]["category"], r["forms"]["qwen"]["category"])
                      for r in missing if r["class"] == "a")
    bins = [0, 1, 40, 50, 60, 70, 75, 101]
    hist = Counter()
    for r in missing:
        score = r.get("score_fuzzy", 0.0)
        for low, high in zip(bins, bins[1:]):
            if low <= score < high:
                hist[f"{low}-{high - 1 if high <= 100 else 100}"] += 1
    distance = Counter()
    for r in missing:
        for name, d in r.get("kana_distance", {}).items():
            distance[(name, "0" if d == 0 else "<=0.2" if d <= 0.2 else "<=0.4" if d <= 0.4 else ">0.4")] += 1
    c_rows = [r for r in missing if r["class"] == "c"]
    c_detail = {"collision": dict(Counter(r["collision"] or "同音の記録なし" for r in c_rows)),
                "asr_kana_equals_reading": sum(any(d == 0 for d in r.get("kana_distance", {}).values()) for r in c_rows),
                "recovered_with_homophone_readings": sum(r["estimates"]["with_homophone_readings"] for r in c_rows)}
    b1_detail = Counter("上限なしなら入る（48からの押し出し）" if r["rank_uncapped"] is not None
                        else "上限なしでも入らない（候補の取り出しで落ちる）" for r in missing if r["class"] == "b1")
    estimates = {k: sum(r["estimates"][k] for r in results) for k in results[0]["estimates"] if k != "list_size"}
    gained = {k: sum(r["estimates"][k] and not r["included"] for r in results) for k in estimates}
    lost = {k: sum(not r["estimates"][k] and r["included"] for r in results) for k in estimates}
    examples = {c: [{k: r[k] for k in ("id", "surface", "reading", "forms") } |
                    {"score_fuzzy": r.get("score_fuzzy"), "reading_is_alt": r.get("reading_is_alt"),
                     "collision": r.get("collision"), "rank_uncapped": r.get("rank_uncapped")}
                    for r in missing if r["class"] == c][:5] for c in classes if c != "included"}
    summary = {"rows": len(results), "included": sum(r["included"] for r in results), "classes": dict(classes),
               "a_by_forms": {f"{h}/{q}": n for (h, q), n in by_form.most_common()},
               "missing_score_hist": dict(hist), "missing_kana_distance": {f"{a}:{b}": n for (a, b), n in sorted(distance.items())},
               "c_detail": c_detail, "b1_detail": dict(b1_detail),
               "missing_alt_reading": sum(bool(r.get("reading_is_alt")) for r in missing),
               "estimates_included": estimates, "estimates_gained": gained, "estimates_lost": lost,
               "saturated_lists": sum(r["estimates"]["list_size"] == CAP for r in results),
               "examples": examples}
    (out / "val-custom-summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n")
    print(json.dumps({k: v for k, v in summary.items() if k != "examples"}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()

"""型1・3・4・5の言い直しの行を、既存の文に規則で語句を差し込んで作る（CPU、専用GPUサーバ）。

元の文（言い直しの無い行）の印つきの話し言葉に、型ごとの語句を差し込み、正解文は型の決まりに従って作る。
  型1（評価用だけ）：用語と助詞を「、」とフィラーを挟んで繰り返す。正解は元の文のまま（1回だけ書く）。
  型3：用語と助詞の直後に合図の語を差し込み、置き換えずに続ける。正解は元の文のまま（用語を残す）。
  型4：用語Yの前に、読みの近い別の用語Xと同じ助詞、フィラーを差し込む（合図の語は無い）。正解は元の文のまま（Yだけ）。
  型5：「Bの<名詞><を・が・は・に・で>」を「AとB、Bの<名詞><も・にも・でも>」に替える。正解も同じに替える（両方残す）。
学習用の元の文はF3b-subの学習材料（第1版と第3弾の行）、評価用（val-selfcorr）の元の文は第1版のval（2,000行）から
選び、評価のvalに使っていない1,000行を先に使う。用語は学習用の辞書の語だけを使い、held-out、test-novel、novel-customの語は使わない。
元の文1行からは1行だけ作る。出力は ~/voiceime-work-f4sc/data/rules/<学習か評価>-t<型>.jsonl。
"""
from __future__ import annotations

import json
import random
import re
import sys
import unicodedata
from collections import Counter, defaultdict
from pathlib import Path

HOME = Path.home()
F4 = HOME / "voiceime-work-f4sc"
TRAIN = HOME / "voiceime-work-f3b/data/F3b-sub/train.jsonl"
VAL_ALL = F4 / "data/inputs/val.jsonl"
VAL_EVAL = HOME / "voiceime-work-fr3/inputs/manifest-val-no-audio.jsonl"
POOL = HOME / "voiceime-work-f3custom/data/training-glossary-f3.jsonl"
CONFUSABLES = F4 / "data/inputs/confusables-train.jsonl"
GLOSSARY_V2 = F4 / "data/inputs/glossary-v2.jsonl"
# 使わない語：held-outとtest-novelの除外語（学習側の除外と同じ）、test-novelとnovel-customの語。
HELDOUT = HOME / "voiceime-work-asr/r3-twopass-20261122/terms/exclude-v2-plus-heldout.txt"
NOVEL_SETS = (HOME / "voiceime-work-fr3/inputs/test-novel-20261122/test-novel.jsonl",
              HOME / "voiceime-work-custom/round2/tts/novel-custom/manifest.jsonl")
OUT = F4 / "data/rules"
# 作る行数（学習用は調査の結果から決めた。評価用は各型100行）。
# 作る順。学習用は元の文が十分あるので型3→型4→型5、評価用は元の文の条件が厳しい型から（型5→型4→型3→型1）。
COUNTS = {"train": {"3": 1000, "4": 1200, "5": 1000}, "val": {"5": 100, "4": 100, "3": 100, "1": 100}}

MARK = re.compile(r"\{([^{}]*)\}|\[\[([^|\]]+)\|([^\]]+)\]\]")
TERM = re.compile(r"\[\[([^|\]]+)\|([^\]]+)\]\]")
FILLERS = ["えーと", "えっと", "あの", "あのー", "その", "まあ", "えー", "うーん"]
# 型3の合図の語。「やっぱり」は訂正でない意味（「やっぱり難しい」）でも使うため入れない。
MARKERS_T3 = ["訂正で", "じゃなくて", "いや", "あ、違う", "ごめん、間違えた", "っていうか", "あ、いや"]
PARTICLES = ("を", "の", "で", "が", "は", "に")
# 型5で名詞の後ろの助詞を、追加を表す形へ替える対応。「に」「で」は後ろが漢字・カタカナの場合だけ
# （「について」「による」「での」を「にもついて」のように割らないため）。「を・が・は」は後ろが「も・の」でない場合だけ。
T5_PARTICLES = {"を": "も", "が": "も", "は": "も", "に": "にも", "で": "でも"}
# 「に関する」「に対して」「に向けて」「に従って」「に沿って」「に際して」「に基づき」の「に」も割らない。
T5_TAIL = re.compile(r"の([ァ-ヶー一-龯]{1,6})(?:([をがは])(?![もの])|([にで])(?=[ァ-ヶ一-龯])(?![関対向従沿際基]))")
# 型5でBの直前に来てよい文字（文頭、句読点、フィラーの後、主題や場所の助詞の後）。「このB」のような連体修飾の後は除く。
SENT_HEAD = ("", "、", "。", "}", "は", "で", "に", "も")


def key(surface: str) -> str:
    """大小文字と全半角の違いを除いた表記の鍵（f3_common.key と同じ）。"""
    return unicodedata.normalize("NFKC", surface).casefold()


def read(path: Path) -> list[dict]:
    """JSONLを順序どおりに読む。"""
    with Path(path).open(encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def write(path: Path, rows: list[dict]) -> None:
    """JSONLを1行1件で書く。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as f:
        for row in rows:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")


def excluded_keys() -> set[str]:
    """使ってはいけない語の鍵。"""
    keys = {key(line.strip()) for line in HELDOUT.read_text(encoding="utf-8").splitlines() if line.strip()}
    for path in NOVEL_SETS:
        for r in read(path):
            keys.update(key(s) for s in r.get("terms", []) + r.get("novel_terms", []))
            if isinstance(r.get("custom"), dict):
                keys.add(key(r["custom"]["surface"]))
    keys.update(key(r["surface"]) for r in read(GLOSSARY_V2) if r["split"] != "train")
    return keys


class Vocabulary:
    """学習用の辞書の語のうち使ってよい語と、その読み。"""

    def __init__(self) -> None:
        self.excluded = excluded_keys()
        self.readings = {r["surface"]: r["readings"] for r in read(POOL)}

    def allowed(self, surface: str, reading: str | None = None) -> bool:
        """辞書にあり除外語でない（読みを指定したら辞書の読みの1つ）。"""
        if surface not in self.readings or key(surface) in self.excluded:
            return False
        return reading is None or reading in self.readings[surface]


def render(marked: str) -> tuple[str, str]:
    """印つきの話し言葉から、カタカナ読みの文と英字を残した文（datagen/text の render_spoken と同じ）。"""
    kana = re.sub(r"\{([^{}]*)\}", r"\1", TERM.sub(lambda m: m.group(2).strip(), marked))
    mixed = re.sub(r"\{([^{}]*)\}", r"\1", TERM.sub(lambda m: m.group(1).strip(), marked))
    return kana, mixed


def base_ok(row: dict, vocab: Vocabulary) -> bool:
    """差し込みの元に使える行：言い直し・箇条書きが無く、読みの書き換えの規則が無く、用語がすべて使ってよい語。"""
    tags = set(row.get("tags") or [])
    if tags & {"self_correction", "list", "no_change"} or row.get("katakana_terms") or row.get("cue_rewrite"):
        return False
    marks = TERM.findall(row["spoken_marked"])
    if not marks or "\n" in row["target_text"]:
        return False
    return all(vocab.allowed(s, r) for s, r in marks)


def finish(base: dict, marked: str, target: str, kind: str, new_terms: list[str], split: str, number: int,
           vocab: Vocabulary, rng: random.Random) -> dict:
    """差し込み後の行を、第1版の音声の無い行と同じ欄で作る。一覧は元の一覧に新しく話した語を足したもの。"""
    kana, mixed = render(marked)
    glossary = list(base["glossary"])
    have = {g["surface"] for g in glossary}
    for s in new_terms:
        if s not in have:
            glossary.insert(rng.randrange(len(glossary) + 1), {"surface": s, "readings": vocab.readings[s]})
            have.add(s)
    spoken_terms = list(dict.fromkeys(s for s, _ in TERM.findall(marked)))
    terms = [s for s in spoken_terms if re.search(r"(?<![A-Za-z0-9])" + re.escape(s) + r"(?![A-Za-z0-9])", target)]
    tags = ["self_correction"] if kind != "5" else []
    tags += [t for t in base.get("tags", []) if t in ("instruction_like", "english_phrase")]
    prefix = "selfcorr" if split == "train" else "valsc"
    return {
        "id": f"{prefix}-t{kind}-{number:05d}", "split": split if split == "train" else "val-selfcorr",
        "spoken_text": kana, "spoken_text_kana": kana, "spoken_text_mixed": mixed, "target_text": target,
        "terms": terms, "glossary": glossary, "source": "synthetic-selfcorr-rule", "domain": base.get("domain"),
        "fillers": len(re.findall(r"\{[^{}]*\}", marked)), "tags": tags, "usecase": base.get("usecase"),
        "spoken_marked": marked, "est_seconds": round(len(re.sub(r"[、。，．,.!?！？\s]", "", kana)) / 6.0, 1),
        "gen_id": base.get("gen_id"), "base_id": base["id"], "selfcorr_type": kind,
    }


def term_sites(marked: str, particles=PARTICLES, allow_bare: bool = False) -> list[tuple[re.Match, str]]:
    """用語の印と、その直後の助詞（allow_bare なら読点の前の助詞なしも）の組。"""
    sites = []
    for m in TERM.finditer(marked):
        nxt = marked[m.end():m.end() + 1]
        if nxt in particles:
            sites.append((m, nxt))
        elif allow_bare and nxt == "、":
            sites.append((m, ""))
    return sites


def make_t1(base: dict, rng: random.Random, vocab: Vocabulary) -> tuple[str, str, list[str]] | None:
    """型1：用語と助詞を繰り返す。"""
    marked = base["spoken_marked"]
    sites = [(m, p) for m, p in term_sites(marked) if marked[m.start() - 2:m.start()] != p + "、"]
    if not sites:
        return None
    m, p = rng.choice(sites)
    chunk = m.group(0) + p
    gap = "、" + (f"{{{rng.choice(FILLERS)}}}、" if rng.random() < 0.4 else "")
    return marked[:m.start()] + chunk + gap + marked[m.start():], base["target_text"], []


def make_t3(base: dict, rng: random.Random, vocab: Vocabulary) -> tuple[str, str, list[str]] | None:
    """型3：用語と助詞の直後に合図の語を言い、置き換えずに続ける。続きの句に用語が無い位置に限る。"""
    marked = base["spoken_marked"]
    sites = []
    for m, p in term_sites(marked):
        rest = marked[m.end() + 1:]
        clause = re.split(r"[、。？！]", rest, maxsplit=1)[0]
        # 「での」「による」のような続きの助詞を合図で割ると不自然なため、続きが助詞で始まる位置は除く
        if (len(clause) >= 2 and not re.search(r"\[\[|\{", clause) and re.match(r"[ぁ-んァ-ヶ一-龯]", rest)
                and not re.match(r"(の|は|も|と|よ|へ|や|か|まで|から|より)", rest)):
            sites.append((m, p))
    if not sites:
        return None
    m, p = rng.choice(sites)
    word = rng.choice(MARKERS_T3)
    after = f"{{{rng.choice(FILLERS)}}}、" if rng.random() < 0.3 else ""
    pos = m.end() + len(p)
    return marked[:pos] + f"、{word}、" + after + marked[pos:], base["target_text"], []


class T4Picker:
    """型4のX（Yと読みの近い、使ってよい別の語）を選ぶ。"""

    def __init__(self, vocab: Vocabulary, known: set[str]) -> None:
        self.by_surface = {}
        for r in read(CONFUSABLES):
            cands = [(c["surface"], c["reading"]) for c in r["confusables"]
                     if c["surface"] in known and vocab.allowed(c["surface"], c["reading"])]
            if cands:
                self.by_surface[r["surface"]] = cands


def make_t4(base: dict, rng: random.Random, vocab: Vocabulary, picker: T4Picker) -> tuple[str, str, list[str]] | None:
    """型4：Yの前に、読みの近いXと同じ助詞、フィラーを差し込む。"""
    marked = base["spoken_marked"]
    spoken = {s for s, _ in TERM.findall(marked)}
    sites = []
    for m, p in term_sites(marked, allow_bare=True):
        cands = [(s, r) for s, r in picker.by_surface.get(m.group(1), []) if s not in spoken]
        if cands:
            sites.append((m, p, cands))
    if not sites:
        return None
    m, p, cands = rng.choice(sites)
    x, reading = rng.choice(cands)
    head = f"{{{rng.choice(FILLERS)}}}、" if rng.random() < 0.5 and marked[max(0, m.start() - 1):m.start()] in ("", "、", "。") else ""
    inserted = f"{head}[[{x}|{reading}]]{p}、{{{rng.choice(FILLERS)}}}、"
    return marked[:m.start()] + inserted + marked[m.start():], base["target_text"], [x]


def make_t5(base: dict, rng: random.Random, vocab: Vocabulary, by_domain: dict[str, list[str]]
            ) -> tuple[str, str, list[str]] | None:
    """型5：「Bの<名詞><を・が・は・に・で>」を「AとB、Bの<名詞><も・にも・でも>」に替える（文頭か読点・句点の後の位置に限る）。"""
    marked, target = base["spoken_marked"], base["target_text"]
    spoken = {s for s, _ in TERM.findall(marked)}
    sites = []
    for m in TERM.finditer(marked):
        tail = T5_TAIL.match(marked[m.end():])
        if not tail or marked[max(0, m.start() - 1):m.start()] not in SENT_HEAD:
            continue
        b = m.group(1)
        # Bを2回以上話した文（「Bの、Bの」の繰り返し）は、型1と混ざるため除く
        if len(re.findall(r"\[\[" + re.escape(b) + r"\|", marked)) != 1:
            continue
        particle = tail.group(2) or tail.group(3)
        old_t = f"{b}の{tail.group(1)}{particle}"
        if target.count(old_t) != 1 or marked.count(m.group(0) + tail.group(0)) != 1:
            continue
        t_pos = target.find(old_t)
        if target[max(0, t_pos - 1):t_pos] not in SENT_HEAD:
            continue
        sites.append((m, tail, old_t))
    if not sites:
        return None
    m, tail, old_t = rng.choice(sites)
    cands = [a for a in by_domain.get(base.get("domain"), []) if a not in spoken and a != m.group(1)]
    if not cands:
        return None
    a = rng.choice(cands)
    ra = vocab.readings[a][0]
    conj = "と" if rng.random() < 0.7 else "や"
    noun, also = tail.group(1), T5_PARTICLES[tail.group(2) or tail.group(3)]
    new_s = f"[[{a}|{ra}]]{conj}{m.group(0)}、{m.group(0)}の{noun}{also}"
    new_t = f"{a}{conj}{m.group(1)}、{m.group(1)}の{noun}{also}"
    marked = marked[:m.start()] + new_s + marked[m.end() + len(tail.group(0)):]
    return marked, target.replace(old_t, new_t, 1), [a]


def main() -> None:
    """学習用と評価用の行を型ごとに作って保存する。"""
    vocab = Vocabulary()
    train = read(TRAIN)
    # 学習材料に現れる用語（Xや並列のAは、利用者が話しそうな既知の語から選ぶ）と分野ごとの一覧。
    usage = Counter(s for r in train for s in r.get("terms", []))
    known = {s for s, n in usage.items() if vocab.allowed(s)}
    by_domain = defaultdict(list)
    for r in train:
        if r["id"].startswith(("synth-train-", "train-v3-")):
            for s in r.get("terms", []):
                if s in known:
                    by_domain[r.get("domain")].append(s)
    by_domain = {d: sorted(set(v)) for d, v in by_domain.items()}
    picker = T4Picker(vocab, known)
    eval_ids = {r["id"] for r in read(VAL_EVAL)}
    bases = {
        "train": [r for r in train if r["id"].startswith(("synth-train-", "train-v3-")) and base_ok(r, vocab)],
        # 評価のvalに使っていない行を先に使い、足りない分だけ評価のvalの行を元にする（学習の文とは重ならない）
        "val": [r for r in read(VAL_ALL) if r["id"] not in eval_ids and base_ok(r, vocab)]
               + [r for r in read(VAL_ALL) if r["id"] in eval_ids and base_ok(r, vocab)],
    }
    makers = {"1": make_t1, "3": make_t3, "4": lambda b, g, v: make_t4(b, g, v, picker),
              "5": lambda b, g, v: make_t5(b, g, v, by_domain)}
    report = {"bases": {k: len(v) for k, v in bases.items()}, "known_terms": len(known),
              "t4_surfaces_with_confusables": len(picker.by_surface)}
    for split, counts in COUNTS.items():
        used: set[str] = set()
        rng = random.Random(f"f4sc-{split}")
        order = list(bases[split])
        if split == "train":
            rng.shuffle(order)
        else:
            # 評価のvalに使っていない行を先に保ったまま、それぞれの中で並べ替える
            unused = [r for r in order if r["id"] not in eval_ids]
            rest = [r for r in order if r["id"] in eval_ids]
            rng.shuffle(unused)
            rng.shuffle(rest)
            order = unused + rest
        for kind, n in counts.items():
            rows = []
            krng = random.Random(f"f4sc-{split}-t{kind}")
            for base in order:
                if len(rows) >= n:
                    break
                if base["id"] in used:
                    continue
                made = makers[kind](base, krng, vocab)
                if made is None:
                    continue
                marked, target, new_terms = made
                used.add(base["id"])
                rows.append(finish(base, marked, target, kind, new_terms, split, len(rows) + 1, vocab, krng))
            if len(rows) < n:
                raise ValueError(f"{split} 型{kind}: {len(rows)}/{n}行しか作れない")
            write(OUT / f"{split}-t{kind}.jsonl", rows)
            report[f"{split}-t{kind}"] = len(rows)
    (OUT / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=1) + "\n")
    print(json.dumps(report, ensure_ascii=False))


if __name__ == "__main__":
    sys.exit(main())

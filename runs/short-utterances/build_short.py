"""短い発話の追加行（F7-short）と評価集合 val-short を作る（CPU、faculty）。

使い方（~/voiceime-work-f7short で、~/voiceime-work-f3b/score-env.sh 相当の環境）：
  build_short.py tts-inputs  # 合成音声にかける行（学習用の (a)(b) と val-short の候補）を data/tts-input.jsonl へ
  build_short.py material    # ASRの後。学習用の追加行、F7-short の材料、val-short の入力を作る
  build_short.py lists       # val-short の上限48の一覧（~/voiceime-work-f3custom/cpu-env.sh の環境）

追加行の作り方は F4-sc・F5-sc と同じく「音声の無い行」（実ASRのファイルに行を持たない）で、学習コードの
`--allow-partial-asr --asr-noise-prob 1.0` の扱いに乗せる。条件Dの欄の埋め方は次の2通り。
  - spoken_marked を持つ行：学習コードが取り出しのたびに simulate_asr_noise で1回目と区間結合文を作る（F4-sc と同じ）。
  - spoken_marked を持たない行：1回目と区間結合文は spoken_text（`--input-field` の既定）の文をそのまま使う。
    ここに合成音声を実際にHaasへかけた1回目の出力を入れ、実際のASRの癖（「うん」→「うむ」など）を学習に入れる。
どちらも補助ASR（Qwen）の文は無い（既存の音声の無い行と同じ）。一覧は学習時に選ばれる（上限20、混ぜる語最大8）。
"""
from __future__ import annotations

import json
import random
import re
import sys
import unicodedata
from collections import Counter
from pathlib import Path

import phrases as P
from build_rules import TERM, Vocabulary, key, read, write

HOME = Path.home()
F7 = HOME / "voiceime-work-f7short"
DATA = F7 / "data"
F5_TRAIN = HOME / "voiceime-work-f5sc/data/F5-sc/train.jsonl"
NOVEL = HOME / "voiceime-work-fr3/inputs/test-novel-20261122"
# 評価で使う用語集（eval-f6ref.sh の --glossary と同じ3ファイル）。用語の読みと同じ語句を除くときに使う。
EVAL_GLOSSARIES = (NOVEL / "glossary-v1.jsonl", NOVEL / "glossary-v2.jsonl",
                   HOME / "voiceime-work-f3custom/data/glossary-v3-additions-f3.jsonl")
POOL = HOME / "voiceime-work-f3custom/data/training-glossary-f3.jsonl"
SEED = 20261127
# 合成音声の声の数（同じ語句を何通りの声で読ませるか）。
VOICES = {"train-a": 4, "train-b1": 12, "train-b2": 6, "val-a": 2, "val-b1": 3, "val-b2": 4}
# (c) で使う用語の条件：読みの長さ（カタカナの文字数）と、F5-sc の学習材料での出現回数の下限。
C_READING_LEN = (2, 7)
C_MIN_COUNT = 3
# (c) の評価用の用語の数と、学習用の行数。
C_VAL_TERMS = 90
C_TRAIN_ROWS = 1200


def to_katakana(text: str) -> str:
    """ひらがなをカタカナにする（読みの比較用）。"""
    return "".join(chr(ord(c) + 0x60) if "ぁ" <= c <= "ゖ" else c for c in text)


def bare(text: str) -> str:
    """句読点・記号・空白を除いた文字列（CERの正規化に近い）。"""
    return "".join(c for c in unicodedata.normalize("NFKC", text)
                   if not (c.isspace() or unicodedata.category(c).startswith(("P", "S"))))


def all_readings() -> set[str]:
    """学習用の辞書と評価の用語集にある全ての読み（カタカナ）。"""
    out = set()
    for path in (POOL, *EVAL_GLOSSARIES):
        for r in read(path):
            out.update(r.get("readings") or [])
    return out


def a_phrases() -> list[dict]:
    """(a) の語句。用語の読みと同じ語句（カタカナにした読みが用語の読みと一致する）は除く。"""
    readings = all_readings()
    out, dropped = [], []
    for group, items in P.A_GROUPS.items():
        for surface, reading in items:
            kata = bare(to_katakana(reading))
            if kata in readings:
                dropped.append(surface)
                continue
            out.append({"group": group, "surface": surface, "reading": reading, "split": P.split_of(surface)})
    print(f"(a) 語句 {len(out)}（用語の読みと同じため除いた語句: {dropped}）", flush=True)
    return out


def a_target(surface: str) -> str:
    """(a) の正解文。問いかけ（「？」で終わる）以外は句点で終える。"""
    return surface if surface.endswith(("？", "！")) else surface + "。"


def c_terms(vocab: Vocabulary) -> list[tuple[str, str]]:
    """(c) の用語：使ってよい語のうち、英字を含み、読みが短く、F5-sc の学習材料に一定回数以上現れる語と、その読み。"""
    counts = Counter()
    for r in read(F5_TRAIN):
        counts.update(r.get("terms") or [])
    out = []
    for surface, readings in sorted(vocab.readings.items()):
        if not re.search(r"[A-Za-z]", surface) or counts[surface] < C_MIN_COUNT or not vocab.allowed(surface):
            continue
        reading = readings[0]
        if C_READING_LEN[0] <= len(reading) <= C_READING_LEN[1] and re.fullmatch(r"[ァ-ヶー]+", reading):
            out.append((surface, reading))
    return out


def tts_row(row_id: str, split: str, marked: str, target: str, terms: list[dict], kind: str, extra: dict) -> dict:
    """合成音声の入力の1行（data/text と同じ欄。split は合成音声の声の割り当てに使う）。"""
    kana = re.sub(r"\{([^{}]*)\}", r"\1", TERM.sub(lambda m: m.group(2), marked))
    mixed = re.sub(r"\{([^{}]*)\}", r"\1", TERM.sub(lambda m: m.group(1), marked))
    return {"id": row_id, "split": split, "spoken_text": kana, "spoken_text_kana": kana, "spoken_text_mixed": mixed,
            "target_text": target, "terms": [t["surface"] for t in terms], "glossary": terms,
            "source": "synthetic-short", "domain": "short", "fillers": len(re.findall(r"\{[^{}]*\}", marked)),
            "tags": [], "spoken_marked": marked, "short_kind": kind, **extra}


def build_tts_inputs() -> None:
    """合成音声にかける行を作る。学習用は (a)(b) の語句（実際のASRの出力を学習の入力に使う）、
    評価用は val-short の候補（(a)(b)(c)。ASRの後に合成の失敗を除いて行数をそろえる）。"""
    vocab = Vocabulary()
    rng = random.Random(SEED)
    rows = []
    phrases_a = a_phrases()
    for p in phrases_a:
        for split, n in (("train", VOICES["train-a"]), ("val", VOICES["val-a"])):
            if p["split"] not in (split, "both"):
                continue
            for v in range(n if not (split == "val" and p["surface"] in P.KNOWN_FAILURES) else 3 * n):
                rows.append(tts_row(f"f7s-{split}-a-{len(rows):05d}", "train" if split == "train" else "test-synth",
                                    p["surface"], a_target(p["surface"]), [], "a",
                                    {"short_group": p["group"], "phrase": p["surface"], "phrase_reading": p["reading"],
                                     "known_failure": p["surface"] in P.KNOWN_FAILURES}))
    for split in ("train", "val"):
        combos = [(f,) for f in P.B_FILLERS] + list(P.B_COMBOS_TRAIN if split == "train" else P.B_COMBOS_VAL)
        for combo in combos:
            n = VOICES[f"{split}-b1" if len(combo) == 1 else f"{split}-b2"]
            marked = "、".join(f"{{{f}}}" for f in combo)
            for _ in range(n):
                rows.append(tts_row(f"f7s-{split}-b-{len(rows):05d}", "train" if split == "train" else "test-synth",
                                    marked, "", [], "b", {"phrase": "、".join(combo)}))
    # (c) 評価用：学習用と重ならない用語で、末尾の語句（3割は前に (a) の語）を付けた発話。
    terms = c_terms(vocab)
    rng.shuffle(terms)
    val_terms, train_terms = terms[:C_VAL_TERMS], terms[C_VAL_TERMS:]
    for surface, reading in val_terms:
        rows.append(c_row(f"f7s-val-c-{len(rows):05d}", "test-synth", surface, reading, rng))
    write(DATA / "tts-input.jsonl", rows)
    # (c) 学習用は音声を作らない（spoken_marked から学習時に加工する）。用語の組をここで決めて残す。
    write(DATA / "c-terms.jsonl", [{"surface": s, "reading": r, "split": "val"} for s, r in val_terms]
          + [{"surface": s, "reading": r, "split": "train"} for s, r in train_terms])
    print(json.dumps({"tts_rows": len(rows), "by": Counter(f"{r['id'].split('-')[1]}-{r['short_kind']}" for r in rows),
                      "c_terms": {"val": len(val_terms), "train_pool": len(train_terms)}}, ensure_ascii=False), flush=True)


def c_row(row_id: str, split: str, surface: str, reading: str, rng: random.Random) -> dict:
    """(c) の1行：用語＋末尾の語句。3割は前に (a) の語、1割は前につなぎ言葉を置く。"""
    tail_surface, tail_reading = rng.choice(P.C_TAIL_LIST)
    head_marked = head_target = ""
    r = rng.random()
    if r < 0.3:
        head_target, head_reading = rng.choice(P.C_HEAD_LIST)
        head_marked = head_target
    elif r < 0.4:
        head_marked = "{" + rng.choice(("えーと", "あの", "えっと", "まあ")) + "}、"
    marked = f"{head_marked}[[{surface}|{reading}]]{tail_surface}"
    target = a_target(f"{head_target}{surface}{tail_surface}")
    return tts_row(row_id, split, marked, target, [{"surface": surface, "readings": [reading]}], "c",
                   {"phrase": f"{head_target}{surface}{tail_surface}"})


def edit_distance(a: str, b: str) -> int:
    """文字単位の編集距離。"""
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


def ratio(a: str, b: str) -> float:
    """編集距離を長い方の長さで割った値（0が一致）。"""
    return edit_distance(a, b) / max(1, len(a), len(b))


# つなぎ言葉の、ASRが書く語形（asr_noise.FILLER_RENDERINGS の語形に「なんか」「はぁ」などを足したもの）。
FILLER_FORMS = ("えーっと", "えーと", "ええと", "えっと", "あのー", "あの", "うーん", "うん", "んー", "ん", "えー", "ええ", "え",
                "あー", "ああ", "あ", "まあ", "ま", "なんか", "その", "はぁ", "ふむ", "うむ", "む")
# 単独でも (a) の語として話される語形。つなぎ言葉の入力にこれが入ると、正解を空にするか語として残すかを決められない。
CONFLICT_FORMS = {"うん", "うむ", "ええ", "ふむ"}


def filler_tokens(text: str) -> list[str] | None:
    """句読点を除いた文を、つなぎ言葉の語形だけに区切れれば区切りを返す（区切れなければ None）。"""
    t = bare(text)
    best: list[list[str] | None] = [None] * (len(t) + 1)
    best[0] = []
    for i in range(len(t)):
        if best[i] is None:
            continue
        for form in FILLER_FORMS:
            if t.startswith(form, i) and best[i + len(form)] is None:
                best[i + len(form)] = best[i] + [form]
    return best[len(t)] if t else []


def kana_distance(hyp: str, references: list[str]) -> int:
    """認識文と、話した語句の書き方（表記・読み）のどれかとの最小の編集距離（カタカナと小文字にそろえる）。"""
    h = to_katakana(bare(hyp)).casefold()
    return min(edit_distance(h, to_katakana(bare(r)).casefold()) for r in references)


def tolerance(m: dict) -> int:
    """許す編集距離：読みの長さの3分の1（最低1）。「うん」→「うむ」のような1文字の違いは許す。"""
    return max(1, int(0.34 * len(bare(m.get("phrase_reading") or m["spoken_text_kana"]))))


def references(m: dict) -> list[str]:
    """話した語句の書き方（表記、読み、カタカナ読みの文、英字を残した文）。"""
    refs = [m["spoken_text_kana"], m["spoken_text_mixed"]]
    if m["short_kind"] == "a":
        refs += [m["phrase"], m["phrase_reading"]]
    return refs


def extra_is_filler(hyp: str, m: dict) -> bool:
    """認識文が語句をそのまま含む場合、残りの部分がつなぎ言葉の語形だけ（(a) の語を含まない）か。
    語句の前後に合成音声が作った別の語（「うん、共有して」の「うん」など）を、正解文で消す学習例にしないため。
    語句を含まない認識文（「うむ」「りょーかい」のような書き違い）は対象外で、真を返す。"""
    h = to_katakana(bare(hyp))
    for ref in (m["phrase"], m["phrase_reading"]):
        r = to_katakana(bare(ref))
        if r and r in h:
            rest = h.replace(r, "", 1)
            hira = "".join(chr(ord(c) - 0x60) if "ァ" <= c <= "ヶ" else c for c in rest)
            tokens = filler_tokens(hira)
            return tokens is not None and not set(tokens) & CONFLICT_FORMS
    return True


def tts_ok(m: dict, a: dict) -> bool:
    """合成音声が語句どおりに読めたか。合成音声は短い文の前後に余計な語を作ることが多いため、ASRの癖と区別して除く。

    (a)(c)：Qwen の1回目が語句と許す距離以内で、Haas・Qwen とも語句より3文字以上長くない。
    (b)：Qwen か Haas の1回目が、つなぎ言葉の語形だけに区切れる。
    """
    haas, qwen = a["haas_first_pass_hyp"], a["qwen06_first_pass_hyp"]
    if m["short_kind"] == "b":
        return filler_tokens(qwen) is not None or filler_tokens(haas) is not None
    refs = references(m)
    longest = max(len(to_katakana(bare(r))) for r in refs)
    tol = tolerance(m) + (1 if m["short_kind"] == "c" else 0)
    return (kana_distance(qwen, refs) <= tol
            and all(len(bare(h)) <= longest + 2 for h in (haas, qwen)))


def a_bare_forms() -> set[str]:
    """(a) の語句の、句読点を除いた表記と読み（(b) の入力がこれと同じになる行を除くため）。"""
    out = set()
    for items in P.A_GROUPS.values():
        for surface, reading in items:
            out.update({bare(surface), bare(reading), to_katakana(bare(reading))})
    return out | {"うむ", "ウム"}


def audio_rows() -> list[dict]:
    """合成音声の行に認識結果と、合成の失敗の判定を付けて返す。"""
    asr = {r["id"]: r for r in read(F7 / "asr/asr.jsonl")}
    out = []
    for m in read(F7 / "tts/manifest.jsonl"):
        a = asr[m["id"]]
        out.append({**m, "first": a["haas_first_pass_hyp"], "combined": a["segment_merge_hyp"],
                    "qwen": a["qwen06_first_pass_hyp"], "tts_ok": tts_ok(m, a)})
    return out


def base_row(row_id: str, kind: str, target: str, extra: dict) -> dict:
    """追加行の共通の欄（第1版の音声の無い行と同じ欄に、短い発話の種類を足したもの）。"""
    return {"id": row_id, "split": "train", "target_text": target, "terms": [], "glossary": [],
            "source": "synthetic-short", "domain": "short", "fillers": 0, "tags": [], "short_kind": kind, **extra}


def marked_row(row_id: str, kind: str, marked: str, target: str, terms: list[dict], extra: dict) -> dict:
    """spoken_marked を持つ行（学習時に simulate_asr_noise で認識文を作る）。"""
    kana = re.sub(r"\{([^{}]*)\}", r"\1", TERM.sub(lambda m: m.group(2), marked))
    mixed = re.sub(r"\{([^{}]*)\}", r"\1", TERM.sub(lambda m: m.group(1), marked))
    row = base_row(row_id, kind, target, extra)
    row.update({"spoken_text": kana, "spoken_text_kana": kana, "spoken_text_mixed": mixed, "spoken_marked": marked,
                "terms": [t["surface"] for t in terms], "glossary": terms,
                "fillers": len(re.findall(r"\{[^{}]*\}", marked)),
                "est_seconds": round(len(re.sub(r"[、。，．,.!?！？\s]", "", kana)) / 6.0, 1)})
    return row


def fixed_row(row_id: str, kind: str, asr_text: str, spoken_kana: str, target: str, extra: dict) -> dict:
    """spoken_marked を持たない行。1回目と区間結合文は spoken_text（＝ここに入れた認識文）のまま使われる。
    spoken_text_kana は話した語句（学習時の正解の用語の判定に使う欄）。"""
    row = base_row(row_id, kind, target, extra)
    row.update({"spoken_text": asr_text, "spoken_text_kana": spoken_kana, "spoken_text_mixed": spoken_kana,
                "est_seconds": round(len(bare(spoken_kana)) / 6.0, 1)})
    return row


def render_fillers(combo: tuple[str, ...], rng: random.Random) -> str:
    """つなぎ言葉の組を、Haas が書く語形（asr_noise.FILLER_RENDERINGS の割合）と句読点で1通り書く。"""
    from asr_noise import FILLER_RENDERINGS
    pieces = []
    for form in combo:
        choices = FILLER_RENDERINGS.get(form)
        piece = rng.choices([c[0] for c in choices], weights=[c[1] for c in choices])[0] if choices else form
        if piece:
            pieces.append(piece)
    if not pieces:
        return ""
    # 読点は話し言葉の約6割、「...」は約1割、文末の句点は約4割（asr_noise の既定値に合わせた）。
    text = pieces[0]
    for piece in pieces[1:]:
        text += ("、" if rng.random() < 0.62 else "...") if rng.random() < 0.72 else ""
        text += piece
    r = rng.random()
    return text + ("。" if r < 0.4 else "..." if r < 0.5 else "")


def build_train_rows(audio: list[dict], vocab: Vocabulary) -> tuple[list[dict], dict]:
    """学習用の追加行 (a)(b)(c) を作る。"""
    rng = random.Random(SEED + 1)
    rows, report = [], Counter()
    a_forms = a_bare_forms()
    # (a) spoken_marked の行：語句ごとに3行（2行目以降は4割の確率で前につなぎ言葉）。
    for p in a_phrases():
        if p["split"] not in ("train", "both"):
            continue
        spoken = p["surface"] if p["surface"].endswith(("？", "！")) else p["surface"] + "。"
        for k in range(3):
            marked = spoken
            if k >= 1 and rng.random() < 0.4:
                marked = "{" + rng.choice(("えーと", "あの", "えっと", "うーん", "まあ", "あのー")) + "}、" + spoken
            rows.append(marked_row(f"f7s-a-{len(rows):05d}", "a", marked, a_target(p["surface"]), [],
                                   {"phrase": p["surface"], "short_group": p["group"], "asr_source": "simulated"}))
            report["a_simulated"] += 1
    # (a) 実際のASRの行：合成音声を Haas にかけた1回目。声ごとに1行（同じ認識文が複数の声で出た場合も残し、
    # 「うん」→「うむ」のような癖が出た頻度をそのまま学習の重みにする）。
    for m in audio:
        if not m["id"].startswith("f7s-train-a-"):
            continue
        if not m["tts_ok"]:
            report["a_audio_tts_failed"] += 1
            continue
        if not m["first"].strip():
            report["a_audio_empty_asr"] += 1
            continue
        if kana_distance(m["first"], references(m)) > tolerance(m) or len(bare(m["first"])) > len(bare(m["phrase_reading"])) + 1:
            report["a_audio_haas_too_far"] += 1
            continue
        # 合成音声が語句どおりだったと言えるよう、学習に使う行は Qwen の1回目が語句と一致する行に限る（Haas との違いは Haas の癖）。
        if kana_distance(m["qwen"], references(m)) > 0:
            report["a_audio_qwen_not_exact"] += 1
            continue
        if not extra_is_filler(m["first"], m):
            report["a_audio_extra_words"] += 1
            continue
        rows.append(fixed_row(f"f7s-a-{len(rows):05d}", "a", m["first"], m["spoken_text_kana"], m["target_text"],
                              {"phrase": m["phrase"], "short_group": m["short_group"], "asr_source": "haas-tts",
                               "audio_id": m["id"]}))
        report["a_real_asr"] += 1
        report["a_real_asr_differs_from_phrase"] += bare(m["first"]) != bare(m["phrase"])
    # (b) つなぎ言葉だけ：Haas の語形で書いた行（組ごとに数通り）と、合成音声を Haas にかけた1回目。
    # 認識文が (a) の語句と同じになる行（「うん」「うむ」など）は、正解が空か語句かを決められないため除く。
    combos = [(f,) for f in P.B_FILLERS] + list(P.B_COMBOS_TRAIN)
    for combo in combos:
        texts = set()
        for _ in range(80):
            text = render_fillers(combo, rng)
            tokens = filler_tokens(text)
            if text and bare(text) not in a_forms and tokens is not None and not set(tokens) & CONFLICT_FORMS:
                texts.add(text)
            if len(texts) >= (10 if len(combo) == 1 else 8):
                break
        for text in sorted(texts):
            rows.append(fixed_row(f"f7s-b-{len(rows):05d}", "b", text, "、".join(combo), "",
                                  {"phrase": "、".join(combo), "asr_source": "rendered"}))
            report["b_rendered"] += 1
    seen = set()
    for m in audio:
        if not m["id"].startswith("f7s-train-b-"):
            continue
        if not m["tts_ok"]:
            report["b_audio_tts_failed"] += 1
            continue
        text = m["first"].strip()
        tokens = filler_tokens(text)
        if not text or tokens is None or set(tokens) & CONFLICT_FORMS or bare(text) in a_forms or text in seen:
            report["b_audio_skipped"] += 1
            continue
        seen.add(text)
        rows.append(fixed_row(f"f7s-b-{len(rows):05d}", "b", text, m["spoken_text_kana"], "",
                              {"phrase": m["phrase"], "asr_source": "haas-tts", "audio_id": m["id"]}))
        report["b_real_asr"] += 1
    # (c) 学習用の用語（評価用と重ならない組）で、spoken_marked の行。
    train_terms = [(r["surface"], r["reading"]) for r in read(DATA / "c-terms.jsonl") if r["split"] == "train"]
    for surface, reading in train_terms[:C_TRAIN_ROWS]:
        c = c_row("x", "train", surface, reading, rng)
        terms = [{"surface": surface, "readings": vocab.readings[surface]}]
        rows.append(marked_row(f"f7s-c-{len(rows):05d}", "c", c["spoken_marked"], c["target_text"], terms,
                               {"phrase": c["phrase"], "asr_source": "simulated"}))
        report["c_simulated"] += 1
    return rows, dict(report)


def check_train_rows(rows: list[dict], vocab: Vocabulary) -> dict:
    """追加行の検査（F4-sc の check_rows と同じ項目に、短い発話の項目を足したもの）。違反の数を返す。"""
    bad = Counter()
    for r in rows:
        marks = TERM.findall(r.get("spoken_marked", ""))
        if not all(vocab.allowed(s, rd) for s, rd in marks):
            bad["term_not_allowed"] += 1
        if re.search(r"[{}\[\]|]", r["target_text"]):
            bad["markup_in_target"] += 1
        if any(s not in {s for s, _ in marks} for s in r["terms"]):
            bad["term_not_spoken"] += 1
        if not all(any(g["surface"] == s for g in r["glossary"]) for s, _ in marks):
            bad["spoken_term_not_in_row_glossary"] += 1
        if r["short_kind"] in ("a", "b") and (r["terms"] or r["glossary"]):
            bad["ab_has_terms"] += 1
        if r["short_kind"] == "a" and re.search(r"[A-Za-z]", r["target_text"]):
            bad["a_latin_in_target"] += 1
        if (r["short_kind"] == "b") != (r["target_text"] == ""):
            bad["empty_target_mismatch"] += 1
        if r["short_kind"] == "c" and not all(t in r["target_text"] for t in r["terms"]):
            bad["c_term_not_in_target"] += 1
    return dict(bad)


def build_val_short(audio: list[dict]) -> tuple[list[dict], dict]:
    """val-short を選ぶ：合成に失敗した行を除き、(a) 120行（既知の失敗の語を全て入れ、残りは語句ごとに1声から）、
    (b) 50行、(c) 80行。"""
    targets = {"a": 120, "b": 50, "c": 80}
    cands = [m for m in audio if m["id"].startswith("f7s-val-")]
    report = Counter(f"{m['short_kind']}_tts_failed" for m in cands if not m["tts_ok"])
    ok = [m for m in cands if m["tts_ok"]]
    chosen = []
    for kind, n in targets.items():
        pool = [m for m in ok if m["short_kind"] == kind]
        first = [m for m in pool if m.get("known_failure")]
        used_phrases = set()
        for m in pool:
            if not m.get("known_failure") and m["phrase"] not in used_phrases:
                first.append(m)
                used_phrases.add(m["phrase"])
        rest = [m for m in pool if m not in first]
        picked = (first + rest)[:n]
        report[f"{kind}_rows"] = len(picked)
        chosen += picked
    return chosen, dict(report)


def write_val_short(rows: list[dict]) -> None:
    """val-short の manifest と3つの認識文のファイルを書く（評価スクリプトの --job-multiasr の入力）。"""
    out = DATA / "val-short"
    keep = ("id", "spoken_text", "spoken_text_kana", "spoken_text_mixed", "target_text", "terms", "glossary",
            "speaker", "source", "short_kind", "short_group", "phrase", "phrase_reading", "known_failure", "spoken_marked")
    write(out / "manifest.jsonl", [{k: r[k] for k in keep if k in r} | {"tags": []} for r in rows])
    write(out / "first-pass.jsonl", [{"id": r["id"], "hyp": r["first"]} for r in rows])
    write(out / "segment-merge.jsonl", [{"id": r["id"], "hyp": r["combined"]} for r in rows])
    write(out / "qwen06-hypothesis.jsonl", [{"id": r["id"], "hyp": r["qwen"]} for r in rows])


def build_material() -> None:
    """学習用の追加行、F7-short の材料（F5-sc の train.jsonl の後ろに追加行）、val-short の入力を作り、検査を記録する。"""
    import hashlib
    vocab = Vocabulary()
    audio = audio_rows()
    rows, report = build_train_rows(audio, vocab)
    bad = check_train_rows(rows, vocab)
    if sum(bad.values()):
        raise ValueError(f"追加行の検査に違反: {bad}")
    val, val_report = build_val_short(audio)
    # 学習材料との重なり：正解文と入力（spoken_text、または spoken_marked）がともに一致する行。
    train_pairs = {(r["target_text"], r.get("spoken_marked") or r["spoken_text"]) for r in rows}
    train_first = {(r["target_text"], r["spoken_text"]) for r in rows if "spoken_marked" not in r}
    overlap = {"same_target_and_spoken": sum((v["target_text"], v["spoken_marked"]) in train_pairs for v in val),
               "same_target_and_haas_first": Counter(v["short_kind"] for v in val
                                                     if (v["target_text"], v["first"]) in train_first),
               "a_phrase_in_train": Counter(bool(v.get("known_failure")) for v in val if v["short_kind"] == "a"
                                            and P.split_of(v["phrase"]) != "val"),
               "c_term_in_train": sum(any(t in {r["terms"][0] for r in rows if r["short_kind"] == "c"}
                                          for t in v["terms"]) for v in val if v["short_kind"] == "c")}
    material = DATA / "F7-short"
    material.mkdir(parents=True, exist_ok=True)
    with (material / "train.jsonl").open("w", encoding="utf-8") as out, F5_TRAIN.open("rb") as src:
        out.write(src.read().decode("utf-8"))
        for r in rows:
            out.write(json.dumps(r, ensure_ascii=False) + "\n")
    for name in ("augmentation.jsonl", "first-pass.jsonl", "formatter-glossary.jsonl", "qwen06-hypothesis.jsonl",
                 "segment-merge.jsonl"):
        link = material / name
        if not link.exists():
            link.symlink_to((F5_TRAIN.parent / name).resolve())
    ids = [json.loads(line)["id"] for line in (material / "train.jsonl").open(encoding="utf-8")]
    if len(ids) != len(set(ids)):
        raise ValueError("idが重複している")
    write_val_short(val)
    write(DATA / "added-rows.jsonl", rows)
    audit = {"added": report, "added_by_kind": dict(Counter(r["short_kind"] for r in rows)), "added_total": len(rows),
             "checks": bad, "rows": len(ids), "base_rows": len(ids) - len(rows),
             "sha256": {"train.jsonl": hashlib.sha256((material / "train.jsonl").read_bytes()).hexdigest()},
             "val_short": val_report, "val_short_overlap": overlap,
             "tts": {"rows": len(audio), "tts_failed": sum(not m["tts_ok"] for m in audio)}}
    (material / "material-audit.json").write_text(json.dumps(audit, ensure_ascii=False, indent=1) + "\n")
    print(json.dumps(audit, ensure_ascii=False, indent=1), flush=True)


def build_lists() -> None:
    """val-short の上限48の一覧：通常の val と同じ F3 の辞書と選び方（入力は Haas の1回目と Qwen の1回目）。
    (a) の行には、話した語句と読みの近い（距離比0.5以下、一致は除く）無関係な用語を3語、一覧の無作為な位置に足す。"""
    from f3_common import excluded_terms, merged_entries, records, selection
    from voiceime.formatter.glossary import GlossaryIndex
    entries = merged_entries(excluded_terms("val"))
    index = GlossaryIndex(entries)
    by_len = {}
    for e in entries:
        for reading in e.readings:
            by_len.setdefault(len(reading), []).append((reading, e))
    rng = random.Random(SEED + 2)
    out_dir = DATA / "val-short"
    first = {r["id"]: r["hyp"] for r in read(out_dir / "first-pass.jsonl")}
    qwen = {r["id"]: r["hyp"] for r in read(out_dir / "qwen06-hypothesis.jsonl")}
    lists, injected = [], []
    for m in read(out_dir / "manifest.jsonl"):
        chosen = records(index.select(first[m["id"]] + "\n" + qwen[m["id"]], max_entries=48))
        added = []
        if m["short_kind"] == "a":
            keys = {to_katakana(bare(m["phrase_reading"]))}
            if re.fullmatch(r"[ぁ-んー]+", bare(first[m["id"]])):
                keys.add(to_katakana(bare(first[m["id"]])))
            scored = {}
            for k in keys:
                for length in range(max(1, len(k) - 2), len(k) + 3):
                    for reading, e in by_len.get(length, []):
                        d = ratio(k, reading)
                        if 0 < d <= 0.5 and e.surface not in {c["surface"] for c in chosen}:
                            scored[e.surface] = min(scored.get(e.surface, 1.0), d)
            ranked = sorted(scored, key=lambda s: (scored[s], rng.random()))[:3]
            by_surface = {e.surface: e for e in entries}
            added = records([by_surface[s] for s in ranked])
            chosen = chosen[:48 - len(added)]
            for a in added:
                chosen.insert(rng.randrange(len(chosen) + 1), a)
        lists.append({"id": m["id"], "glossary": chosen})
        injected.append({"id": m["id"], "injected": [a["surface"] for a in added]})
    write(out_dir / "glossary.jsonl", lists)
    write(out_dir / "injected.jsonl", injected)
    rows = read(out_dir / "manifest.jsonl")
    report = {"rows": len(rows), "a_rows_with_3_injected": sum(len(i["injected"]) == 3 for i in injected),
              "a_rows_with_injected": sum(bool(i["injected"]) for i in injected),
              "c_rows_term_listed": sum(all(any(g["surface"] == t for g in l["glossary"]) for t in r["terms"])
                                        for r, l in zip(rows, lists) if r["short_kind"] == "c"),
              "list_length_mean": round(sum(len(l["glossary"]) for l in lists) / len(lists), 2)}
    (out_dir / "audit.json").write_text(json.dumps(report, ensure_ascii=False, indent=1) + "\n")
    print(json.dumps(report, ensure_ascii=False, indent=1))


def main() -> None:
    """引数のモードを実行する。"""
    mode = sys.argv[1]
    if mode == "tts-inputs":
        build_tts_inputs()
    elif mode == "material":
        build_material()
    elif mode == "lists":
        build_lists()
    else:
        raise SystemExit(f"不明なモード: {mode}")


if __name__ == "__main__":
    main()

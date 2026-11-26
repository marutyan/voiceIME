"""正解文の書き方の2つの方針（箇条書きの前後の語句、文ごとの言い直し）に合うかを、印つきの話し言葉と正解文の対応づけで判定する。

方針（決定済み）：
  1. 箇条書きの前後の語句は残す。話した導入の語句と締めの語句は、フィラーや言い直しでない限り正解文に残し、項目だけを改行と「- 」にする。
     項目の末尾の語（「〜して」「と」「とか」など）も話したとおり残す。
  2. 文ごとの言い直しは、言い直した後の文だけを残す。ただし言い直されていない要素（前半で述べて後半で繰り返していない用語や条件）は残す。
  3. どちらにも当てはまらない行は変えない。

対応づけは patterns.py（F4-sc）と同じ：フィラーを除き用語を表記に置き換えた話し言葉と正解文を、句読点を除いて文字単位で対応づけ、
2文字以上一致した部分を「残った」とみなす。箇条書きの規則で直せる形（導入・締め・項目の末尾の語を落としただけ）は fix_list で直す。
"""
from __future__ import annotations

import difflib
import re

from patterns import (SENTENCE_END, SKIP, adjacent_repeats, count_real, find_markers, kept_mask, normalize, parse)

# 印の無い言いよどみ（話し言葉に {} が付いていないことがある語）。落としてよい。
HESITATION = {"その", "あの", "あのー", "まあ", "ええ", "えー", "えっと", "えーと", "あ", "ああ", "あー", "うーん", "ま", "そ", "う",
              "ん", "んー", "なんか"}
# 項目の頭に付く接続の語。方針の対象外（落としても残しても変えない）。
CONNECTIVES = {"まず", "まずは", "次に", "最後に", "それから", "あと", "あとは", "それと", "そして", "それに", "さらに", "および",
               "また", "で", "それで", "あと最後に"}
# 1文字の助詞の言いよどみ（「、の、の、」）。
STUTTER_PARTICLES = set("のをがはにでとも")
# 項目の末尾の語のうち、規則で項目の行の末尾へ戻せる語（並列の助詞）。
ENDING_PARTICLES = {"と", "とか", "か", "や", "も", "とかも", "とかの"}
# 述語の終わりらしい文字（最後の項目に締めの語句が付いたままかを疑う手がかり）。
PREDICATE_END = re.compile(r"(た|だ|す|る|い|て|ます|です|した|ません)。?$")
SEP = set("、。？！?!")
# 断片の区切り（句読点と改行。英字の用語の中の空白は含めない）
PUNCT = set("、。，．,.？！?!\n・")


def _alignment(clean: str, target: str):
    """話し言葉（clean）の文字位置→正解文の文字位置の対応（2文字以上の一致のみ）と、正解文の各文字が属する行番号。"""
    s_norm, s_index = normalize(clean)
    t_chars, t_index, t_line = [], [], []
    pos = 0
    for line_no, line in enumerate(target.split("\n")):
        body_start = 2 if line.startswith("- ") else 0
        for k, c in enumerate(line):
            if k >= body_start and c not in SKIP:
                t_chars.append(c)
                t_index.append(pos + k)
                t_line.append(line_no)
        pos += len(line) + 1
    s2t = {}
    ops = difflib.SequenceMatcher(None, s_norm, "".join(t_chars), autojunk=False).get_opcodes()
    for tag, i1, i2, j1, j2 in ops:
        if tag == "equal" and i2 - i1 >= 2:
            for k in range(i2 - i1):
                s2t[s_index[i1 + k]] = (t_index[j1 + k], t_line[j1 + k])
    return s2t, ops, s_norm, s_index, t_chars, t_index, t_line


def _segments(clean: str, lo: int, hi: int) -> list[tuple[int, int, str]]:
    """clean[lo:hi] を句読点で区切った断片（開始、終了、文字列）。句読点だけの断片は除く。空白では区切らない。"""
    out, start = [], lo
    for i in range(lo, hi + 1):
        if i == hi or clean[i] in PUNCT:
            if i > start:
                out.append((start, i, clean[start:i]))
            start = i + 1
    return out


def _dropped_stretch(clean: str, mask: list[bool], pos: int, step: int, cross_sentence: bool) -> tuple[int, int]:
    """pos から step の向きに、残らなかった文字（句読点を含む）が続く範囲 [lo, hi)。"""
    i = pos
    while 0 <= i < len(clean):
        c = clean[i]
        if c in SKIP:
            if not cross_sentence and c in SENTENCE_END:
                break
        elif mask[i]:
            break
        i += step
    return (i + 1, pos + 1) if step < 0 else (pos, i)


def _is_repeat(seg: tuple[int, int, str], repeats: list[tuple[int, int, int]], clean: str, mask: list[bool]) -> bool:
    """断片が、もう片方が残った繰り返しの片方か、直後に同じ語句から言い直した断片（「原因、原因は」「これら、これらを」）か。"""
    a, b, text = seg
    covered = set()
    for i, j, length in repeats:
        for x, y in ((i, j), (j, i)):
            if count_real(mask, clean, y, y + length, True) > 0:
                covered.update(range(x, x + length))
    if sum(1 for k in range(a, b) if k not in covered) <= 1 and any(k in covered for k in range(a, b)):
        return True
    # 直後（句読点を飛ばす）が同じ語句で始まる言い直し
    k = b
    while k < len(clean) and clean[k] in SKIP:
        k += 1
    return len(text) >= 2 and clean.startswith(text, k)


def _allowed(seg_text: str) -> bool:
    """言いよどみ・助詞の言いよどみとして落としてよい断片か。"""
    return seg_text in HESITATION or (len(seg_text) == 1 and seg_text in STUTTER_PARTICLES)


def _collapse(segs: list[str]) -> list[str]:
    """言いよどみを除き、続けて言い直した断片（「これらを、これらを、これら」）を最後の1つにまとめる。"""
    segs = [s for s in segs if not _allowed(s)]
    out = []
    for k, s in enumerate(segs):
        nxt = segs[k + 1] if k + 1 < len(segs) else None
        if nxt is not None and (nxt.startswith(s) or s.startswith(nxt)):
            continue
        out.append(s)
    return out


def analyze_list(marked: str, target: str) -> dict:
    """箇条書きの行が方針1に合うかを判定する。

    返り値の status は ok（合う）、fix（合わない）、undecidable（規則で決められない）。
    issues は合わない箇所（intro＝導入を落とした、closing＝締めを落とした、ending＝項目の末尾の語を落とした、
    ending_changed＝項目の末尾の語を書き換えた）、reasons は決められない理由。
    restore は規則で戻せる語句（intro・closing・ending の項目番号→語）。
    """
    p = parse(marked)
    clean = p.clean
    mask = kept_mask(clean, target)
    lines = target.split("\n")
    item_lines = [k for k, line in enumerate(lines) if line.startswith("- ")]
    result = {"status": "ok", "issues": [], "reasons": [], "restore": {}, "notes": []}
    if not item_lines:
        result["status"] = "undecidable"
        result["reasons"].append("no_items")
        return result
    if item_lines != list(range(item_lines[0], item_lines[-1] + 1)):
        result["reasons"].append("items_not_contiguous")
    s2t, ops, s_norm, s_index, *_ = _alignment(clean, target)
    # 各項目の、話し言葉での範囲（対応づいた最初と最後の文字）
    spans = []
    for k in item_lines:
        pos = sorted(i for i, (_, line_no) in s2t.items() if line_no == k)
        body = "".join(c for c in lines[k][2:] if c not in SKIP)
        if not pos or len(pos) < 0.5 * max(1, len(body)):
            result["reasons"].append("item_unaligned")
            break
        spans.append((pos[0], pos[-1] + 1))
    if result["reasons"] or any(spans[k][0] < spans[k - 1][1] - 1 for k in range(1, len(spans))):
        if not result["reasons"]:
            result["reasons"].append("items_out_of_order")
        result["status"] = "undecidable"
        return result
    repeats = adjacent_repeats(p)
    markers = find_markers(clean)

    def content(lo: int, hi: int) -> list[tuple[int, int, str]]:
        """範囲の断片のうち、言いよどみ・繰り返しの片方でない断片。"""
        return [s for s in _segments(clean, lo, hi) if not _allowed(s[2]) and not _is_repeat(s, repeats, clean, mask)]

    def has_marker(lo: int, hi: int) -> bool:
        return any(ms < hi and me > lo for ms, me, _ in markers)

    # 最後の項目より後に合図の語がある行は、言い直しと締めが重なるため規則では直さない（LLMで点検する）
    if any(ms >= spans[-1][0] for ms, _, _ in markers):
        result["notes"].append("marker_after_last_item")

    # 導入：最初の項目の直前に続く、残らなかった範囲（文をまたいでよい）
    lo, hi = _dropped_stretch(clean, mask, spans[0][0] - 1, -1, cross_sentence=True)
    intro = [s for s in content(lo, hi) if s[2] not in CONNECTIVES]
    while intro and intro[-1][2] in CONNECTIVES:
        intro.pop()
    if intro:
        if has_marker(lo, hi):
            result["reasons"].append("marker_in_intro")
        else:
            result["issues"].append("intro")
            # 戻す語句は、言いよどみ・繰り返しの片方・項目の頭の接続の語を除いた断片を、話し言葉の句読点とともにつないだもの
            text = ""
            for s in intro:
                after = clean[s[1]:s[1] + 1]
                text += s[2] + (after if after in SEP else "")
            result["restore"]["intro"] = text
    # 項目の末尾と項目の間
    for k, (a, b) in enumerate(spans):
        lo, hi = _dropped_stretch(clean, mask, b, 1, cross_sentence=False)
        if k + 1 < len(spans):
            hi = min(hi, spans[k + 1][0])
        raw = _segments(clean, lo, hi)
        # 項目の直後（読点の前）に続けて言った断片が項目の末尾の語
        ending = raw[0] if raw and raw[0][0] == b and not has_marker(lo, hi) else None
        if ending is not None and k + 1 == len(spans) and ending[2] not in ENDING_PARTICLES:
            ending = None
        if ending is not None:
            if ending[2] in ENDING_PARTICLES:
                result["issues"].append("ending")
                result["restore"].setdefault("ending", {})[k] = ending[2]
            elif ending[2] not in CONNECTIVES and not _allowed(ending[2]) and k + 1 < len(spans):
                result["issues"].append("ending_other")
        segs = [s for s in content(lo, hi) if s != ending and s[2] not in CONNECTIVES]
        if k + 1 < len(spans):
            if segs and not has_marker(lo, hi):
                result["notes"].append("dropped_between_items")
            continue
        # 締め：最後の項目の後の、残らなかった範囲（同じ文の中）
        if segs:
            if has_marker(lo, hi):
                result["reasons"].append("marker_in_closing")
                continue
            result["issues"].append("closing")
            words = "".join(_collapse([s[2] for s in _segments(clean, lo, hi) if s != ending]))
            tail = clean[hi:hi + 1] if hi < len(clean) else ""
            next_real_kept = hi
            while next_real_kept < len(clean) and clean[next_real_kept] in SKIP:
                next_real_kept += 1
            if tail in SENTENCE_END or hi >= len(clean):
                words += tail
            elif next_real_kept < len(clean) and next_real_kept in s2t and s2t[next_real_kept][1] in item_lines:
                result["reasons"].append("closing_in_item_line")
            elif words and words[-1] in "をがはに" and next_real_kept < len(clean) and clean[next_real_kept] not in "をがはにのでとも":
                result["reasons"].append("closing_restart")
            if words and normalize(words)[0] in normalize(target)[0] and len(normalize(words)[0]) >= 3:
                result["reasons"].append("closing_moved")
            result["restore"]["closing"] = (words, tail)
        # 締めの文の中で、ほかに落とした語（「ですね」→「です」など）
        end = b
        while end < len(clean) and clean[end] not in SENTENCE_END:
            end += 1
        others = [s for s in content(hi, end) if count_real(mask, clean, s[0], s[1], False) > 0
                  and s[2] not in CONNECTIVES]
        if others and not has_marker(hi, end):
            result["reasons"].append("closing_partial")
    # 項目の末尾の語を書き換えた（話し言葉の末尾のひらがなが、別のひらがなに置き換わった）
    t_full = "".join(c for line in lines for c in (line[2:] if line.startswith("- ") else line) if c not in SKIP)
    end_positions, count = set(), 0
    for line in lines:
        body = [c for c in (line[2:] if line.startswith("- ") else line) if c not in SKIP]
        count += len(body)
        if line.startswith("- ") and body:
            end_positions.add(count - 1)
    for tag, i1, i2, j1, j2 in ops:
        if tag == "replace" and any(j in end_positions for j in range(j1, j2)):
            if re.fullmatch(r"[ぁ-ゖー]+", s_norm[i1:i2]) and re.fullmatch(r"[ぁ-ゖー]+", t_full[j1:j2]):
                result["issues"].append("ending_changed")
                break
    # 最後の項目に締めの語句が付いたままの疑い：ほかの項目は述語で終わらないのに最後だけ述語か句点で終わる、
    # または最後の項目の話し言葉の範囲が読点・句点をまたぐのに、正解文の項目には読点が無い
    bodies = [lines[k][2:].rstrip() for k in item_lines]
    last_pos = sorted(i for i, (_, line_no) in s2t.items() if line_no == item_lines[-1])
    crossing = any(any(c in "、。" for c in clean[x + 1:y]) and not has_marker(x + 1, y)
                   for x, y in zip(last_pos, last_pos[1:]))
    if len(bodies) >= 2 and ((PREDICATE_END.search(bodies[-1]) or bodies[-1].endswith("。"))
                             and not all(PREDICATE_END.search(x) or x.endswith("。") for x in bodies[:-1])):
        result["reasons"].append("closing_maybe_merged")
    elif crossing and "、" not in bodies[-1]:
        result["reasons"].append("closing_maybe_merged")
    # 話した順と正解文の行の順が入れ替わった（締めの語句を導入の行へ移したなど）
    if any((i >= spans[-1][1] and line_no < item_lines[0]) or (i < spans[0][0] and line_no > item_lines[-1])
           for i, (_, line_no) in s2t.items()):
        result["reasons"].append("reordered")
    if result["issues"]:
        result["status"] = "fix"
    if result["reasons"]:
        result["status"] = "undecidable"
    return result


def _strip_hesitation(text: str) -> str:
    """戻す語句から、印の無い言いよどみの断片（「その、」）を除く。"""
    parts = re.split(r"(、)", text)
    out = []
    for k in range(0, len(parts), 2):
        seg = parts[k]
        sep = parts[k + 1] if k + 1 < len(parts) else ""
        if seg in HESITATION:
            continue
        out.append(seg + sep)
    return "".join(out)


def rule_fixable(res: dict) -> bool:
    """規則で直せるか（合わない箇所が導入・締め・並列の助詞の末尾だけで、戻す語句が決まっている）。"""
    if res["status"] != "fix" or res["notes"]:
        return False
    allowed = {"intro", "closing", "ending"}
    if not set(res["issues"]) <= allowed:
        return False
    if "intro" in res["issues"] and not res["restore"].get("intro"):
        return False
    if "closing" in res["issues"] and not res["restore"].get("closing", ("",))[0]:
        return False
    return True


def fix_list(target: str, res: dict) -> str:
    """規則で直せる行の正解文に、落とした導入・締め・項目の末尾の語を戻す（それ以外は変えない）。"""
    lines = target.split("\n")
    item_lines = [k for k, line in enumerate(lines) if line.startswith("- ")]
    first, last = item_lines[0], item_lines[-1]
    for k, word in res["restore"].get("ending", {}).items():
        line_no = item_lines[k]
        body = lines[line_no].rstrip()
        punct = body[-1] if body and body[-1] in "。" else ""
        lines[line_no] = (body[:-1] if punct else body) + word + punct
    if "closing" in res["restore"]:
        words, tail = res["restore"]["closing"]
        if last + 1 < len(lines):
            lines[last + 1] = words + lines[last + 1]
        else:
            lines.append(words)
    if "intro" in res["restore"]:
        intro = res["restore"]["intro"]
        if first > 0:
            lines[first - 1] = lines[first - 1] + intro
        else:
            lines.insert(0, intro)
    return "\n".join(lines)


def sentence_corrections(marked: str, target: str) -> list[dict]:
    """文ごとの言い直し（合図の語が文の頭にあり、正解文で消えた）の箇所ごとに、前の文と後の文の扱いを調べる。

    E は合図の直前の文（前の文末から合図まで）、L は合図の後から次の文末まで。
    dropped_terms は E の用語のうち、合図より後で言わず正解文にも無い語（言い直されたかは規則で決められない）。
    lead_dropped は E の先頭の句（最初の読点まで）が消えた（話題を示す前置きを落とした疑い）。
    both_kept は E と L がどちらもほぼ全部残った（言い直す前の文を残した）。
    """
    p = parse(marked)
    clean = p.clean
    mask = kept_mask(clean, target)
    repeats = adjacent_repeats(p)
    out = []
    for ms, me, word in find_markers(clean):
        b = ms - 1
        while b >= 0 and clean[b] in "、 　":
            b -= 1
        if not (ms == 0 or clean[b] in SENTENCE_END):
            continue
        if count_real(mask, clean, ms, me, True) != 0:
            continue  # 合図の語が正解文に残る（言い直しでない）
        e_end = b + 1 if b >= 0 else 0
        e_start = e_end - 1
        while e_start > 0 and clean[e_start - 1] not in SENTENCE_END:
            e_start -= 1
        e_start = max(0, e_start)
        l_end = me
        while l_end < len(clean) and clean[l_end] not in SENTENCE_END:
            l_end += 1
        later = clean[me:]
        e_terms = [t for t in p.terms if e_start <= t.start and t.end <= e_end]
        dropped_terms = [t.surface for t in e_terms
                         if t.surface not in later and t.surface not in target]
        segs = [s for s in _segments(clean, e_start, e_end) if not _allowed(s[2])
                and not _is_repeat(s, repeats, clean, mask)]
        e_drop = sum(count_real(mask, clean, a, z, False) for a, z, _ in segs)
        e_keep = sum(count_real(mask, clean, a, z, True) for a, z, _ in segs)
        l_drop = count_real(mask, clean, me, l_end, False)
        lead = segs[0] if segs else None
        lead_dropped = bool(lead and len(segs) >= 2 and count_real(mask, clean, lead[0], lead[1], True) == 0
                            and lead[2] not in later)
        out.append({"marker": word, "E": clean[e_start:e_end], "L": clean[me:l_end],
                    "lead": lead[2] if lead_dropped else "",
                    "dropped_terms": dropped_terms, "lead_dropped": lead_dropped,
                    "both_kept": e_drop == 0 and e_keep > 0 and l_drop <= 1,
                    "e_dropped_chars": e_drop, "e_kept_chars": e_keep})
    return out


def classify_sentence(marked: str, target: str) -> dict:
    """文ごとの言い直しの行を分ける。status は none（文ごとの言い直しが無い）、fix（規則で合わない）、
    candidate（用語か前置きを落とした。言い直されたかは規則で決められない）、undecidable（前の文の一部を落とした。
    残すべき条件だったかは規則で決められない）、ok（前の文の内容を落としていない、または前の文が無い）。"""
    hits = sentence_corrections(marked, target)
    if not hits:
        return {"status": "none", "hits": []}
    if any(h["both_kept"] for h in hits):
        status = "fix"
    elif any(h["dropped_terms"] or h["lead_dropped"] for h in hits):
        status = "candidate"
    elif any(h["e_dropped_chars"] > 0 for h in hits):
        status = "undecidable"
    else:
        status = "ok"
    return {"status": status, "hits": hits}

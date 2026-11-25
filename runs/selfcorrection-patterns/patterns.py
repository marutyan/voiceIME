"""言い直しの5つの型を、印つきの話し言葉（spoken_marked）と正解文（target_text）から規則で判定する。

型の定義（実際の話し方で見られた型を抽象化したもの）：
  1. 語句の繰り返し：同じ語句を「、」（とフィラー）を挟んで続けて言い、正解では1回だけ残る。
  2. 長い言いかけの放棄：合図の語の直前から同じ文の中を遡って、正解で消えた文字が15文字以上続く（文の途中で言い方を替える）。
     その範囲の用語が正解に残り、合図の後で言い直されない場合を「前半の要素を残す」（2_carry）とする。
  3. 合図の語の直後に続行：用語の直後に合図の語を言うが、合図の前後が正解に残る（置き換えが無い）。
  4. フィラーに挟まれた用語の言い直し：用語Xの直後に（助詞と）フィラーを挟んで別の用語Yが続き、合図の語が無く、正解ではXが消えYが残る。
  5. 言い直しに見える並列：同じ用語を含む語句を「、」を挟んで続けて言い、正解で両方残る。

話し言葉と正解文を句読点と空白を除いて文字単位で対応づけ（difflib）、2文字以上一致した部分を「残った」とみなす。
判定は近似で、1行が複数の型に当たることがある。調査（count_patterns.py）と追加行の生成（build_selfcorr.py）の検査で共有する。
"""
from __future__ import annotations

import difflib
import re
from dataclasses import dataclass, field

# 印の形：{フィラー} と [[表記|読み]]（datagen/text と asr_noise.py と同じ）。
MARK = re.compile(r"\{([^{}]*)\}|\[\[([^|\]]+)\|([^\]]+)\]\]")
# 対応づけで無視する文字（句読点、空白、改行、箇条書きの記号）。
SKIP = set("、。，．,.？！?!　 \n・")
# 合図の語（生成時の RESTATEMENT_MARKERS と同じ8語）。左に区切りが要る語は、語の途中（「使いやすい」の「いや」）を除くため。
MARKER_PATTERNS = [
    ("ごめん、間違えた", False), ("あ、違う", False), ("あ、いや", True), ("じゃなくて", False),
    ("っていうか", False), ("やっぱり", True), ("訂正で", False), ("いや", True),
]
LEFT_BOUNDARY = set("、。？！ 　") | {""}
# 型2で「長い」とみなす、合図の直前に消えた文字数の下限（句読点を除く）。
LONG_ABANDON_CHARS = 15
SENTENCE_END = set("。？！?!")


@dataclass
class Term:
    """話し言葉の中の用語1か所。start/end は clean 文字列での位置。"""
    surface: str
    reading: str
    start: int
    end: int


@dataclass
class Parsed:
    """印を外した話し言葉と、用語・フィラーの位置。"""
    clean: str
    terms: list[Term]
    filler_at: set[int] = field(default_factory=set)  # フィラーがあった clean 上の位置


def parse(marked: str) -> Parsed:
    """フィラーを（直後の読点ごと）除き、用語を表記に置き換えた文を作る。"""
    out, terms, fillers = [], [], set()
    pos, length = 0, 0
    skip_comma = False
    for m in MARK.finditer(marked):
        plain = marked[pos:m.start()]
        if skip_comma and plain[:1] == "、":
            plain = plain[1:]
        skip_comma = False
        out.append(plain)
        length += len(plain)
        if m.group(1) is not None:
            fillers.add(length)
            skip_comma = True
        else:
            surface = m.group(2)
            terms.append(Term(surface, m.group(3), length, length + len(surface)))
            out.append(surface)
            length += len(surface)
        pos = m.end()
    tail = marked[pos:]
    if skip_comma and tail[:1] == "、":
        tail = tail[1:]
    out.append(tail)
    return Parsed("".join(out), terms, fillers)


def normalize(text: str) -> tuple[str, list[int]]:
    """句読点と空白を除いた文字列と、各文字の元の位置。"""
    chars, index = [], []
    for i, c in enumerate(text):
        if c in SKIP:
            continue
        chars.append(c)
        index.append(i)
    return "".join(chars), index


def kept_mask(clean: str, target: str) -> list[bool]:
    """clean の各文字が正解文に残ったか（句読点は前後の文字に合わせる）。"""
    s_norm, s_index = normalize(clean)
    t_norm, _ = normalize(target.replace("- ", ""))
    kept_norm = [False] * len(s_norm)
    for tag, i1, i2, _, _ in difflib.SequenceMatcher(None, s_norm, t_norm, autojunk=False).get_opcodes():
        if tag == "equal" and i2 - i1 >= 2:
            for k in range(i1, i2):
                kept_norm[k] = True
    mask = [True] * len(clean)
    for k, i in enumerate(s_index):
        mask[i] = kept_norm[k]
    # 句読点・空白は、直前の文字の値を引き継ぐ（数えるときは除く）
    for i, c in enumerate(clean):
        if c in SKIP:
            mask[i] = mask[i - 1] if i else True
    return mask


def count_real(mask: list[bool], clean: str, lo: int, hi: int, value: bool) -> int:
    """clean[lo:hi] のうち句読点以外で mask が value の文字数。"""
    return sum(1 for i in range(max(0, lo), min(hi, len(clean))) if clean[i] not in SKIP and mask[i] == value)


def find_markers(clean: str) -> list[tuple[int, int, str]]:
    """合図の語の位置（重なる場合は長い語を優先）。"""
    found = []
    taken = set()
    for word, need_left in MARKER_PATTERNS:
        for m in re.finditer(re.escape(word), clean):
            if any(i in taken for i in range(m.start(), m.end())):
                continue
            left = clean[m.start() - 1] if m.start() else ""
            right = clean[m.end()] if m.end() < len(clean) else ""
            if need_left and left not in LEFT_BOUNDARY:
                continue
            if word in ("いや", "あ、いや") and right not in ("、", "。", " ", ""):
                continue
            found.append((m.start(), m.end(), word))
            taken.update(range(m.start(), m.end()))
    return sorted(found)


def prev_real(clean: str, i: int) -> int:
    """位置 i より前で、句読点・空白でない最後の文字の位置（無ければ -1）。"""
    j = i - 1
    while j >= 0 and clean[j] in SKIP:
        j -= 1
    return j


def next_real(clean: str, i: int) -> int:
    """位置 i 以降で、句読点・空白でない最初の文字の位置（無ければ len）。"""
    j = i
    while j < len(clean) and clean[j] in SKIP:
        j += 1
    return j


def mostly(mask: list[bool], clean: str, lo: int, hi: int) -> bool:
    """clean[lo:hi] の過半が残ったか。"""
    k = count_real(mask, clean, lo, hi, True)
    d = count_real(mask, clean, lo, hi, False)
    return k > d


def reading_distance(a: str, b: str) -> float:
    """読みの編集距離を長い方の長さで割った値（glossary-v2-confusables と同じ尺度）。"""
    n, m = len(a), len(b)
    prev = list(range(m + 1))
    for i in range(1, n + 1):
        cur = [i] + [0] * m
        for j in range(1, m + 1):
            cur[j] = min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (a[i - 1] != b[j - 1]))
        prev = cur
    return prev[m] / max(n, m, 1)


def adjacent_repeats(p: Parsed) -> list[tuple[int, int, int]]:
    """「P、P」の形の隣り合う繰り返し（Pは2〜20文字、句読点を含まない）。(1つ目の開始, 2つ目の開始, 長さ)。"""
    clean = p.clean
    found, covered = [], set()
    for i in range(len(clean)):
        for length in range(min(20, len(clean) - i), 1, -1):
            chunk = clean[i:i + length]
            if any(c in SKIP for c in chunk):
                continue
            j = i + length
            gap_start = j
            while j < len(clean) and clean[j] in SKIP:
                j += 1
            gap = clean[gap_start:j]
            has_filler = any(gap_start <= f <= j for f in p.filler_at)
            # 区切りは読点かフィラーに限る（「proof of」の空白のような語の中の区切りを除く）
            if "。" in gap or ("、" not in gap and not has_filler):
                continue
            if clean[j:j + length] == chunk and i not in covered:
                found.append((i, j, length))
                covered.update(range(i, j + length))
                break
    return found


def classify(marked: str, target: str) -> dict:
    """1行の型の判定結果。各型は該当箇所の説明のリスト（空なら該当なし）。"""
    p = parse(marked)
    clean = p.clean
    mask = kept_mask(clean, target)
    result = {"1": [], "1_term": [], "2": [], "2_carry": [], "3": [], "4": [], "4_close": [], "5": [],
              "repeat_both_dropped": []}
    target_norm = normalize(target)[0]

    # 型1・型5：隣り合う繰り返し
    for i, j, length in adjacent_repeats(p):
        first, second = mostly(mask, clean, i, i + length), mostly(mask, clean, j, j + length)
        chunk = clean[i:i + length]
        # 用語の繰り返しとみなすのは、用語1つが丸ごと語句の中にある場合だけ（「Model、Model Soups」の部分一致を除く）
        has_term = any(i <= t.start and t.end <= i + length for t in p.terms)
        if first != second:
            result["1"].append(chunk)
            if has_term:
                result["1_term"].append(chunk)
        elif first and second and has_term:
            result["5"].append(chunk)
        elif not first and not second:
            result["repeat_both_dropped"].append(chunk)

    markers = find_markers(clean)
    for ms, me, word in markers:
        marker_dropped = count_real(mask, clean, ms, me, True) == 0
        before = prev_real(clean, ms)
        after = next_real(clean, me)
        # 型2：合図の直前から同じ文の中を遡り、消えた文字が続く範囲（用語は残っても消えても通り抜ける）が長い
        # 合図の直前（読点と空白だけを飛ばす）が句点なら、文ごとの言い直しなので型2にしない
        b = ms - 1
        while b >= 0 and clean[b] in "、 　":
            b -= 1
        if marker_dropped and b >= 0 and clean[b] not in SENTENCE_END:
            dropped_run, j, inside = 0, b, []
            while j >= 0 and clean[j] not in SENTENCE_END:
                term = next((t for t in p.terms if t.start <= j < t.end), None)
                if term is not None:
                    inside.append(term)
                    j = term.start - 1
                    continue
                if clean[j] not in SKIP:
                    if mask[j]:
                        # 用語に付いた助詞1文字（「Xで」の「で」）は通り抜け、残った文字が2文字以上続いたら止まる
                        k = j - 1
                        while k >= 0 and clean[k] in SKIP:
                            k -= 1
                        in_term = k >= 0 and any(t.start <= k < t.end for t in p.terms)
                        if k < 0 or (mask[k] and not in_term) or clean[k] in SENTENCE_END:
                            break
                    else:
                        dropped_run += 1
                j -= 1
            if dropped_run >= LONG_ABANDON_CHARS:
                result["2"].append(f"{clean[j + 1:ms]}…{word}")
                # 言いかけた部分の用語が残り、合図の後では言い直されない（後半で言い直されなかった要素を残す）
                later = clean[me:]
                for t in inside:
                    if mostly(mask, clean, t.start, t.end) and t.surface not in later:
                        result["2_carry"].append(t.surface)
        # 型3：用語の直後の合図で、合図の前後が残る
        if marker_dropped and before >= 0 and mask[before] and after < len(clean) and mask[after]:
            term_before = [t for t in p.terms if 0 <= before - (t.end - 1) <= 2 and mostly(mask, clean, t.start, t.end)]
            if term_before:
                result["3"].append(f"{term_before[-1].surface}…{word}")

    # 型4：X（助詞）フィラー Y で、合図が無く、Xが消えYが残る
    for a, b in zip(p.terms, p.terms[1:]):
        if a.surface == b.surface:
            continue
        between = clean[a.end:b.start]
        core = "".join(c for c in between if c not in SKIP)
        if len(core) > 2 or any(ms < b.start and me > a.end for ms, me, _ in markers):
            continue
        if not any(a.end <= f <= b.start for f in p.filler_at):
            continue
        if mostly(mask, clean, a.start, a.end) or not mostly(mask, clean, b.start, b.end):
            continue
        # 正解文で、Xが言い直しの箇所以外で残っていないこと（Xの総数が話し言葉より少ない）
        if target_norm.count(normalize(a.surface)[0]) >= normalize(clean)[0].count(normalize(a.surface)[0]):
            continue
        result["4"].append(f"{a.surface}→{b.surface}")
        if reading_distance(a.reading, b.reading) <= 0.5:
            result["4_close"].append(f"{a.surface}→{b.surface}")
    return result

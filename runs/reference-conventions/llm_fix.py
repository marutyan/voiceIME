"""F5-sc の学習材料の正解文を、2つの方針（箇条書きの前後の語句、文ごとの言い直し）に合わせて直し、F6-ref の材料を作る。

使い方（faculty、~/voiceime-work-f6ref、PYTHONPATH に source を入れる）：
  llm_fix.py rules     # 規則で直せる箇条書きの行を直して検査する（data/rule-fixes.jsonl）
  llm_fix.py requests  # 規則で直せない行の依頼（data/llm/requests.jsonl）
  （キューのジョブで vLLM を立て、source/client.py で data/llm/outputs.jsonl を作る）
  llm_fix.py build     # LLMの出力を検査する（data/llm-fixes.jsonl、data/llm/build-report.json）
  llm_fix.py material  # 検査を通った行だけを差し替えた data/F6-ref/train.jsonl（行数・行の順は F5-sc と同じ）

LLMへ渡す行（survey.py の判定）：
  箇条書き：規則で「合わない」が規則で直せない行と、規則で「決められない」行。
  文ごとの言い直し：前の文の用語か前置きを落とした候補の行と、前の文と後の文を両方残した行。
  前の文の一部（用語・前置き以外）を落とした「決められない」行は渡さない。val で読んだ22行に方針に合わない行が無かったため。
教師LLMは Gemma 4 31B-it（FP8、vLLM、faculty の既存の重み）。温度0で1行に1回だけ依頼する。
"""
from __future__ import annotations

import difflib
import json
import random
import re
import sys
from collections import Counter
from pathlib import Path

from conventions import (CONNECTIVES, HESITATION, PUNCT, analyze_list, classify_sentence, fix_list, rule_fixable,
                         sentence_corrections)
from patterns import SKIP, count_real, find_markers, kept_mask, normalize, parse

HOME = Path.home()
F6 = HOME / "voiceime-work-f6ref"
TRAIN = HOME / "voiceime-work-f5sc/data/F5-sc/train.jsonl"
DATA = F6 / "data"
LLM = DATA / "llm"
# 正解文で、話し言葉に無い文字として許す数（F4-sc の型2の検査と同じ。助詞の言い換えの分）。
MAX_ADDED_CHARS = 3
# 元の正解文から消してよい文字の数（「作る」→「作って」の「る」、文をつなぐ助詞の入れ替えの分）。両方残した行は除く。
MAX_REMOVED_CHARS = 3
TERM = re.compile(r"\[\[([^|\]]+)\|([^\]]+)\]\]")

SYSTEM = """あなたは、日本語の音声入力ソフトの学習データの正解文を点検して直す担当です。
このソフトは、話した言葉の書き起こし（話し言葉）を受け取り、読みやすく整えた文（正解文）を出力します。
話し言葉の { } で囲んだ部分はフィラー（言いよどみ）です。

正解文の書き方の決まりのうち、指定された決まりだけを点検してください。

決まり1（箇条書き）
- 話した導入の語句（「比較対象は」「次の3つを」「具体的には」など）と締めの語句（「の3つ」「これらを使う」「を実施」「です」など）は、フィラーや言い直しでない限り正解文に残す。
- 項目だけを改行と「- 」にする。締めの語句は最後の項目の行に付けず、項目の後の新しい行に書く。
- 項目の末尾の語（「〜して」「と」「とか」など）も話したとおり残す。「作って」を「作る」にするような書き換えはしない。
- 項目の数は変えない。項目の頭の「まず」「次に」「それから」「あと」などの扱いは、今の正解文のままにする。

決まり2（文ごとの言い直し）
- 文の頭で「いや」「あ、違う」「ごめん、間違えた」「っていうか」「訂正で」などと言って前の文を言い直したときは、言い直した後の文だけを残す。
- ただし、前の文の要素のうち、後の文で言い直されていない要素（用語、条件、話題を示す前置き）は、後の文の自然な位置に入れて残す。
- 前の文の要素が、後の文で別のものに置き換えられている場合は、その要素は残さない。

守ること
- 直すのは、指定された決まりに合わない部分だけ。それ以外（句読点、フィラーの扱い、数字の書き方、用語の表記、ほかの言い直しの扱い）は今の正解文のまま変えない。
- 話していない語を書き足さない（助詞を1つ補うのはよい）。用語は今の正解文と話し言葉と同じ表記で書く。
- 決まりに合っていれば、今の正解文をそのまま返す。

出力は次のJSONだけ：{"verdict": "ok" か "fixed", "target": "正解文"}"""

# 例（学習材料の行と、作った行。評価の行は使わない）。（話し言葉、今の正解文、決まり、答え）
EXAMPLES = [
    ("Fibre Channelの設定変更。具体的には、ポートの速度を16Gbpsに固定、タイムアウト時間を30秒に延長、それとルーティングテーブルを更新。no worries。",
     "Fibre Channelの設定変更。\n- ポートの速度を16Gbpsに固定\n- タイムアウト時間を30秒に延長\n- ルーティングテーブルを更新\nno worries。", 1,
     {"verdict": "fixed", "target": "Fibre Channelの設定変更。具体的には、\n- ポートの速度を16Gbpsに固定\n- タイムアウト時間を30秒に延長\n- ルーティングテーブルを更新\nno worries。"}),
    ("{えーと}、環境構築、環境構築のために、Ruffの設定と、Pythonのインストールと、Dockerのセットアップ、これが必要だよ。",
     "環境構築のために、\n- Ruffの設定\n- Pythonのインストール\n- Dockerのセットアップ\nが必要だよ。", 1,
     {"verdict": "fixed", "target": "環境構築のために、\n- Ruffの設定と\n- Pythonのインストールと\n- Dockerのセットアップ\nこれが必要だよ。"}),
    ("今回の新機能の実装、やるべきことがいくつかあるよ。まず、新しいコンポーネントを作って、次に、状態管理のロジックを書いて、最後に、テストコードを動かして確認して。",
     "今回の新機能の実装、やるべきことがいくつかあるよ。\n- 新しいコンポーネントを作る\n- 状態管理のロジックを書く\n- テストコードを動かして確認する", 1,
     {"verdict": "fixed", "target": "今回の新機能の実装、やるべきことがいくつかあるよ。\n- 新しいコンポーネントを作って\n- 状態管理のロジックを書いて\n- テストコードを動かして確認して"}),
    ("{あの}、障害の対応として、ログの確認、設定の見直し、それからテストの追加、これらを行いました。",
     "障害の対応として、\n- ログの確認\n- 設定の見直し\n- テストの追加を行いました。", 1,
     {"verdict": "fixed", "target": "障害の対応として、\n- ログの確認\n- 設定の見直し\n- テストの追加\nこれらを行いました。"}),
    ("比較対象は、精度、速度、{えー}、メモリ使用量の3つ。",
     "比較対象は、\n- 精度\n- 速度\n- メモリ使用量\nの3つ。", 1,
     {"verdict": "ok", "target": "比較対象は、\n- 精度\n- 速度\n- メモリ使用量\nの3つ。"}),
    ("{あの}、Grafanaで、CPUの使用率を見てください。いや、メモリの使用量を確認するのが先です。",
     "メモリの使用量を確認するのが先です。", 2,
     {"verdict": "fixed", "target": "Grafanaで、メモリの使用量を確認するのが先です。"}),
    ("来週の発表だけど、ResNetの図を使う予定だった。っていうか、ViTの結果をメインにしたい。",
     "ViTの結果をメインにしたい。", 2,
     {"verdict": "fixed", "target": "来週の発表だけど、ViTの結果をメインにしたい。"}),
    ("Notionの使い方、Qiitaで調べた。あ、いや、Slackの通知設定について、Macで確認する必要がある。",
     "Slackの通知設定について、Macで確認する必要がある。", 2,
     {"verdict": "ok", "target": "Slackの通知設定について、Macで確認する必要がある。"}),
    ("PyTorchのテストを3件修正しました。あ、違う、2件でした。",
     "PyTorchのテストを2件修正しました。", 2,
     {"verdict": "ok", "target": "PyTorchのテストを2件修正しました。"}),
    ("BGPの設定を変更。あ、違う、BGPのルートフィルタを更新した。",
     "BGPの設定を変更。BGPのルートフィルタを更新した。", 2,
     {"verdict": "fixed", "target": "BGPのルートフィルタを更新した。"}),
]


def read(path: Path) -> list[dict]:
    """JSONLを順序どおりに読む。"""
    with path.open(encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def write(path: Path, rows: list[dict]) -> None:
    """JSONLを書く。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")


def spoken_for_prompt(marked: str) -> str:
    """依頼に載せる話し言葉。用語は表記にし、フィラーは { } のまま残す。"""
    return TERM.sub(lambda m: m.group(1), marked)


def user_message(spoken: str, target: str, rules: tuple[int, ...]) -> str:
    """1行分の依頼の本文。"""
    names = "と".join(f"決まり{r}" for r in rules)
    return f"点検する決まり：{names}\n話し言葉：{spoken}\n今の正解文：\n{target}"


def messages_for(spoken: str, target: str, rules: tuple[int, ...]) -> list[dict]:
    """システムの指示、例、依頼の順のメッセージ。"""
    msgs = [{"role": "system", "content": SYSTEM}]
    for s, t, r, answer in EXAMPLES:
        msgs.append({"role": "user", "content": user_message(s, t, (r,))})
        msgs.append({"role": "assistant", "content": json.dumps(answer, ensure_ascii=False)})
    msgs.append({"role": "user", "content": user_message(spoken, target, rules)})
    return msgs


def added_chars(marked: str, target: str) -> int:
    """正解文の側だけにある文字の数（句読点と箇条書きの記号を除いて話し言葉と対応づける）。"""
    s_norm = normalize(parse(marked).clean)[0]
    t_norm = normalize(target.replace("- ", ""))[0]
    return sum(j2 - j1 for tag, _, _, j1, j2 in
               difflib.SequenceMatcher(None, s_norm, t_norm, autojunk=False).get_opcodes() if tag in ("insert", "replace"))


def removed_chars(old: str, new: str) -> int:
    """元の正解文から消えた文字の数（句読点と箇条書きの記号を除く）。

    箇条書きの項目の行の末尾3文字の中の書き換え（「見直す」→「見直して」のような項目の末尾の語を話したとおりに戻す直し）は数えない。
    """
    chars, item_end = [], []
    for line in old.split("\n"):
        body = line[2:] if line.startswith("- ") else line
        kept = [c for c in body if c not in SKIP]
        for k, c in enumerate(kept):
            chars.append(c)
            item_end.append(line.startswith("- ") and k >= len(kept) - 3)
    a = "".join(chars)
    b = normalize(new.replace("- ", ""))[0]
    return sum(1 for tag, i1, i2, _, _ in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes()
               if tag in ("delete", "replace") for i in range(i1, i2) if not item_end[i])


def n_items(text: str) -> int:
    """箇条書きの項目数。"""
    return sum(line.startswith("- ") for line in text.split("\n"))


def new_terms(row: dict, new: str) -> list[str] | None:
    """直した正解文の用語の一覧。元の用語が1つでも減る、または話していない用語が入るなら None。"""
    old = row["target_text"]
    for term in row["terms"]:
        if new.count(term) < old.count(term):
            return None
    spoken = [s for s, _ in TERM.findall(row["spoken_marked"])]
    added = [s for s in dict.fromkeys(spoken) if s not in row["terms"] and s in new and s not in old]
    return row["terms"] + added


def _segments_of(text: str) -> list[str]:
    """句読点・改行・箇条書きの記号で区切った断片。"""
    return [s for s in re.split("[" + re.escape("".join(PUNCT)) + "]", text.replace("- ", "\n")) if s]


def _inserted(old: str, new: str) -> list[tuple[int, int, str]]:
    """元の正解文に対して新しい正解文で加わった部分（句読点と記号を除いた文字列上の位置と文字列）。"""
    a = normalize(old.replace("- ", ""))[0]
    b = normalize(new.replace("- ", ""))[0]
    return [(j1, j2, b[j1:j2]) for tag, _, _, j1, j2 in
            difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes() if tag in ("insert", "replace")]


def _near_subsequence(window: str, spoken: str, slack: int = 12) -> bool:
    """window の文字が spoken の中に、この順で、長さ len(window)+slack 以内の範囲に並ぶか（言いよどみ・繰り返しを飛ばして照合する）。"""
    for start in (i for i, c in enumerate(spoken) if window and c == window[0]):
        k, i = 0, start
        while i < len(spoken) and i - start < len(window) + slack and k < len(window):
            if spoken[i] == window[k]:
                k += 1
            i += 1
        if k == len(window):
            return True
    return False


def check(row: dict, new: str, kinds: set[str], both_kept: bool, method: str = "llm") -> str | None:
    """直した正解文の検査。問題があれば理由を返す。

    共通：話していない語（4文字以上）を足していない、用語の表記が保たれる（元の用語が減らず、加わる用語は話した語）、
    項目数が同じ、元の正解文の内容を消し過ぎていない、合図の語・印の無い言いよどみ（「その」など）を足していない。
    箇条書き：直した後に規則で「合わない」と判定されない、項目の頭の接続の語（「まず」など）を足していない。
    文ごとの言い直し：後の文の内容を減らさない。加える部分は、規則で見つけた「前の文の用語か前置き」を含み、
    それ以外に足すのは助詞と句読点だけ（前の文の述語や、言い直された内容を残す直しを除くため）。
    規則の直し：加えた語句と前後2文字が話し言葉にそのまま並んでいる（語の一部だけを戻す誤りを除くため）。
    """
    old, marked = row["target_text"], row["spoken_marked"]
    if not new or new == old:
        return "unchanged"
    clean = parse(marked).clean
    if added_chars(marked, new) > max(MAX_ADDED_CHARS, added_chars(marked, old)):
        return "adds_unspoken_chars"
    if new_terms(row, new) is None:
        return "term_lost"
    if n_items(new) != n_items(old):
        return "item_count_changed"
    if not both_kept and removed_chars(old, new) > MAX_REMOVED_CHARS:
        return "removes_target_content"
    words = {w for _, _, w in find_markers(clean)}
    if any(new.count(w) > old.count(w) for w in words):
        return "marker_added"
    seg_new, seg_old = _segments_of(new), _segments_of(old)
    if any(seg_new.count(h) > seg_old.count(h) for h in HESITATION):
        return "hesitation_added"
    if any(seg_new.count(c) > seg_old.count(c) for c in CONNECTIVES):
        return "connective_added"
    if any(line.strip() and not normalize(line.replace("- ", ""))[0] for line in new.split("\n")):
        return "punctuation_only_line"
    # 言いよどみの繰り返し（「の、の」「っていう、っていう」）を戻していない
    b = normalize(new.replace("- ", ""))[0]
    a_norm = normalize(old.replace("- ", ""))[0]
    for size in range(1, 7):
        for i in range(len(b) - 2 * size + 1):
            rep = b[i:i + 2 * size]
            if rep[:size] == rep[size:] and rep not in a_norm and not rep[:size].isdigit():
                return "repeat_added"
    if method == "rule":
        s_norm = normalize(clean)[0]
        a = normalize(old.replace("- ", ""))[0]
        b = normalize(new.replace("- ", ""))[0]
        for j1, j2, piece in _inserted(old, new):
            if not _near_subsequence(b[max(0, j1 - 2):j2 + 2], s_norm):
                return "rule_insert_not_spoken"
            if len(piece) >= 5 and piece[-5:] in a:
                return "rule_insert_duplicates"
            # 直前の文と同じ語句で始まる導入は言い直し（「MSSの移行。MSSの、作業」）とみなして戻さない
            if len(piece) >= 3 and piece[:3] in a[max(0, j1 - 30):j1]:
                return "rule_insert_restatement"
            if re.search(r"\d+つ目", piece):
                return "rule_insert_ordinal"
    if "list" in kinds:
        if analyze_list(marked, new)["status"] == "fix":
            return "list_still_fix"
        def starts(text: str) -> int:
            return sum(any(line[2:].startswith(c) for c in CONNECTIVES) or bool(re.match(r"\d+(つ目|、)", line[2:]))
                       for line in text.split("\n") if line.startswith("- "))
        if starts(new) > starts(old):
            return "connective_added"
        if any(line.startswith("- ") and re.search("、(" + "|".join(map(re.escape, CONNECTIVES)) + ")$", line.rstrip("。"))
               for line in new.split("\n")):
            return "connective_at_item_end"
        merged = "closing_maybe_merged"
        if merged in analyze_list(marked, new)["reasons"] and merged not in analyze_list(marked, old)["reasons"]:
            return "closing_merged_into_item"
    if "sentence" in kinds:
        old_mask, new_mask = kept_mask(clean, old), kept_mask(clean, new)
        hits = sentence_corrections(marked, old)
        for h in hits:
            start = clean.find(h["L"])
            if start >= 0:
                end = start + len(h["L"])
                if count_real(new_mask, clean, start, end, True) < count_real(old_mask, clean, start, end, True) - 1:
                    return "later_sentence_lost"
        if not both_kept:
            carry = [normalize(t)[0] for h in hits for t in h["dropped_terms"]] + \
                    [normalize(h["lead"])[0] for h in hits if h["lead"]]
            ins = "".join(x for _, _, x in _inserted(old, new))
            used = [c for c in carry if c and c in ins]
            if not used:
                return "sentence_insert_not_carry"
            if len(ins) > sum(len(c) for c in used) + 3:
                return "sentence_insert_too_long"
    return None


def targets() -> list[tuple[dict, set[str], bool]]:
    """LLMへ渡す行（行、決まりの種類、両方残した行か）。"""
    judgements = {j["id"]: j for j in read(DATA / "train-judgements.jsonl")}
    out = []
    for row in read(TRAIN):
        j = judgements.get(row["id"])
        if not j:
            continue
        kinds = set()
        lj, sj = j["list"], j["sentence"]
        if sj and sj["status"] in ("candidate", "fix"):
            kinds.add("sentence")
        # 箇条書きでも文ごとの言い直しをLLMへ渡す行は、規則で直さず箇条書きもLLMで点検する
        if lj and (lj["status"] == "undecidable" or (lj["status"] == "fix" and (not lj["rule_fixable"] or kinds))):
            kinds.add("list")
        if kinds:
            out.append((row, kinds, bool(sj and sj["both_kept"])))
    return out


def cmd_rules() -> None:
    """規則で直せる箇条書きの行を直し、同じ検査を通った行だけを残す。"""
    judgements = {j["id"]: j for j in read(DATA / "train-judgements.jsonl")}
    fixes, rejects = [], Counter()
    for row in read(TRAIN):
        j = judgements.get(row["id"])
        if not (j and j["list"] and j["list"]["rule_fixable"]):
            continue
        if j["sentence"] and j["sentence"]["status"] in ("candidate", "fix"):
            continue  # 文ごとの言い直しと合わせてLLMで点検する
        res = analyze_list(row["spoken_marked"], row["target_text"])
        if not rule_fixable(res):
            rejects["not_rule_fixable_now"] += 1
            continue
        new = fix_list(row["target_text"], res)
        reason = check(row, new, {"list"}, False, "rule")
        if reason:
            rejects[reason] += 1
            continue
        fixes.append({"id": row["id"], "method": "rule", "kinds": ["list"], "issues": sorted(set(res["issues"])),
                      "old": row["target_text"], "new": new, "terms": new_terms(row, new)})
    write(DATA / "rule-fixes.jsonl", fixes)
    print(json.dumps({"fixed": len(fixes), "rejects": dict(rejects)}, ensure_ascii=False))


def cmd_requests() -> None:
    """LLMへの依頼を書く（1行に1依頼、温度0）。"""
    reqs, kinds_count = [], Counter()
    for row, kinds, _ in targets():
        rules = tuple(sorted({"list": 1, "sentence": 2}[k] for k in kinds))
        kinds_count["+".join(sorted(kinds))] += 1
        reqs.append({"id": row["id"], "messages": messages_for(spoken_for_prompt(row["spoken_marked"]), row["target_text"], rules),
                     "temperature": 0.0, "top_p": 1.0, "top_k": 1, "max_tokens": 1024, "seed": 0})
    write(LLM / "requests.jsonl", reqs)
    print(json.dumps({"requests": len(reqs), "kinds": dict(kinds_count)}, ensure_ascii=False))


def parse_output(text: str) -> dict | None:
    """出力のJSONを取り出す（前後のコードブロックの印を除く）。"""
    text = text.strip()
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        return None
    try:
        obj = json.loads(m.group(0))
    except json.JSONDecodeError:
        return None
    return obj if isinstance(obj, dict) and isinstance(obj.get("target"), str) else None


def cmd_build() -> None:
    """LLMの出力を検査し、通った行を data/llm-fixes.jsonl に書く。"""
    outputs = {o["id"]: o for o in read(LLM / "outputs.jsonl")}
    fixes, report = [], Counter()
    by_kind = Counter()
    for row, kinds, both_kept in targets():
        kind = "+".join(sorted(kinds))
        if "sentence" in kinds:
            # 文ごとの言い直しの直しは、読んで確かめた品質が基準（方針に反する行5%以下）に届かなかったため差し替えない
            report[f"{kind}/not_applied"] += 1
            continue
        out = outputs.get(row["id"])
        if out is None or out.get("finish_reason") != "stop":
            report[f"{kind}/no_output"] += 1
            continue
        obj = parse_output(out["text"])
        if obj is None:
            report[f"{kind}/bad_json"] += 1
            continue
        new = obj["target"].strip()
        if obj.get("verdict") == "ok" or new == row["target_text"]:
            report[f"{kind}/judged_ok"] += 1
            continue
        reason = check(row, new, kinds, both_kept)
        if reason:
            report[f"{kind}/reject:{reason}"] += 1
            continue
        report[f"{kind}/fixed"] += 1
        by_kind[kind] += 1
        fixes.append({"id": row["id"], "method": "llm", "kinds": sorted(kinds), "old": row["target_text"], "new": new,
                      "terms": new_terms(row, new)})
    write(DATA / "llm-fixes.jsonl", fixes)
    (LLM / "build-report.json").write_text(json.dumps(dict(sorted(report.items())), ensure_ascii=False, indent=1) + "\n")
    print(json.dumps(dict(sorted(report.items())), ensure_ascii=False, indent=1))


def cmd_material() -> None:
    """F5-sc の train.jsonl の行を、規則と LLM の直しで差し替えた F6-ref の train.jsonl を書く。

    正解文に新しく加わった用語は、既存の検査（F4-sc の build_rules.Vocabulary：学習用の辞書にあり、held-out・test-novel・
    novel-custom の語でない）を通ることを確かめ、通らない行は元のまま残す。ほかの材料（実ASR、一覧、用語差し替え拡張）は
    F5-sc と同じファイルへのリンクにする。構成と検査の結果は data/F6-ref/material-audit.json。
    """
    import hashlib
    from build_rules import Vocabulary
    vocab = Vocabulary()
    fixes = {f["id"]: f for f in read(DATA / "rule-fixes.jsonl")}
    llm = {f["id"]: f for f in read(DATA / "llm-fixes.jsonl")}
    overlap = set(fixes) & set(llm)
    if overlap:
        raise ValueError(f"規則とLLMの両方で直した行がある: {sorted(overlap)[:5]}")
    fixes.update(llm)
    out_dir = DATA / "F6-ref"
    out_dir.mkdir(parents=True, exist_ok=True)
    n, applied, skipped = 0, Counter(), Counter()
    with TRAIN.open(encoding="utf-8") as src, (out_dir / "train.jsonl").open("w", encoding="utf-8") as dst:
        for line in src:
            row = json.loads(line)
            n += 1
            fix = fixes.get(row["id"])
            if fix:
                if row["target_text"] != fix["old"]:
                    raise ValueError(f"{row['id']}: 元の正解文が直したときと違う")
                added = [t for t in fix["terms"] if t not in row["terms"]]
                if not all(vocab.allowed(t) for t in added):
                    skipped["term_not_allowed"] += 1
                elif re.search(r"[{}\[\]|]", fix["new"]):
                    skipped["markup_in_target"] += 1
                else:
                    row = {**row, "target_text": fix["new"], "terms": fix["terms"]}
                    applied[fix["method"]] += 1
            dst.write(json.dumps(row, ensure_ascii=False) + "\n")
    src_dir = TRAIN.parent
    linked = {}
    for name in ("augmentation.jsonl", "first-pass.jsonl", "formatter-glossary.jsonl", "qwen06-hypothesis.jsonl",
                 "segment-merge.jsonl"):
        target = (src_dir / name).resolve()
        link = out_dir / name
        if link.is_symlink() or link.exists():
            link.unlink()
        link.symlink_to(target)
        linked[name] = str(target)
    sha = {name: hashlib.sha256(p.read_bytes()).hexdigest() for name, p in
           (("train.jsonl", out_dir / "train.jsonl"), ("F5-sc/train.jsonl", TRAIN))}
    audit = {"condition": "F6-ref", "rows": n, "changed": dict(applied), "changed_total": sum(applied.values()),
             "skipped_by_term_check": dict(skipped), "sha256": sha, "linked": linked}
    (out_dir / "material-audit.json").write_text(json.dumps(audit, ensure_ascii=False, indent=1) + "\n")
    print(json.dumps(audit, ensure_ascii=False))


def cmd_sample() -> None:
    """直した行から無作為に100行（random.Random(seed)、seed は引数。既定0）を選んで data/review-sample-<seed>.jsonl に書く（読んで確かめる用）。"""
    seed = int(sys.argv[2]) if len(sys.argv) > 2 else 0
    fixes = read(DATA / "rule-fixes.jsonl") + read(DATA / "llm-fixes.jsonl")
    rows = {r["id"]: r for r in read(TRAIN)}
    sample = random.Random(seed).sample(fixes, min(100, len(fixes)))
    write(DATA / f"review-sample-{seed}.jsonl", [{**f, "spoken_marked": rows[f["id"]]["spoken_marked"]} for f in sample])
    print(len(sample))


if __name__ == "__main__":
    {"rules": cmd_rules, "requests": cmd_requests, "build": cmd_build, "material": cmd_material,
     "sample": cmd_sample}[sys.argv[1]]()

"""型2（長い言いかけの放棄で、前半の要素を残す）の行を教師LLM（Gemma 4 31B-it）で作る。

使い方（faculty、~/voiceime-work-f4sc）：
  python3 source/llm_t2.py requests 1 # 依頼 data/llm/requests.jsonl（CPU）。2回目は requests 2（requests-r2.jsonl）
  （キューのジョブで vLLM を立て、source/client.py で data/llm/outputs.jsonl を作る）
  python3 source/llm_t2.py build      # 検査して data/rules/<学習か評価>-t2.jsonl（CPU）

条件の決め方（用途、口調、話題、フィラーの量）は第1版の生成（datagen/text の sentence_prompts）の選択肢から無作為に選ぶ。
話し方の型と正解の決まりは型2の定義に合わせてプロンプトで指定する。用語Xは学習材料に現れる学習用の語から選び、
評価用（val-selfcorr）のXは学習用の型2で使ったXと重ならない語にする。
検査は第1版の自動検査（datagen/text/checks.py の convert）に加え、patterns.py の規則で型2かつ「前半の要素を残す」と
判定されること、Xが話し言葉に1回・正解に1回だけあること、合図の語が正解に無いこと、正解文に話していない語を
4文字以上書き足していないこと、正解文が「言い方1の前の部分＋X（と助詞）＋合図の後の部分」と同じ文字の並び
（句読点を除く）であることを確かめる（check_structure）。
"""
from __future__ import annotations

import difflib
import json
import random
import re
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "datagen_text"))

from build_rules import (GLOSSARY_V2, OUT, TERM, TRAIN, Vocabulary, read, render, write)  # noqa: E402
from patterns import classify, find_markers, normalize, parse  # noqa: E402

F4 = Path.home() / "voiceime-work-f4sc"
LLM = F4 / "data/llm"
# 依頼する条件の数。1回目（学習2,000・評価180）は検査を通る率が約16%だったため、2回目（学習3,000・評価500）を足した。
N_CONDITIONS = {"train": 2000, "val": 180}
ROUND2_CONDITIONS = {"train": 3000, "val": 500}
# 使う行数。学習用は1,200行を上限とし、2回の生成で通った行がそれより少なければ通った行をすべて使う（下限600行）。
NEED = {"train": 1200, "val": 100}
MIN_TRAIN = 600
# 正解文で、話し言葉に無い文字として許す数（「を使って」→「で」のような助詞の言い換えの分）。
MAX_ADDED_CHARS = 3
PER_REQUEST = 5
MARKERS_T2 = ["やっぱり", "っていうか", "いや", "あ、違う", "じゃなくて", "訂正で", "ごめん、間違えた", "あ、いや"]

SYSTEM = """あなたは、日本語の音声入力ソフトの学習データを作る担当です。
このソフトは、話した言葉をそのまま書き起こした文（話し言葉）を受け取り、読みやすく整えた文を出力します。
指定された条件ごとに、日本人のエンジニアや研究者が実際に口にしそうな話し言葉 spoken と、それを整えた文 target の組を作ってください。

## spoken の書き方
- 声に出した通りに書く。話し言葉の語順、口調、くだけた言い方をそのまま残す。
- フィラー（えーと、えっと、あの、あのー、まあ、うーん、えー、その、あー など、意味を持たないつなぎの声）は、必ず {えーと} のように { } で囲む。フィラー以外を { } で囲まない。
- 英字で書くのが普通の語（指定された用語、GBなどの単位）は、必ず [[英字表記|カタカナの読み]] の形で書く。指定された用語は、指定された英字表記と読みをそのまま使う。
- [[ ]] の外に英字を1文字も書かない。指定されていない英字の技術用語・製品名・略語は使わない。必要なら「そのツール」のような一般的な言い方にする。
- データ、モデル、サーバー、グラフのように普通カタカナで書く外来語は、[[ ]] に入れずカタカナのまま書く。
- 数字は算用数字で書く。

## 今回作る話し方：長い言いかけの放棄
話し手は、ある内容を「言い方1」で言い始め、言い方1を文の途中まで言ったところで、指定された合図の語を言い、別の「言い方2」で最後まで言い直す。
- 言い方1は、合図の語の直前まで15〜45字。文として完結させず、句点を付けない（「〜を」「〜に」「〜して」「〜んだけど」などで途切れる）。言いよどみや語句の繰り返し（「グラフを、グラフを」）を含めてよい。
- 言い方1には、指定された用語Xを必ず1回だけ入れる。
- 言い方2では、用語Xを言わない（「それ」などの指示語でも言わない）。言い方2は、言い方1と同じ目的を、違う内容や違う言い方で言う。用語Yが指定された場合は、言い方2にYを入れる。
- 言い方1の前に、前置きの語句や別の文を付けてよい。言い方2の後に、別の文を続けてよい。

## target の書き方
- 言い方1の前の部分と、言い方2以降の部分は、通常どおり整える（フィラーを除く、句読点を付ける、内容を書き足さない、要約しない、口調を変えない）。
- 言い方1は、言い方2で言い直されているので target に残さない。ただし、言い方1のうち言い方2で言い直されていない要素（用語Xなど）は、target の自然な位置に残す。たとえば言い方1で「Xを使って」と言い、言い方2が道具に触れていなければ、target では「Xで」「Xを使って」のように用語Xを残す。
- 合図の語は target に残さない。
- [[英字表記|読み]] は英字表記だけを書く。{ }、[[ ]]、| の記号を target に残さない。

## 出力の形
条件ごとに {"i": 条件の番号, "spoken": "...", "abandoned": "...", "target": "..."} を作り、全体を1つのJSON配列として出力する。abandoned には、言い方1を spoken から一字一句そのまま抜き出して書く（印 { } [[ ]] も含め、合図の語は含めない）。前置きや説明は書かない。

## 例
条件1：用途=AIのコーディング支援への指示／話題のヒント=実験結果の可視化／長さ=中／フィラー=少し（1〜2個）／合図の語=「やっぱり」／口調=です・ます調
用語X：[[Pandas|パンダス]]
条件2：用途=チャットの返信／話題のヒント=監視とアラートの設定／長さ=中／フィラー=少し（1〜2個）／合図の語=「っていうか」／口調=くだけた調子
用語X：[[Grafana|グラファナ]]　用語Y：[[Prometheus|プロメテウス]]
条件3：用途=研究メモ／話題のヒント=共同研究者との打ち合わせ／長さ=中／フィラー=なし（0個）／合図の語=「あ、違う」／口調=常体（だ・である、メモ調）
用語X：[[Slack|スラック]]

出力：
[{"i": 1, "spoken": "{えーと}、[[Pandas|パンダス]]で売上のデータを、データを月ごとに集計して表に、{あの}、やっぱり、月ごとの推移が分かる折れ線グラフにしてもらえますか。", "abandoned": "[[Pandas|パンダス]]で売上のデータを、データを月ごとに集計して表に", "target": "Pandasで月ごとの推移が分かる折れ線グラフにしてもらえますか。"},
{"i": 2, "spoken": "[[Grafana|グラファナ]]のダッシュボードにエラーの件数を出すパネルを足して、{あー}、っていうか、[[Prometheus|プロメテウス]]のメトリクスからレイテンシの推移を見られるようにしといて。", "abandoned": "[[Grafana|グラファナ]]のダッシュボードにエラーの件数を出すパネルを足して", "target": "Grafanaのダッシュボードで、Prometheusのメトリクスからレイテンシの推移を見られるようにしといて。"},
{"i": 3, "spoken": "今日の打ち合わせの結果は、[[Slack|スラック]]のチャンネルに議事録を、議事録を貼っておいて、あ、違う、要点を3行にまとめて共有する。", "abandoned": "[[Slack|スラック]]のチャンネルに議事録を、議事録を貼っておいて", "target": "今日の打ち合わせの結果は、要点を3行にまとめてSlackのチャンネルで共有する。"}]

例の文をそのまま使わず、条件ごとに新しい内容を作ってください。"""

# 2回目の依頼で足した注意。1回目の出力の正解文に「〜しつつ」「〜と同時に」「〜よりも」のような話していない語の書き足しが多かったため。
SYSTEM_R2_NOTE = """

## 追加の注意（必ず守る）
- target には、spoken に無い語を足さない。「〜しつつ」「〜と同時に」「〜した上で」「〜よりも」「〜も踏まえて」のように、言い方1と言い方2をつなぐ語を書き足さない。
- 言い方1から残すのは、言い方2で言い直されていない名詞（用語Xなど）だけにし、言い方2の文の中にそのまま入れる。そのとき変えてよいのは助詞だけ（例：「Xを使って」→「Xで」）。
- 言い方1の動作（「〜を更新して」「〜をまとめて」など）は target に残さない。"""
SYSTEM_R2 = SYSTEM + SYSTEM_R2_NOTE


def load_prompt_options():
    """第1版の生成の条件の選択肢（用途、口調、話題、フィラーの量）。"""
    from sentence_prompts import FILLER_LEVELS, TONES, TOPIC_HINTS, USECASES
    return USECASES, TONES, TOPIC_HINTS, FILLER_LEVELS


def choose_terms(vocab: Vocabulary) -> tuple[list[dict], list[dict]]:
    """X・Yの候補：学習材料に現れ、使ってよく、用語集v2のtrainで読みが辞書にある語（分野つき）。"""
    usage = Counter(s for r in read(TRAIN) for s in r.get("terms", []))
    v2 = {r["surface"]: r for r in read(GLOSSARY_V2) if r["split"] == "train"}
    cands = [{"surface": s, "reading": v2[s]["readings"][0], "category": v2[s]["category"]}
             for s in sorted(usage) if s in v2 and vocab.allowed(s, v2[s]["readings"][0])
             and v2[s].get("kind") != "term" and not re.search(r"[\[\]{}|]", s)]
    rng = random.Random("f4sc-t2-terms")
    rng.shuffle(cands)
    # 評価用のXは学習用と重ならないよう、先頭の一部を評価用に分ける。
    return cands[N_CONDITIONS["val"]:], cands[:N_CONDITIONS["val"]]


def make_requests(round_no: int = 1) -> None:
    """依頼のJSONLと条件の記録を書く。2回目は条件の乱数と番号を替え、プロンプトに注意を足す。"""
    usecases, tones, topics, filler_levels = load_prompt_options()
    vocab = Vocabulary()
    train_terms, val_terms = choose_terms(vocab)
    by_cat = {}
    for t in train_terms + val_terms:
        by_cat.setdefault(t["category"], []).append(t)
    specs = []
    counts = N_CONDITIONS if round_no == 1 else ROUND2_CONDITIONS
    prefix = "t2" if round_no == 1 else "t2r2"
    # 2回目の学習用のXは、1回目で使った語の後ろから続けて選ぶ（同じ語を繰り返さない）
    offset = {"train": N_CONDITIONS["train"], "val": 0} if round_no == 2 else {"train": 0, "val": 0}
    for split, pool in (("train", train_terms), ("val", val_terms)):
        rng = random.Random(f"f4sc-t2-{split}" + ("" if round_no == 1 else "-r2"))
        for k in range(counts[split]):
            x = pool[(offset[split] + k) % len(pool)]
            y = None
            if rng.random() < 0.5:
                ys = [t for t in by_cat[x["category"]] if t["surface"] != x["surface"]]
                y = rng.choice(ys)
            usecase = rng.choice(list(usecases))
            specs.append({
                "id": f"{prefix}-{split}-{k:05d}", "split": split, "usecase": usecase, "tone": rng.choice(tones[usecase]),
                "topic": rng.choice(topics[x["category"]]), "length": rng.choice(["中", "長い"]),
                "filler_level": rng.choice(["none", "few", "normal"]), "marker": rng.choice(MARKERS_T2),
                "x": x, "y": y, "category": x["category"],
            })
    LLM.mkdir(parents=True, exist_ok=True)
    suffix = "" if round_no == 1 else "-r2"
    system = SYSTEM if round_no == 1 else SYSTEM_R2
    write(LLM / f"specs{suffix}.jsonl", specs)
    requests = []
    for n in range(0, len(specs), PER_REQUEST):
        chunk = specs[n:n + PER_REQUEST]
        lines = []
        for i, s in enumerate(chunk, 1):
            line = (f"条件{i}：用途={usecases[s['usecase']]}／話題のヒント={s['topic']}／長さ={s['length']}"
                    f"／フィラー={filler_levels[s['filler_level']]}／合図の語=「{s['marker']}」／口調={s['tone']}\n"
                    f"用語X：[[{s['x']['surface']}|{s['x']['reading']}]]")
            if s["y"]:
                line += f"　用語Y：[[{s['y']['surface']}|{s['y']['reading']}]]"
            lines.append(line)
        user = f"次の{len(chunk)}個の条件で作ってください。\n\n" + "\n".join(lines)
        rid = n // PER_REQUEST + (0 if round_no == 1 else 10000)
        requests.append({"id": f"req-{rid:05d}" if round_no == 2 else f"req-{rid:04d}",
                         "spec_ids": [s["id"] for s in chunk],
                         "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
                         "temperature": 1.0, "top_p": 0.95, "top_k": 64, "max_tokens": 4096,
                         "seed": rid})
    write(LLM / f"requests{suffix}.jsonl", requests)
    print(json.dumps({"specs": len(specs), "requests": len(requests),
                      "train_terms": len(train_terms), "val_terms": len(val_terms)}, ensure_ascii=False))


# 言い方1から残した用語Xの後ろに付けてよい語（助詞と、言い方1で話した「を使って」）。
GLUES = ("", "の", "で", "を", "は", "が", "に", "と", "も", "について", "において", "では", "には", "を使って")


def check_structure(marked: str, target: str, abandoned: str, x: str, marker: str) -> str | None:
    """正解文が「言い方1の前の部分＋X（と助詞）＋合図の後の部分」と同じ文字の並びかを確かめる（句読点を除く）。

    言い方1の前の部分を落とす、言い方2を言い換える、つなぎの語を書き足す、という誤りを除く。
    Xの後ろの助詞と同じ助詞が言い方2の最初の句にもある「XでYで」のような重なりも除く。
    """
    start = marked.find(abandoned)
    after_start = marked.find(marker, start + len(abandoned))
    if start < 0 or after_start < 0:
        return "structure_unparsed"
    prefix = normalize(parse(marked[:start]).clean)[0]
    after_clean = parse(marked[after_start + len(marker):]).clean
    after = normalize(after_clean)[0]
    # 言い方2の最初の句（合図の後の最初の読点・句点まで）
    first_clause = re.split(r"[、。？！]", after_clean.lstrip("、 "), maxsplit=1)[0]
    t_norm = normalize(target.replace("- ", ""))[0]
    x_norm = normalize(x)[0]
    for i in range(len(t_norm)):
        if not t_norm.startswith(x_norm, i):
            continue
        for glue in GLUES:
            j = i + len(x_norm)
            if t_norm.startswith(glue, j) and t_norm[:i] + t_norm[j + len(glue):] == prefix + after:
                # 「XでYで」「XをYを」：同じ助詞が言い方2の最初の句で名詞・用語の直後にもある
                if glue in ("で", "を", "に") and re.search(r"[A-Za-z0-9_.)ァ-ヶー一-龯]" + glue, first_clause):
                    return "structure_double_particle"
                # 「Xの、Y」：Xを読点で切り離して前に置いた形
                if glue == "の" and f"{x}の、" in target:
                    return "structure_dangling_no"
                return None
    return "structure_mismatch"


def check_type2(item: dict, spec: dict, row: dict) -> str | None:
    """型2として正しいかの追加の検査。問題があれば理由を返す。"""
    x = spec["x"]["surface"]
    marked, target = row["spoken_marked"], row["target_text"]
    if [s for s, _ in TERM.findall(marked)].count(x) != 1:
        return "x_not_once_in_spoken"
    if len(re.findall(r"(?<![A-Za-z0-9])" + re.escape(x) + r"(?![A-Za-z0-9])", target)) != 1:
        return "x_not_once_in_target"
    clean = parse(marked).clean
    words = [w for _, _, w in find_markers(clean)]
    if spec["marker"] not in words:
        return "marker_missing"
    if spec["marker"] in target:
        return "marker_in_target"
    abandoned = item.get("abandoned")
    if not isinstance(abandoned, str) or not abandoned or abandoned not in marked:
        return "abandoned_not_in_spoken"
    if f"[[{x}|" not in abandoned:
        return "x_not_in_abandoned"
    if spec["y"] and spec["y"]["surface"] not in row["terms"]:
        return "y_missing"
    # 正解文に話していない語を書き足していないこと（句読点を除いて対応づけ、正解文の側だけにある文字を数える）
    s_norm, t_norm = normalize(clean)[0], normalize(target.replace("- ", ""))[0]
    added = sum(j2 - j1 for tag, _, _, j1, j2 in
                difflib.SequenceMatcher(None, s_norm, t_norm, autojunk=False).get_opcodes() if tag in ("insert", "replace"))
    if added > MAX_ADDED_CHARS:
        return "target_adds_words"
    reason = check_structure(marked, target, abandoned, x, spec["marker"])
    if reason:
        return reason
    result = classify(marked, target)
    if not result["2"]:
        return "rule_not_type2"
    if x not in result["2_carry"]:
        return "rule_not_carry"
    return None


def build() -> None:
    """出力を検査して行にし、学習用1,200行・評価用100行を条件の順に選んで書く。"""
    from checks import Glossary, Reject, convert
    from common import parse_items
    vocab = Vocabulary()
    gl = Glossary.from_rows(read(GLOSSARY_V2))
    # 1回目と2回目の条件・依頼・出力をまとめて読み、1回目、2回目の順に通った行を使う
    specs, requests, outputs = {}, {}, []
    for suffix in ("", "-r2"):
        if not (LLM / f"outputs{suffix}.jsonl").exists():
            continue
        specs.update({s["id"]: s for s in read(LLM / f"specs{suffix}.jsonl")})
        requests.update({r["id"]: r for r in read(LLM / f"requests{suffix}.jsonl")})
        outputs += sorted(read(LLM / f"outputs{suffix}.jsonl"), key=lambda o: o["id"])
    rejects = Counter()
    accepted = {"train": [], "val": []}
    seen_targets = set()
    for out in outputs:
        ids = requests[out["id"]]["spec_ids"]
        if out.get("finish_reason") != "stop":
            rejects["truncated"] += len(ids)
            continue
        try:
            items = parse_items(out["text"])
        except Exception:
            rejects["json"] += len(ids)
            continue
        by_i = {it.get("i"): it for it in items if isinstance(it, dict)}
        for i, sid in enumerate(ids, 1):
            spec = specs[sid]
            item = by_i.get(i)
            if item is None:
                rejects["missing_item"] += 1
                continue
            cond = {"terms": [spec["x"]] + ([spec["y"]] if spec["y"] else []), "split": "train",
                    "filler_level": spec["filler_level"], "numbers": True, "english_phrase": None,
                    "restatement": spec["marker"], "enumeration": False, "no_change": False,
                    "instruction_like": False}
            try:
                row = convert(cond, item.get("spoken"), item.get("target"), gl, item.get("abandoned", ""))
            except Reject as e:
                rejects[str(e)] += 1
                continue
            if not all(vocab.allowed(s, r) for s, r in TERM.findall(row["spoken_marked"])):
                rejects["term_not_allowed"] += 1
                continue
            reason = check_type2(item, spec, row)
            if reason:
                rejects[reason] += 1
                continue
            if row["target_text"] in seen_targets:
                rejects["duplicate"] += 1
                continue
            seen_targets.add(row["target_text"])
            accepted[spec["split"]].append((spec, item, row))
    report = {"rejects": dict(rejects.most_common()), "accepted": {k: len(v) for k, v in accepted.items()}}
    for split, rows in accepted.items():
        floor = MIN_TRAIN if split == "train" else NEED[split]
        if len(rows) < floor:
            print(json.dumps(report, ensure_ascii=False))
            raise ValueError(f"{split}: {len(rows)}/{floor}行しか通らない")
        out_rows = []
        rng = random.Random(f"f4sc-t2-{split}-glossary")
        for n, (spec, item, row) in enumerate(rows[:NEED[split]], 1):
            spoken_terms = list(dict.fromkeys(s for s, _ in TERM.findall(row["spoken_marked"])))
            # 一覧は第1版と同じく、話した語に無関係な語（0〜10語）を混ぜて並べ替える
            distract = [s for s in rng.sample(sorted(vocab.readings), 40) if vocab.allowed(s) and s not in spoken_terms]
            glossary = [{"surface": s, "readings": vocab.readings[s]} for s in spoken_terms + distract[:rng.randint(0, 10)]]
            rng.shuffle(glossary)
            kana, mixed = render(row["spoken_marked"])
            prefix = "selfcorr" if split == "train" else "valsc"
            out_rows.append({
                "id": f"{prefix}-t2-{n:05d}", "split": "train" if split == "train" else "val-selfcorr",
                "spoken_text": kana, "spoken_text_kana": kana, "spoken_text_mixed": mixed,
                "target_text": row["target_text"], "terms": row["terms"], "glossary": glossary,
                "source": "synthetic-selfcorr-llm", "domain": spec["category"], "fillers": row["fillers"],
                "tags": ["self_correction"], "usecase": spec["usecase"], "spoken_marked": row["spoken_marked"],
                "est_seconds": row["est_seconds"], "gen_id": spec["id"], "selfcorr_type": "2",
                "abandoned": item["abandoned"],
            })
        write(OUT / f"{split}-t2.jsonl", out_rows)
    (LLM / "build-report.json").write_text(json.dumps(report, ensure_ascii=False, indent=1) + "\n")
    print(json.dumps(report, ensure_ascii=False))


if __name__ == "__main__":
    if sys.argv[1] == "requests":
        make_requests(int(sys.argv[2]) if len(sys.argv) > 2 else 1)
    else:
        build()

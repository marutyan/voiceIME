"""一般の話題の、話し言葉に近い文を、公開の重みの言語モデル（OpenAI互換のサーバ）で作る。

整形モデルに「一般の話題のカタカナ語は書き換えない」ことを教える学習例の元にする。Wikipedia の文は書き言葉なので、
チャットやメモで実際に入力しそうな文を補うために使う。標準ライブラリだけで動き、サーバのある端末で実行する。
出力は記事形式（`id`・`text`）の JSONL で、build_keep.py の --articles にそのまま渡せる。
"""
import argparse
import concurrent.futures
import json
import random
import re
import urllib.request

# 話題。技術の話題（学習材料に既に多い）は入れない。
TOPICS = [
    "海外旅行の計画", "国内旅行の思い出", "週末のおでかけ", "レストランやカフェ", "料理とレシピ", "お菓子作り", "スーパーでの買い物",
    "サッカー", "野球", "バスケットボール", "テニス", "マラソンやジョギング", "オリンピック", "映画", "海外ドラマ", "アニメや漫画",
    "音楽とライブ", "クラシック音楽", "美術館や展覧会", "読書と小説", "世界の歴史", "日本の歴史", "世界の地理と国々", "ヨーロッパの都市",
    "アジアの国々", "アメリカの都市", "動物やペット", "植物とガーデニング", "天気や季節", "健康と運動", "病院や薬", "ファッション",
    "インテリアや家具", "引っ越しや住まい", "車やバイク", "電車や飛行機", "子育てや学校", "大学の授業やサークル", "アルバイトや就職活動",
    "職場の雑談", "家族や友人との予定", "誕生日やプレゼント", "お祭りや年中行事", "ニュースや時事", "経済やお金", "宇宙や天文学",
    "化学や生物の話", "建築や街並み", "ゲームやボードゲーム", "キャンプや登山", "釣りや海", "温泉やホテル", "お酒やワイン", "コーヒーや紅茶",
]
STYLES = [
    "友人へのチャット", "家族へのメッセージ", "同僚への連絡", "丁寧なメール", "自分用のメモ", "日記", "予定の相談", "感想を伝える文",
    "質問する文", "説明する文",
]
PROMPT = """日本語の文を{n}個作ってください。音声入力で実際に話して入力しそうな、自然な文にしてください。

条件：
- 話題は「{topic}」、文体は「{style}」。
- 1つの文は20〜70文字。1文で完結させる。
- 各文に、カタカナの語（地名、人名、国名、料理、スポーツ用語、ブランド、外来語など）を1つ以上入れる。文ごとに違う語を使う。
- 英字（アルファベット）、括弧、引用符、絵文字、記号は使わない。数字は使ってよい。
- プログラミング、IT、AI、ソフトウェアの話題にはしない。
- 「えーと」などのフィラーは入れない。

出力は JSON の配列だけにしてください（例：["文1。", "文2。"]）。説明は書かないでください。"""


def request(url: str, prompt: str, seed: int) -> list[str]:
    """サーバへ1回問い合わせ、返ってきた配列の中の文字列を返す。壊れた出力は空の一覧にする。"""
    body = json.dumps({"model": "local", "messages": [{"role": "user", "content": prompt}],
                       "temperature": 1.0, "top_p": 0.95, "seed": seed, "max_tokens": 2500}).encode()
    req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=300) as response:
            text = json.load(response)["choices"][0]["message"]["content"]
        found = re.search(r"\[.*\]", text, re.S)
        items = json.loads(found.group(0)) if found else []
        return [item.strip() for item in items if isinstance(item, str)]
    except Exception as error:  # 1回の失敗で全体を止めない。件数は呼び出し側で数える。
        print(f"失敗（seed {seed}）: {error}", flush=True)
        return []


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="http://127.0.0.1:8080/v1/chat/completions")
    parser.add_argument("--out", required=True)
    parser.add_argument("--calls", type=int, default=300)
    parser.add_argument("--per-call", type=int, default=20)
    parser.add_argument("--workers", type=int, default=3)
    parser.add_argument("--seed", type=int, default=0)
    args = parser.parse_args()
    rng = random.Random(args.seed)
    jobs = [(rng.choice(TOPICS), rng.choice(STYLES), args.seed * 100000 + i) for i in range(args.calls)]
    seen: set[str] = set()
    kept = 0
    with open(args.out, "w", encoding="utf-8") as out, concurrent.futures.ThreadPoolExecutor(args.workers) as pool:
        futures = {pool.submit(request, args.url, PROMPT.format(n=args.per_call, topic=t, style=s), seed): (t, s, seed)
                   for t, s, seed in jobs}
        for future in concurrent.futures.as_completed(futures):
            topic, style, seed = futures[future]
            for number, sentence in enumerate(future.result()):
                if sentence in seen:
                    continue
                seen.add(sentence)
                # build_keep.py が「記事ごとに1文」を選ぶので、1文を1記事として書く。
                out.write(json.dumps({"id": f"chat-{seed}-{number}", "topic": topic, "style": style, "text": sentence},
                                     ensure_ascii=False) + "\n")
                kept += 1
            out.flush()
    print(json.dumps({"calls": args.calls, "sentences": kept}, ensure_ascii=False))


if __name__ == "__main__":
    main()

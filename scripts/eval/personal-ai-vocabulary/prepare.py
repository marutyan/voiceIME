"""頻用36語（`glossary.tsv`）の合成音声の評価集合を、別の声・文型で学習用、開発用、最終評価用に書き出す。

実行例（手元のMac、リポジトリの直下で）：
    .venv/bin/python scripts/eval/personal-ai-vocabulary/prepare.py --out data/personal-ai-vocabulary/<名前>
"""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import subprocess
import unicodedata

# 本人が挙げた分野の音声入力で想定する言い方。分割間で文型と話者を共有しない。
PATTERNS = {
    "train": {
        "ai": ("次の案は{}に聞きたい。", "えっと、{}の結果をあとで見よう。", "先に結果を共有して、それから{}の出力を読む。",
               "{}の設定を一度見せてもらえる？", "昨日の案と{}の提案を見比べて。", "先月、いや、今月の{}の説明を読んで。"),
        "dl": ("{}を試したときのログを探して。", "あの、{}の挙動もメモしておきます。", "{}の確認に時間がかかりそう。",
               "{}について、前回との違いはどこ？", "実行する前に{}をもう一度確認します。", "先に集計表、いや、先に{}の説明を載せて。"),
        "cv": ("{}の実験で一番変わったところはどこですか。", "今日の報告に{}の結果を載せます。", "えーと、{}だけ先に出してくれる？",
               "{}を使う前提でデータを見ておいて。", "失敗例を見てから{}の話をしよう。", "{}について、あ、背景を一言書いてから説明します。"),
    },
    "dev": {
        "ai": ("保留にしていた案を{}でもう一回見てみよう。", "昨日は{}の返答をどこにメモしたっけ？"),
        "dl": ("今作った図に{}の説明を一文添えてください。", "{}の件だけ次の打ち合わせで相談したい。"),
        "cv": ("新しいデータで{}を使った結果を見せてください。", "先週の発表でも{}について少し触れたよね。"),
    },
    "test": {
        "ai": ("{}", "今回は{}を使います。", "{}に渡す前に日本語を整えてほしい。",
               "あの、{}に投げた質問を見直しておいて。", "別の案も見てから{}の回答を採用します。",
               "返事が来たら、{}の出力を手元で試したい。", "さっき開いていた{}の画面に戻ります。",
               "{}にも同じ条件で試してもらえますか。", "今すぐじゃなくていいので、あとで{}を確認して。"),
        "dl": ("{}", "{}の要点をまとめて。", "{}で結果が変わる理由を一緒に考えたい。",
               "あのー、発表では{}にも触れます。", "実験ノートから{}について書いた箇所を探してください。",
               "比較表を作って、{}の条件を右に書いて。", "明日の予定に{}の調査を入れておく。",
               "もう一つ質問。{}って、今の構成でどうなってる？", "昨日話した{}のことを共同研究者に伝えます。"),
        "cv": ("{}", "{}の例が一つ欲しい。", "まず{}から始めて、次に失敗画像を確認します。",
               "あの、評価の章は{}の話から入ってください。", "{}を変えたらどこに影響が出ましたか。",
               "今見ている画像は{}を使った方です。", "コメント欄で{}について聞かれました。",
               "この論文を読んだら、{}の設定と比べてみよう。", "報告は急がないので{}まで結果が揃ってからで大丈夫。"),
    },
}
VOICES = {
    "train": ("Kyoko", "Eddy (Japanese (Japan))", "Flo (Japanese (Japan))"),
    "dev": ("Reed (Japanese (Japan))",),
    "test": ("Sandy (Japanese (Japan))", "Shelley (Japanese (Japan))", "Rocko (Japanese (Japan))"),
}
# 分割ごとの近音・一般文。残りの対照文には各分割に対応する既存の一般文を使う。
CONTROLS = {
    "train": ("ローラーの跡が残ったから拭いて。", "冷たい炭酸の方にします。", "あ、電話じゃなくてチャットで連絡して。"),
    "dev": ("このコードで扉が開くみたい。", "次の角で右、あ、左に曲がって。"),
    "test": ("兄はクロードの絵が好きだと言っていた。", "電源コードを棚に戻して。",
             "次のページの地図を見せて。", "急な雨で遠くが見えなくなった。", "上流の石は丸いものが多い。",
             "小さな皿、いや、大きい皿を出してください。"),
}
# カタカナで明記したフィラーと言い直しのうち、整形後に落とす部分。
DROP = ("先月、いや、", "先に集計表、いや、", "えっと、", "あのー、", "あの、", "えーと、", "電話じゃなくて", "あ、",
        "右、", "小さな皿、いや、")


def read_jsonl(path: Path) -> list[dict]:
    """内容の固定されたJSON Linesを読み込む。"""
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def write_jsonl(path: Path, rows: list[dict]) -> None:
    """新しい実験の入力を安定した順序で保存する。"""
    with path.open("x", encoding="utf-8") as file:
        for row in rows:
            file.write(json.dumps(row, ensure_ascii=False) + "\n")


def fixed_text(text: str) -> str:
    """この台本で明記した口癖・言い直しを正解文から除く。"""
    for removed in DROP:
        text = text.replace(removed, "")
    return text


def read_glossary() -> dict[str, tuple[str, ...]]:
    """頻用語と読みを、分野を保持した辞書として読み込む。"""
    rows = {}
    for line in Path(__file__).with_name("glossary.tsv").read_text(encoding="utf-8").splitlines():
        group, term, *readings = line.split("\t")
        if term in rows or not readings or group not in PATTERNS["train"]:
            raise ValueError(f"不明な辞書行: {term}")
        rows[term] = (group, *readings)
    return rows


def make_audio(task: tuple[Path, dict]) -> None:
    """確認用の同じ音声を再生成せずに使えるよう、発話ごとにWAVを作る。"""
    output, row = task
    path = output / row["audio_path"]
    subprocess.run(
        ["say", "-v", row["voice"], "-o", str(path), "--data-format=LEI16@16000", row["spoken_text"]],
        check=True, timeout=45,
    )
    if path.stat().st_size <= 44:
        raise ValueError(f"音声が空です: {path}")


def main() -> None:
    """頻用語の指定どおりの分割と台本から、音声と正解のセットを生成する。"""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    out = parser.parse_args().out.resolve()
    out.mkdir(parents=True, exist_ok=False)
    glossary = read_glossary()
    write_jsonl(out / "glossary.jsonl", [
        {"surface": term, "readings": readings, "category": group}
        for term, (group, *readings) in glossary.items()
    ])
    used_text: set[str] = set()
    tasks = []
    for split, groups in PATTERNS.items():
        rows = []
        directory = f"{split}-audio"
        (out / directory).mkdir()
        for term, (group, *readings) in glossary.items():
            for index, pattern in enumerate(groups[group]):
                # 読みの選択は固定。別表記が隣の分割に偏りすぎないよう順に回す。
                reading = readings[(index + len(split)) % len(readings)] if term.isascii() else term
                rows.append({"spoken_text": pattern.format(reading), "target_text": fixed_text(pattern.format(term)),
                             "group": group, "terms": [term], "glossary": [{"surface": term, "readings": readings}]})
        for text in CONTROLS[split]:
            rows.append({"spoken_text": text, "target_text": fixed_text(text), "group": "control",
                         "terms": [], "glossary": []})
        for index, row in enumerate(rows):
            key = unicodedata.normalize("NFKC", row["target_text"]).strip("。？！")
            if key in used_text:
                raise ValueError(f"正解文が重複: {key}")
            used_text.add(key)
            row_id = f"personal-{split}-{index + 1:03d}"
            row.update(id=row_id, voice=VOICES[split][index % len(VOICES[split])],
                       audio_path=f"{directory}/{row_id}.wav", split=split)
            tasks.append((out, row))
        write_jsonl(out / f"{split}-scripted.jsonl", rows)
        print(f"{split}: 台本 {len(rows)}件", flush=True)
    with ThreadPoolExecutor(max_workers=3) as pool:
        list(pool.map(make_audio, tasks))
    print(f"合成音声 {len(tasks)}件", flush=True)


if __name__ == "__main__":
    main()

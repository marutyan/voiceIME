"""文章データから読み上げる行を選び、選んだidの一覧と、生成に渡す入力JSONLを書く。

集合ごとに件数を指定し、全件より少なければseedを固定して無作為に選ぶ。
選んだidは集合ごとのテキストファイル（1行1id、元のファイルの順）に残し、後から同じ選択を確かめられるようにする。

使い方:
    python select_rows.py --text-dir data/text --out data/tts/work \
        --count test-synth=1000 --count val=1000 --count train=10000 --seed 0
"""

import argparse
import json
import random
from pathlib import Path


def select_ids(ids: list[str], count: int, seed: int) -> set[str]:
    """idの一覧から count 件を無作為に選ぶ。count が全件以上なら全件を返す。"""
    if count >= len(ids):
        return set(ids)
    return set(random.Random(seed).sample(ids, count))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--text-dir", type=Path, required=True, help="<split>.jsonl が置かれたディレクトリ")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--count", action="append", required=True, help="<split>=<件数>。複数指定できる")
    parser.add_argument("--seed", type=int, default=0)
    args = parser.parse_args()

    args.out.mkdir(parents=True, exist_ok=True)
    selected_rows = []
    for spec in args.count:
        split, count = spec.split("=")
        lines = [line for line in (args.text_dir / f"{split}.jsonl").read_text().splitlines() if line.strip()]
        rows = [json.loads(line) for line in lines]
        chosen = select_ids([r["id"] for r in rows], int(count), args.seed)
        picked = [r for r in rows if r["id"] in chosen]
        (args.out / f"selected_ids_{split}.txt").write_text("".join(r["id"] + "\n" for r in picked))
        selected_rows += picked
        print(f"{split}: {len(rows)}件から{len(picked)}件")
    with (args.out / "input.jsonl").open("w") as f:
        for r in selected_rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")


if __name__ == "__main__":
    main()

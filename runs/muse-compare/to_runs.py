"""本人が貼った Muse の出力（muse.md）を、評価の report が読める E2E の行（JSONL）へ変換する。

Muse は音声ファイルを受け取れないので、本人が同じ台本を読み直した出力を同じ採点にかけるために使う。
"""
import argparse
import json
import re
from pathlib import Path


def read_outputs(path: Path) -> dict[str, str]:
    """「## id」の節ごとに「Muse：」の後ろの文字列（複数行可）を取り出す。

    何も出なかった文は「なし」と書いてもらい、空の出力として採点する。未記入の節は読んでいない文として除く。
    """
    outputs: dict[str, str] = {}
    for section in re.split(r"^## ", path.read_text(encoding="utf-8"), flags=re.M)[1:]:
        sample_id, _, body = section.partition("\n")
        _, found, text = body.partition("Muse：")
        if found and text.strip():
            outputs[sample_id.strip()] = "" if text.strip() == "なし" else text.strip()
    return outputs


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--muse", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--system", default="muse")
    args = parser.parse_args()
    outputs = read_outputs(args.muse)
    with args.out.open("w", encoding="utf-8") as f:
        for sample_id, hyp in outputs.items():
            row = {"id": sample_id, "system": args.system, "stage": "e2e", "hyp": hyp, "format_ok": True}
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
    print(f"{len(outputs)} 件を書き出しました: {args.out}")


if __name__ == "__main__":
    main()

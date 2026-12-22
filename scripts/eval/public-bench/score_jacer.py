"""公開の評価（asr-ja-bench）と同じ採点ライブラリ jacer で、認識結果のファイルを採点する。

公開されている他モデルの値と並べるため、正解文と採点の定義を公開の評価と同じにする。jacer はプロジェクトの依存に入れず、
別の環境の Python でこのスクリプトを実行する（使い方は同じ場所の README.md）。
"""
import argparse
import json
from pathlib import Path

import jacer


def read_rows(path: Path) -> list[dict]:
    """JSONL を行の辞書の一覧として読む。"""
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, required=True, help="id と target_text（正解文）を持つ JSONL")
    parser.add_argument("--run", action="append", nargs=3, metavar=("名前", "ファイル", "項目"), required=True,
                        help="採点する結果。項目は認識結果の文字列が入っている欄の名前（hyp、raw_text など）")
    args = parser.parse_args()
    references = {row["id"]: row["target_text"] for row in read_rows(args.manifest)}
    report = {"metrics_version": jacer.METRICS_VERSION, "utterances": len(references), "systems": {}}
    for name, path, field in args.run:
        hypotheses = {row["id"]: row.get(field) or "" for row in read_rows(Path(path))}
        missing = sorted(set(references) - set(hypotheses))
        if missing:
            raise SystemExit(f"{name}: 結果の無い発話が {len(missing)} 件ある（例 {missing[:3]}）")
        ids = sorted(references)
        scores = jacer.cer([references[i] for i in ids], [hypotheses[i] for i in ids], jacer.METRICS)
        report["systems"][name] = {metric: round(100 * value, 2) for metric, value in scores.items()}
    print(json.dumps(report, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()

"""F7-short の学習の引数（train_summary.json の args）を F5-sc-s0 と比べ、違いが train、seed、output_dir だけであることを確かめる（CPU、faculty）。"""
import json
import sys
from pathlib import Path

HOME = Path.home()
REFERENCE = HOME / "voiceime-work-f5sc/formatter-models/F5-sc-s0/train_summary.json"
MODELS = HOME / "voiceime-work-f7short/formatter-models"
# 学習の条件のうち、変えてよい引数（材料、seed、出力先）。
ALLOWED = {"train", "seed", "output_dir"}


def main() -> None:
    """各モデルの引数の差を表示し、許した3つ以外に差があれば失敗で終える。結果は args-diff.json に残す。"""
    reference = json.loads(REFERENCE.read_text())["args"]
    report = {}
    for name in sys.argv[1:]:
        args = json.loads((MODELS / name / "train_summary.json").read_text())["args"]
        keys = sorted(set(args) | set(reference))
        diff = {k: [reference.get(k), args.get(k)] for k in keys if reference.get(k) != args.get(k)}
        report[name] = {"compared_with": str(REFERENCE), "differences": diff, "only_allowed": set(diff) <= ALLOWED}
        print(name, json.dumps(diff, ensure_ascii=False), flush=True)
    (MODELS / "args-diff.json").write_text(json.dumps(report, ensure_ascii=False, indent=1) + "\n")
    if not all(r["only_allowed"] for r in report.values()):
        raise SystemExit("train、seed、output_dir 以外の引数に差がある")


if __name__ == "__main__":
    main()

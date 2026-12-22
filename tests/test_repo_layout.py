"""リポジトリの構成の決まりを、Gitの追跡ファイルで確かめる。

記録や図が`docs/`や`runs/`へ散らばり続けるのを防ぐためのテスト。決まりを変えるときは、このファイルの定数を直す。
"""

import subprocess
from pathlib import Path, PurePosixPath

import pytest

REPO = Path(__file__).resolve().parents[1]
# `docs/`の直下に置いてよいもの。実験の記録は`results.csv`の1行に、作業の状態は`STATUS.md`にまとめる。
DOCS_ALLOWED = {"SPEC.md", "STATUS.md", "results.csv", "engine-protocol.md", "ui-mock"}
# `docs/STATUS.md`の行数の上限。経緯を書き足し続けず、現時点のまとめだけに保つ。
STATUS_MAX_LINES = 150
# 画像とみなす拡張子と、画像を置いてよい場所。
IMAGE_SUFFIXES = {".png", ".pdf", ".svg"}
IMAGE_DIRS = ("figures/", "app/", "docs/ui-mock/")


def layout_violations(tracked: list[str]) -> list[str]:
    """追跡ファイルのうち、置き場所の決まりに反するものを理由付きで返す。"""
    violations = []
    for path in tracked:
        parts = PurePosixPath(path).parts
        if parts[0] == "docs" and parts[1] not in DOCS_ALLOWED:
            violations.append(f"{path}: docs/の直下に置いてよいものではない")
        if parts[0] == "runs":
            violations.append(f"{path}: runs/は出力専用で、Gitで管理しない")
        if PurePosixPath(path).suffix.lower() in IMAGE_SUFFIXES and not path.startswith(IMAGE_DIRS):
            violations.append(f"{path}: 画像はfigures/に置く")
    return violations


@pytest.mark.parametrize(
    "path",
    ["docs/PROGRESS.md", "docs/experiments/2026-12-22-example.md", "runs/example/run.py", "runs/example/summary.json",
     "scripts/eval/result.png", "docs/figure.svg", "train/formatter/loss.PDF"],
)
def test_layout_check_rejects_misplaced_files(path):
    """決まりに反する置き場所を見落とさない。"""
    assert layout_violations([path])


def test_layout_check_accepts_expected_files():
    """決まりどおりの置き場所を誤って弾かない。"""
    assert layout_violations([
        "README.md", "docs/SPEC.md", "docs/STATUS.md", "docs/results.csv", "docs/engine-protocol.md",
        "docs/ui-mock/index.html", "docs/ui-mock/pill.png", "app/Sources/avatar.png",
        "figures/example/cer/cer.pdf", "figures/.work/example/cer/plot.py", "scripts/eval/bench_engine.py",
    ]) == []


def test_tracked_files_follow_layout():
    """今の追跡ファイルがすべて決まりどおりの場所にある。"""
    # `-z`を付け、日本語のファイル名がエスケープされないようにする。
    output = subprocess.run(["git", "ls-files", "-z"], cwd=REPO, check=True, capture_output=True, text=True).stdout
    violations = layout_violations([path for path in output.split("\0") if path])
    assert not violations, "\n".join(violations)


def test_status_stays_short():
    """作業状況のファイルが、現時点のまとめとして読める長さに収まっている。"""
    lines = (REPO / "docs/STATUS.md").read_text(encoding="utf-8").splitlines()
    assert len(lines) <= STATUS_MAX_LINES, f"docs/STATUS.mdが{len(lines)}行ある"

"""Colab CLIでGPUを借りて`train.py`を実行し、学習後の重みを手元へ持ち帰ってMLXの4bitへ変換する。

手元のMacで、作業ツリーの直下から実行する。`--`の後ろは`train.py`へそのまま渡す
（`--train`、`--val`、`--glossary`、`--*-asr-run`のファイルは自動でColabへ送り、path を置き換える）。
    uv run python train/formatter/colab_train.py --name <実験名> --gpu L4 --colab-config <state.json> -- \\
        --model Qwen/Qwen3.5-0.8B --train data/text/train.jsonl --val data/text/val.jsonl --method lora

結果は`/Users/marutyan/PrivateDev/voiceIME/models/formatter/<実験名>/`の`hf/`（Hugging Face形式）、
`mlx-4bit/`（変換後）、`train_summary.json`に置く。セッションは成否によらず最後に止める。
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

# 学習後の重みの置き場所（Gitの外）。
MODELS_ROOT = Path("/Users/marutyan/PrivateDev/voiceIME/models/formatter")
# 作業ツリーの直下（このファイルは train/formatter/ にある）。
REPO_ROOT = Path(__file__).resolve().parents[2]
# `train.py`の引数のうち、手元のファイルを指すためColabへ送る必要があるもの。
FILE_ARGS = ("--train", "--val", "--glossary", "--train-asr-run", "--val-asr-run")
# Colab上の作業場所。
REMOTE_ROOT = "/content/formatter"
# コードとデータのtarの置き場所。uploadは既存のdirへしか書けないため、/content の直下に置く。
REMOTE_BUNDLE = "/content/formatter-bundle.tar.gz"
# Colabへ入れる学習用の依存。手元で動作を確かめた版に固定し、Colabの既定の版の変化で結果が変わらないようにする。
PIP_PACKAGES = "transformers==5.23.0 peft==0.22.0 accelerate rapidfuzz"

# Colabのkernelで実行する処理。依存を入れ、`train.py`を子processで動かし、結果をtarにまとめる。
REMOTE_SCRIPT = r"""
import json, os, subprocess, sys, tarfile
root = os.environ["FORMATTER_ROOT"]
with tarfile.open(os.environ["FORMATTER_BUNDLE"]) as t:
    t.extractall(root, filter="data")
subprocess.run([sys.executable, "-m", "pip", "install", "-q", *os.environ["PIP_PACKAGES"].split()], check=True)
args = json.loads(os.environ["TRAIN_ARGS"])
env = dict(os.environ, PYTHONPATH=f"{root}/src", PYTHONUNBUFFERED="1")
proc = subprocess.Popen([sys.executable, f"{root}/train/formatter/train.py", *args], env=env,
                        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
for line in proc.stdout:
    print(line, end="", flush=True)
if proc.wait() != 0:
    raise SystemExit(f"train.py failed: {proc.returncode}")
with tarfile.open(f"{root}/result.tar", "w") as t:
    t.add(f"{root}/out/final", arcname="hf")
    t.add(f"{root}/out/train_summary.json", arcname="train_summary.json")
print("RESULT_READY", flush=True)
"""


def colab(config: str | None, *args: str, timeout: float | None = None) -> None:
    """Colab CLIを1回呼ぶ。失敗したら例外にする。"""
    cmd = ["colab"] + (["--config", config] if config else []) + list(args)
    subprocess.run(cmd, check=True, timeout=timeout)


def bundle_sources(train_args: list[str], tmp: Path) -> tuple[Path, list[str]]:
    """コードとデータをtar.gzにまとめ、`train.py`の引数のpathをColab上のpathへ置き換える。"""
    remote_args = list(train_args)
    bundle = tmp / "bundle.tar.gz"
    with tarfile.open(bundle, "w:gz") as t:
        t.add(REPO_ROOT / "src", arcname="src", filter=lambda i: None if "__pycache__" in i.name else i)
        t.add(REPO_ROOT / "train" / "formatter", arcname="train/formatter")
        for i, arg in enumerate(train_args[:-1]):
            if arg in FILE_ARGS:
                local = Path(train_args[i + 1])
                name = f"data/{arg.lstrip('-')}-{local.name}"
                t.add(local, arcname=name)
                remote_args[i + 1] = f"{REMOTE_ROOT}/{name}"
    remote_args += ["--output-dir", f"{REMOTE_ROOT}/out"]
    return bundle, remote_args


def main() -> None:
    """セッションを作り、学習し、結果を持ち帰り、セッションを止め、MLXへ変換する。"""
    parser = argparse.ArgumentParser(description="Colabで整形用LLMを学習して手元へ持ち帰る")
    parser.add_argument("--name", required=True, help="実験名（models/formatter/<実験名>/ に保存）")
    parser.add_argument("--gpu", default="L4", choices=["T4", "L4", "G4", "A100", "H100"])
    parser.add_argument("--colab-config", help="Colab CLIのセッション状態のファイル（担当ごとに分ける）")
    parser.add_argument("--timeout-hours", type=float, default=3.0, help="学習の実行の上限時間")
    parser.add_argument("--skip-convert", action="store_true", help="MLXへの変換を行わない")
    parser.add_argument("train_args", nargs=argparse.REMAINDER, help="`--`の後ろに train.py の引数")
    args = parser.parse_args()
    train_args = args.train_args[1:] if args.train_args[:1] == ["--"] else args.train_args
    if "--output-dir" in train_args:
        sys.exit("--output-dir はこのスクリプトが決めるため渡さないでください")

    dest = MODELS_ROOT / args.name
    if dest.exists():
        sys.exit(f"保存先が既にあります（上書きしません）: {dest}")
    session = f"formatter-{args.name}"

    with tempfile.TemporaryDirectory() as tmp_dir:
        tmp = Path(tmp_dir)
        bundle, remote_args = bundle_sources(train_args, tmp)
        script = tmp / "remote.py"
        script.write_text(REMOTE_SCRIPT)
        colab(args.colab_config, "new", "-s", session, "--gpu", args.gpu)
        try:
            colab(args.colab_config, "upload", "-s", session, str(bundle), REMOTE_BUNDLE)
            colab(args.colab_config, "exec", "-s", session, "-f", str(script),
                  "--timeout", str(args.timeout_hours * 3600),
                  "--env", f"FORMATTER_ROOT={REMOTE_ROOT}", "--env", f"FORMATTER_BUNDLE={REMOTE_BUNDLE}", "--env", f"PIP_PACKAGES={PIP_PACKAGES}", "--env", f"TRAIN_ARGS={json.dumps(remote_args)}")
            result = tmp / "result.tar"
            colab(args.colab_config, "download", "-s", session, f"{REMOTE_ROOT}/result.tar", str(result))
        finally:
            colab(args.colab_config, "stop", "-s", session)
        dest.mkdir(parents=True)
        with tarfile.open(result) as t:
            t.extractall(dest, filter="data")

    print(f"学習後の重みを保存しました: {dest / 'hf'}")
    if not args.skip_convert:
        subprocess.run([sys.executable, str(REPO_ROOT / "train/formatter/convert_to_mlx.py"), str(dest / "hf"),
                        str(dest / "mlx-4bit")], check=True)


if __name__ == "__main__":
    main()

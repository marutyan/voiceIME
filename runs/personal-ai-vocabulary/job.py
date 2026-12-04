"""michiruで、承認した1本の整形学習を空きGPUに割り当てる。"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import fcntl
import os
from pathlib import Path
import signal
import subprocess
import sys
import time
from xml.etree import ElementTree

# キューで待つ時間と、GPUを使う時間の上限。待機中はGPUを割り当てない。
QUEUE_TIMEOUT = 12 * 60 * 60
TRAIN_TIMEOUT = 2 * 60 * 60


def train_command(root: Path, output: Path) -> list[str]:
    """同じ学習データと設定で再実行できるコマンドを組み立てる。"""
    dataset = root / "dataset"
    command = [
        str(root / ".venv/bin/python"), str(root / "code/train/formatter/train.py"),
        "--model", str(root / "model/qwen3.5-0.8b"), "--use-model-loader",
        "--train", str(dataset / "train.jsonl"), "--val", str(dataset / "val.jsonl"),
        "--glossary", str(dataset / "glossary.jsonl"),
        "--input-passes", "multiasr", "--allow-partial-asr",
        "--asr-noise-prob", "0.9", "--sim-qwen-prob", "0.9", "--user-punct-prob", "0.5",
        "--max-glossary", "48", "--glossary-drop-prob", "0.15", "--max-distractors", "4",
        "--method", "full", "--seed", "0", "--epochs", "2", "--batch-size", "2", "--grad-accum", "8",
        "--learning-rate", "1e-5", "--max-length", "1024", "--eval-steps", "25",
        "--gradient-checkpointing", "--disable-cudnn-sdp", "--dataloader-workers", "0",
        "--output-dir", str(output),
    ]
    for split in ("train", "val"):
        for argument, filename in (("asr-run-nohint", "first_pass"), ("asr-run-combined", "combined_text"),
                                   ("asr-run-qwen", "qwen_hypothesis"), ("glossary-run", "glossary")):
            command.extend([f"--{split}-{argument}", str(dataset / f"{split}-{filename}.jsonl")])
    return command


def environment(root: Path, cuda: str = "") -> dict[str, str]:
    """作業ファイルとキャッシュを指定ディレクトリ内に限定する。"""
    return {
        **os.environ, "PYTHONDONTWRITEBYTECODE": "1", "PYTHONPATH": str(root / "code/src"),
        "TMPDIR": str(root / "tmp"), "XDG_CACHE_HOME": str(root / "cache/xdg"),
        "HF_HOME": str(root / "cache/hf"), "HF_HUB_OFFLINE": "1", "TRANSFORMERS_OFFLINE": "1",
        "TRITON_CACHE_DIR": str(root / "cache/triton"), "CUDA_CACHE_PATH": str(root / "cache/cuda"),
        "CUDA_VISIBLE_DEVICES": cuda, "WANDB_MODE": "disabled", "TOKENIZERS_PARALLELISM": "false",
    }


def snapshot(index: int) -> tuple[str, dict[int, int | None]]:
    """GPUのUUIDと、実際に載っている全プロセスの所有者を照会する。"""
    result = subprocess.run(
        ["nvidia-smi", "-i", str(index), "-q", "-x"], check=True, capture_output=True, text=True, timeout=8,
    )
    card = ElementTree.fromstring(result.stdout).find("gpu")
    if card is None or not card.findtext("uuid") or card.find("processes") is None:
        raise RuntimeError(f"GPU {index}の使用者を照会できません")
    owners = {}
    for process in card.findall("./processes/process_info"):
        pid = int(process.findtext("pid") or "0")
        try:
            owners[pid] = Path("/proc").joinpath(str(pid)).stat().st_uid
        except FileNotFoundError:
            # プロセスが終了した場合は、次の照会まで使用中と扱う。
            owners[pid] = None
    return card.findtext("uuid"), owners


def stop(proc: subprocess.Popen) -> None:
    """起動した学習とその子プロセスだけを終了する。"""
    if proc.poll() is not None:
        return
    try:
        os.killpg(proc.pid, signal.SIGTERM)
    except ProcessLookupError:
        return
    try:
        proc.wait(timeout=15)
    except subprocess.TimeoutExpired:
        os.killpg(proc.pid, signal.SIGKILL)
        proc.wait()


def train_on_free_gpu(root: Path, indices: tuple[int, ...]) -> int:
    """空きを再確認して1枚で学習する。他の所有者が現れたら停止し、順番待ちに戻る。"""
    queue_deadline = time.monotonic() + QUEUE_TIMEOUT
    remaining = TRAIN_TIMEOUT
    while time.monotonic() < queue_deadline and remaining > 0:
        for index in indices:
            with (root / "queue" / f"gpu-{index}.lock").open("a") as lock:
                try:
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    continue
                uuid, owners = snapshot(index)
                if owners:
                    continue
                # ログの準備後、学習を開始する直前にもう一度空きを確認する。
                attempt = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%f")
                with (root / "logs" / f"train-{attempt}.log").open("x") as log:
                    current_uuid, current_owners = snapshot(index)
                    if current_uuid != uuid or current_owners:
                        continue
                    started = time.monotonic()
                    print(f"学習開始 GPU={index} UUID={uuid} attempt={attempt}", flush=True)
                    proc = subprocess.Popen(
                        train_command(root, root / "outputs" / attempt), cwd=root,
                        env=environment(root, uuid), stdout=log, stderr=subprocess.STDOUT, start_new_session=True,
                    )
                    try:
                        while proc.poll() is None:
                            _, live_owners = snapshot(index)
                            if any(uid != os.getuid() for uid in live_owners.values()):
                                print(f"GPU {index}を他の所有者が使用したため、自分の学習を停止して待機に戻る", flush=True)
                                break
                            if time.monotonic() - started >= remaining:
                                print("GPU使用時間の上限に達しました", file=sys.stderr, flush=True)
                                return 124
                            time.sleep(2)
                        if proc.poll() is not None:
                            return proc.returncode
                    finally:
                        stop(proc)
                        remaining -= time.monotonic() - started
        time.sleep(15)
    print("学習を完走できるGPUを待機時間内に確保できませんでした", file=sys.stderr)
    return 124


def main() -> None:
    """準備確認または明示的に投入されたキュー処理を実行する。"""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("check", "run"))
    parser.add_argument("root", type=Path)
    parser.add_argument("--gpu", type=int, choices=range(4), help="指定したGPUだけが空くのを待つ")
    args = parser.parse_args()
    root = args.root.resolve()
    command = train_command(root, root / "outputs" / "unused")
    if args.action == "check":
        for path in [command[0], command[1], str(root / "model/qwen3.5-0.8b/config.json")]:
            if not Path(path).is_file():
                raise FileNotFoundError(path)
        subprocess.run([command[0], str(Path(__file__).with_name("preflight.py")), *command[1:]],
                       cwd=root, env=environment(root), check=True)
        return
    os.umask(0o077)
    indices = (args.gpu,) if args.gpu is not None else (3, 2, 1, 0)
    with (root / "queue" / "experiment.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        raise SystemExit(train_on_free_gpu(root, indices))


if __name__ == "__main__":
    main()

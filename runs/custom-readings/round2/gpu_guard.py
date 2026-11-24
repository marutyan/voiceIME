"""キューから割り当てられたGPUに別プロセスが入った場合、自分の実行だけを停止する。"""
from __future__ import annotations

import os
import signal
import subprocess
import sys
import time
from pathlib import Path

# 専用の終了コード。既存の中間ファイルを使ってキューから再開できる。
SHARED_GPU = 75


def process_identity(pid: int) -> tuple[int, int] | None:
    """終了済みPIDと再利用されたPIDを区別するため、親と起動時刻を読む。"""
    try:
        fields = Path(f"/proc/{pid}/stat").read_text().rsplit(")",1)[1].split()
        return int(fields[1]), int(fields[19])
    except (OSError, IndexError, ValueError):
        return None


def descendant(pid: int, root: int) -> bool:
    """別セッションに分かれた教師のworkerも、親をたどって同じジョブと判定する。"""
    while pid is not None and pid > 1:
        if pid == root:
            return True
        identity = process_identity(pid)
        pid = identity[0] if identity is not None else None
    return False


def active_on_gpu(device: str, uuid: str) -> set[int]:
    """割り当てられたUUID上の計算プロセスだけを取得する。"""
    result = subprocess.run(
        ["nvidia-smi","-i",device,"--query-compute-apps=gpu_uuid,pid","--format=csv,noheader,nounits"],
        check=True, capture_output=True, text=True,
    )
    return {int(values[1].strip()) for line in result.stdout.splitlines()
            if (values := line.split(","))[0].strip() == uuid and len(values) == 2}


def stop_own(child: subprocess.Popen) -> None:
    """別の利用者やキューデーモンを残したまま、自分の子を停止・回収する。"""
    children = {
        pid: identity[1] for entry in Path("/proc").iterdir()
        if entry.name.isdecimal() and (pid := int(entry.name)) != child.pid
        and descendant(pid,child.pid) and (identity := process_identity(pid)) is not None
    }

    def signal_children(signum: int) -> None:
        """開始時刻が同じ子だけにシグナルを送る。"""
        for pid,started in children.items():
            if (identity := process_identity(pid)) is not None and identity[1] == started:
                try:
                    os.kill(pid,signum)
                except ProcessLookupError:
                    pass

    signal_children(signal.SIGTERM)
    try:
        os.killpg(child.pid,signal.SIGTERM)
        child.wait(timeout=35)
    except ProcessLookupError:
        child.wait()
    except subprocess.TimeoutExpired:
        try:
            os.killpg(child.pid,signal.SIGKILL)
        except ProcessLookupError:
            pass
        child.wait()
    signal_children(signal.SIGKILL)


def main() -> int:
    """キュー指定を使って起動し、他の計算プロセスの存在を定期確認する。"""
    device, uuid, script, stage = sys.argv[1:]
    if device not in {"1","2","3"}:
        raise ValueError("キューからGPU1〜3を割り当ててください")
    if active_on_gpu(device,uuid):
        return SHARED_GPU
    child = subprocess.Popen(
        ["bash",script,stage], start_new_session=True,
        env={**os.environ,"VOICEIME_CUSTOM_GUARDED":"1"},
    )

    def interrupted(signum, _):
        """キューから受け取った停止を自分のジョブ群まで届ける。"""
        raise SystemExit(128 + signum)

    signal.signal(signal.SIGTERM,interrupted)
    signal.signal(signal.SIGINT,interrupted)
    try:
        while child.poll() is None:
            others = {pid for pid in active_on_gpu(device,uuid) if not descendant(pid,child.pid)}
            if others:
                print(f"別ジョブのGPU使用を検知したため自分の処理を停止: {sorted(others)}",flush=True)
                return SHARED_GPU
            time.sleep(15)
        return child.returncode
    finally:
        if child.poll() is None:
            stop_own(child)


if __name__ == "__main__":
    sys.exit(main())

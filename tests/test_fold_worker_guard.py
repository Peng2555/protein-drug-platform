"""折叠进程只能有一份，NPU 全忙时要能认出来。"""

from __future__ import annotations

import os
import subprocess
import sys
from types import SimpleNamespace

from app.core.config import ROOT
from worker.fold_singleton import ensure_single_fold_worker
from worker.tasks.fold import (
    fold_already_running,
    npu_is_busy,
    release_fold_job_lock,
    try_lock_fold_job,
)


def test_npu_busy_is_the_remote_lock_failure() -> None:
    assert npu_is_busy("远程退出码: 75\n本地目录: /tmp/job")
    assert npu_is_busy("8 张 NPU 都在忙，请稍后重试")
    assert not npu_is_busy("远程退出码: 1")
    assert not npu_is_busy("远程退出码: 76")
    assert not npu_is_busy(None)


def test_already_running_is_not_a_fold_failure() -> None:
    assert fold_already_running("远程退出码: 76\n任务已在运行: job-1")
    assert fold_already_running("任务已在运行: job-1")
    assert not fold_already_running("远程退出码: 75")
    assert not fold_already_running(None)


def test_second_delivery_does_not_take_the_job_lock(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr("worker.tasks.fold.ROOT", tmp_path)
    first = try_lock_fold_job("4b7ca45b-a700-4f25-b17e-012e7bdbc065")
    assert first is not None
    assert try_lock_fold_job("4b7ca45b-a700-4f25-b17e-012e7bdbc065") is None
    release_fold_job_lock(first)
    second = try_lock_fold_job("4b7ca45b-a700-4f25-b17e-012e7bdbc065")
    assert second is not None
    release_fold_job_lock(second)


def test_other_workers_do_not_take_the_fold_lock(tmp_path) -> None:
    lock = tmp_path / "celery-fold.lock"
    ensure_single_fold_worker(sender=SimpleNamespace(hostname="gpu0@test"), lock_path=lock)
    assert not lock.exists()


def test_second_fold_worker_exits(tmp_path) -> None:
    lock = tmp_path / "celery-fold.lock"
    ensure_single_fold_worker(sender=SimpleNamespace(hostname="fold@test"), lock_path=lock)
    script = """
import sys
from pathlib import Path
from types import SimpleNamespace
from worker.fold_singleton import ensure_single_fold_worker
try:
    ensure_single_fold_worker(
        sender=SimpleNamespace(hostname="fold@test"),
        lock_path=Path(sys.argv[1]),
    )
except SystemExit as exc:
    print(exc)
    raise
"""
    env = os.environ.copy()
    env["PYTHONPATH"] = str(ROOT) + os.pathsep + env.get("PYTHONPATH", "")
    proc = subprocess.run(
        [sys.executable, "-c", script, str(lock)],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode != 0
    assert "拒绝再启动" in proc.stdout + proc.stderr

"""同一台机器只保留一个折叠进程。"""

from __future__ import annotations

import os
from pathlib import Path

from app.core.config import ROOT, settings

_fold_worker_lock_fd: int | None = None


def _fold_worker_requested(sender) -> bool:
    hostname = str(getattr(sender, "hostname", "") or "")
    if hostname.startswith("fold@"):
        return True
    app = getattr(sender, "app", None)
    queues = getattr(getattr(app, "amqp", None), "queues", None)
    if queues is None:
        return False
    try:
        names = {str(name) for name in queues.keys()}
    except TypeError:
        return False
    return settings.celery_fold_queue in names


def ensure_single_fold_worker(sender=None, lock_path: Path | None = None, **kwargs) -> None:
    """第二份折叠进程直接退出，避免两套并发去抢 8 张 NPU。"""
    if not _fold_worker_requested(sender):
        return
    path = Path(lock_path) if lock_path is not None else ROOT / "logs" / "celery-fold.lock"
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_CREAT | os.O_RDWR, 0o644)
    try:
        import fcntl

        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        os.close(fd)
        raise SystemExit(f"折叠进程已在运行，拒绝再启动一个（{path}）")
    os.ftruncate(fd, 0)
    os.write(fd, f"{os.getpid()}\n".encode())
    global _fold_worker_lock_fd
    _fold_worker_lock_fd = fd
    pid_file = path.with_name("celery-fold.pid")
    pid_file.write_text(f"{os.getpid()}\n", encoding="utf-8")

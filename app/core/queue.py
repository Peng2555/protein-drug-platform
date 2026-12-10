"""GPU / fold / batch queue helpers with interactive-first routing."""

from __future__ import annotations

from celery.canvas import Signature

from app.core.config import settings


def gpu_queue_name() -> str:
    return settings.celery_gpu_queue


def gpu_batch_queue_name() -> str:
    return settings.celery_gpu_batch_queue


def fold_queue_name() -> str:
    return settings.celery_fold_queue


def fold_batch_queue_name() -> str:
    return settings.celery_fold_batch_queue


def cpu_queue_name() -> str:
    return settings.celery_cpu_queue


def dispatch_to_gpu(task: Signature, job_id: str, *, batch: bool = False):
    """Send task to GPU fast queue (interactive) or GPU batch queue (slow lane)."""
    target = gpu_batch_queue_name() if batch else gpu_queue_name()
    return task.apply_async(args=[job_id], queue=target)


def dispatch_to_fold(task: Signature, job_id: str, *, batch: bool = False):
    """Boltz2 远程折叠队列：单任务走快通道 fold，批量走慢通道 fold_batch。"""
    target = fold_batch_queue_name() if batch else fold_queue_name()
    return task.apply_async(args=[job_id], queue=target)


def dispatch_fold_compute(task: Signature, job_id: str, *, batch: bool = False):
    """疏水/CIC 等：开启远程 NPU 时进 fold(_batch) 队列，否则走 gpu(_batch)。"""
    if settings.boltz_npu_remote:
        return dispatch_to_fold(task, job_id, batch=batch)
    return dispatch_to_gpu(task, job_id, batch=batch)


def dispatch_to_cpu(task: Signature, job_id: str):
    """PyRosetta / ANARCI 等 CPU 作业。"""
    return task.apply_async(args=[job_id], queue=cpu_queue_name())


def dispatch_with_lane(fn, task: Signature, job_id: str, *, batch: bool = False):
    """Call a dispatch helper with batch lane, gracefully falling back for legacy 2-arg stubs."""
    if not batch:
        return fn(task, job_id)
    try:
        return fn(task, job_id, batch=True)
    except TypeError:
        return fn(task, job_id)

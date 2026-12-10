"""Unified Celery task dispatch, cancel/revoke, retry, and zombie reclaim helpers."""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Any

from celery.result import AsyncResult
from fastapi import HTTPException
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.core.celery import celery_app
from app.core.config import settings
from app.core.engines import (
    AFFINITY_REDESIGN_ENGINE,
    CIC_PROFILE_ENGINE,
    DESIGN_ENGINE,
    DEVELOPABILITY_ENGINE,
    FOLD_ENGINES,
    GROMACS_MD_ENGINE,
    HYDRO_REDESIGN_ENGINE,
    MASKING_PEPTIDE_ENGINE,
    MATURATION_ENGINE,
    RAS_DOCKING_ENGINE,
    ROSETTA_EVAL_ENGINE,
    SMALL_MOLECULE_DOCKING_ENGINE,
    TM_DISULFIDE_ENGINE,
    TNP_PROFILE_ENGINE,
)
from app.core.models import Job, JobStatus
from app.core.queue import dispatch_fold_compute, dispatch_to_cpu, dispatch_to_fold, dispatch_to_gpu

logger = logging.getLogger("boltzfold.job_control")

ENGINE_TASK_NAME: dict[str, str] = {
    "boltz2": "worker.tasks.run_fold_job",
    "esmfold2": "worker.tasks.run_fold_job",
    GROMACS_MD_ENGINE: "worker.tasks.run_md_job",
    MATURATION_ENGINE: "worker.tasks.run_maturation_job",
    RAS_DOCKING_ENGINE: "worker.tasks.run_ras_docking_job",
    SMALL_MOLECULE_DOCKING_ENGINE: "worker.tasks.run_small_molecule_docking_job",
    DEVELOPABILITY_ENGINE: "worker.tasks.run_developability_job",
    DESIGN_ENGINE: "worker.tasks.run_design_job",
    ROSETTA_EVAL_ENGINE: "worker.tasks.run_rosetta_eval_job",
    AFFINITY_REDESIGN_ENGINE: "worker.tasks.run_affinity_redesign_job",
    MASKING_PEPTIDE_ENGINE: "worker.tasks.run_masking_peptide_job",
    HYDRO_REDESIGN_ENGINE: "worker.tasks.run_hydro_redesign_job",
    CIC_PROFILE_ENGINE: "worker.tasks.run_cic_profile_job",
    TNP_PROFILE_ENGINE: "worker.tasks.run_tnp_profile_job",
    TM_DISULFIDE_ENGINE: "worker.tasks.run_tm_disulfide_job",
}

ENGINE_LABELS: dict[str, str] = {
    "boltz2": "结构预测 · Boltz2",
    "esmfold2": "结构预测 · ESMFold2",
    GROMACS_MD_ENGINE: "分子动力学",
    MATURATION_ENGINE: "亲和力成熟",
    RAS_DOCKING_ENGINE: "RAS 对接",
    SMALL_MOLECULE_DOCKING_ENGINE: "小分子对接",
    DEVELOPABILITY_ENGINE: "序列改造",
    DESIGN_ENGINE: "序列设计",
    ROSETTA_EVAL_ENGINE: "Rosetta 评价",
    AFFINITY_REDESIGN_ENGINE: "亲和力改造",
    MASKING_PEPTIDE_ENGINE: "多肽遮蔽",
    HYDRO_REDESIGN_ENGINE: "疏水性改造",
    CIC_PROFILE_ENGINE: "CIC 表面斑",
    TNP_PROFILE_ENGINE: "TNP 画像",
    TM_DISULFIDE_ENGINE: "额外二硫键",
}


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def engine_label(engine: str) -> str:
    return ENGINE_LABELS.get(engine, engine)


def known_engines() -> list[str]:
    return sorted(ENGINE_TASK_NAME.keys())


def _import_task(task_name: str):
    from worker import tasks as worker_tasks

    attr = task_name.rsplit(".", 1)[-1]
    return getattr(worker_tasks, attr)


def dispatch_by_engine(job: Job) -> AsyncResult:
    """Send (or re-send) a job to the correct Celery queue (fast vs batch lane) based on engine."""
    engine = job.engine
    is_batch = bool(job.batch_id)
    if engine in FOLD_ENGINES:
        from worker.tasks import run_fold_job

        if engine != "esmfold2" and settings.boltz_npu_remote:
            return dispatch_to_fold(run_fold_job, job.id, batch=is_batch)
        return dispatch_to_gpu(run_fold_job, job.id, batch=is_batch)

    if engine == TM_DISULFIDE_ENGINE:
        from worker.tasks import run_tm_disulfide_job

        return dispatch_to_cpu(run_tm_disulfide_job, job.id)

    if engine in (HYDRO_REDESIGN_ENGINE, CIC_PROFILE_ENGINE):
        task = _import_task(ENGINE_TASK_NAME[engine])
        return dispatch_fold_compute(task, job.id, batch=is_batch)

    task_name = ENGINE_TASK_NAME.get(engine)
    if not task_name:
        raise HTTPException(400, f"不支持的引擎: {engine}")
    task = _import_task(task_name)
    return dispatch_to_gpu(task, job.id, batch=is_batch)


def revoke_celery_task(task_id: str | None, *, terminate: bool = True) -> bool:
    if not task_id:
        return False
    try:
        celery_app.control.revoke(task_id, terminate=terminate, signal="SIGTERM")
        return True
    except Exception as exc:
        logger.warning("Failed to revoke celery task %s: %s", task_id, exc)
        return False


def cancel_job(db: Session, job: Job, *, reason: str | None = None) -> Job:
    if job.status not in (JobStatus.queued.value, JobStatus.running.value):
        raise HTTPException(409, f"Cannot cancel job in status {job.status}")
    revoke_celery_task(job.celery_task_id, terminate=True)
    job.status = JobStatus.cancelled.value
    job.finished_at = utcnow()
    if reason:
        job.error_message = (reason[:8000]) if reason else job.error_message
    db.flush()
    return job


def requeue_job(db: Session, job: Job) -> Job:
    """Re-dispatch a queued/failed/cancelled job. Running jobs must be cancelled first."""
    if job.status == JobStatus.running.value:
        raise HTTPException(409, "运行中的任务请先取消，再重新入队")
    if job.status not in (
        JobStatus.queued.value,
        JobStatus.failed.value,
        JobStatus.cancelled.value,
    ):
        raise HTTPException(409, f"Cannot requeue job in status {job.status}")

    if job.celery_task_id and job.status == JobStatus.queued.value:
        revoke_celery_task(job.celery_task_id, terminate=False)

    job.status = JobStatus.queued.value
    job.stage = "queued"
    job.error_message = None
    job.finished_at = None
    job.started_at = None
    job.runtime_seconds = None
    async_result = dispatch_by_engine(job)
    job.celery_task_id = async_result.id
    db.flush()
    return job


def retry_job(db: Session, job: Job) -> Job:
    """Retry a failed or cancelled job (same as requeue after validating terminal state)."""
    if job.status not in (JobStatus.failed.value, JobStatus.cancelled.value):
        raise HTTPException(409, f"仅失败或已取消的任务可重试（当前: {job.status}）")
    return requeue_job(db, job)


def _inspect_task_ids() -> set[str]:
    """Best-effort collection of Celery task IDs known to live workers."""
    known: set[str] = set()
    try:
        insp = celery_app.control.inspect(timeout=1.0)
        if insp is None:
            return known
        for bucket in (insp.active() or {}, insp.reserved() or {}, insp.scheduled() or {}):
            for _worker, items in (bucket or {}).items():
                for item in items or []:
                    if isinstance(item, dict):
                        req = item.get("request") if "request" in item else item
                        if isinstance(req, dict):
                            tid = req.get("id") or item.get("id")
                        else:
                            tid = item.get("id")
                        if tid:
                            known.add(str(tid))
    except Exception as exc:
        logger.warning("Celery inspect failed: %s", exc)
    return known


def find_zombie_jobs(
    db: Session,
    *,
    running_stale_minutes: int | None = None,
) -> list[Job]:
    """Detect running/queued jobs whose Celery workers no longer hold the task."""
    stale_min = running_stale_minutes
    if stale_min is None:
        stale_min = int(settings.zombie_running_stale_minutes)
    cutoff = utcnow() - timedelta(minutes=max(5, stale_min))
    active_ids = _inspect_task_ids()

    candidates = db.scalars(
        select(Job).where(
            Job.status.in_([JobStatus.running.value, JobStatus.queued.value])
        )
    ).all()

    zombies: list[Job] = []
    for job in candidates:
        if not job.celery_task_id:
            # Never dispatched / lost task id — treat queued older than cutoff as zombie
            stamp = job.started_at or job.created_at
            if stamp and _aware(stamp) < cutoff:
                zombies.append(job)
            continue
        if job.celery_task_id in active_ids:
            continue
        stamp = job.started_at or job.created_at
        if stamp is None or _aware(stamp) >= cutoff:
            # Give newly submitted jobs a grace window; inspect may be incomplete
            if job.status == JobStatus.queued.value and active_ids:
                # Task not in workers and not brand new → likely lost from broker
                if _aware(stamp) < utcnow() - timedelta(minutes=5):
                    zombies.append(job)
            continue
        zombies.append(job)
    return zombies


def _aware(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def reclaim_zombie_jobs(
    db: Session,
    *,
    action: str = "fail",
    running_stale_minutes: int | None = None,
) -> list[dict[str, Any]]:
    """Mark zombie jobs failed or requeue them. Returns summary rows."""
    if action not in ("fail", "requeue"):
        raise HTTPException(400, "action 只能是 fail 或 requeue")
    zombies = find_zombie_jobs(db, running_stale_minutes=running_stale_minutes)
    results: list[dict[str, Any]] = []
    for job in zombies:
        before = job.status
        if action == "requeue":
            if job.status == JobStatus.running.value:
                job.status = JobStatus.failed.value
                job.error_message = "僵尸任务回收：原 Worker 已丢失，准备重新入队"
                job.finished_at = utcnow()
            requeue_job(db, job)
            after = job.status
        else:
            revoke_celery_task(job.celery_task_id, terminate=True)
            job.status = JobStatus.failed.value
            job.error_message = "僵尸任务回收：Worker 丢失或任务超时未完成"
            job.finished_at = utcnow()
            after = job.status
        results.append(
            {
                "job_id": job.id,
                "engine": job.engine,
                "name": job.name,
                "before": before,
                "after": after,
            }
        )
    db.flush()
    return results


def _pool_for_engine(engine: str) -> tuple[str, set[str]]:
    """Return (pool_name, engines_sharing_this_pool) matching active worker routing."""
    if engine == TM_DISULFIDE_ENGINE:
        return "cpu", {TM_DISULFIDE_ENGINE}
    fold_pool_engines = {"boltz2", HYDRO_REDESIGN_ENGINE, CIC_PROFILE_ENGINE}
    if settings.boltz_npu_remote and engine in fold_pool_engines:
        return "fold", fold_pool_engines
    all_engines = set(ENGINE_TASK_NAME.keys())
    if settings.boltz_npu_remote:
        gpu_engines = all_engines - fold_pool_engines - {TM_DISULFIDE_ENGINE}
    else:
        gpu_engines = all_engines - {TM_DISULFIDE_ENGINE}
    return "gpu", gpu_engines


def compute_job_queue_position(db: Session, job: Job) -> dict[str, Any]:
    """Compute fair queue position considering fast (single) vs batch (slow) lanes."""
    pool_name, pool_engines = _pool_for_engine(job.engine)
    is_batch = bool(job.batch_id) and pool_name in ("fold", "gpu")
    lane = "batch" if is_batch else "fast"
    if pool_name == "fold":
        queue_name = settings.celery_fold_batch_queue if is_batch else settings.celery_fold_queue
    elif pool_name == "gpu":
        queue_name = settings.celery_gpu_batch_queue if is_batch else settings.celery_gpu_queue
    else:
        queue_name = settings.celery_cpu_queue

    running_in_pool = int(
        db.scalar(
            select(func.count())
            .select_from(Job)
            .where(
                Job.engine.in_(pool_engines),
                Job.status == JobStatus.running.value,
            )
        )
        or 0
    )

    if job.status != JobStatus.queued.value:
        return {
            "job_id": job.id,
            "status": job.status,
            "pool": pool_name,
            "lane": lane,
            "queue": queue_name,
            "position": None,
            "ahead": 0,
            "ahead_fast": 0,
            "running_in_pool": running_in_pool,
        }

    earlier_cond = or_(
        Job.created_at < job.created_at,
        (Job.created_at == job.created_at) & (Job.id < job.id),
    )

    if not is_batch:
        ahead_fast = int(
            db.scalar(
                select(func.count())
                .select_from(Job)
                .where(
                    Job.engine.in_(pool_engines),
                    Job.status == JobStatus.queued.value,
                    Job.batch_id.is_(None),
                    earlier_cond,
                )
            )
            or 0
        )
        ahead = ahead_fast
    else:
        ahead_fast = int(
            db.scalar(
                select(func.count())
                .select_from(Job)
                .where(
                    Job.engine.in_(pool_engines),
                    Job.status == JobStatus.queued.value,
                    Job.batch_id.is_(None),
                )
            )
            or 0
        )
        ahead_batch = int(
            db.scalar(
                select(func.count())
                .select_from(Job)
                .where(
                    Job.engine.in_(pool_engines),
                    Job.status == JobStatus.queued.value,
                    Job.batch_id.is_not(None),
                    earlier_cond,
                )
            )
            or 0
        )
        ahead = ahead_fast + ahead_batch

    return {
        "job_id": job.id,
        "status": job.status,
        "pool": pool_name,
        "lane": lane,
        "queue": queue_name,
        "position": ahead + 1,
        "ahead": ahead,
        "ahead_fast": ahead_fast,
        "running_in_pool": running_in_pool,
    }


def inspect_workers() -> dict[str, Any]:
    """Return Celery worker ping/stats/active summary for admin overview."""
    payload: dict[str, Any] = {
        "online": [],
        "ping": {},
        "active_counts": {},
        "stats": {},
        "error": None,
    }
    try:
        insp = celery_app.control.inspect(timeout=1.5)
        if insp is None:
            payload["error"] = "无法连接 Celery inspect"
            return payload
        ping = insp.ping() or {}
        stats = insp.stats() or {}
        active = insp.active() or {}
        payload["ping"] = ping
        payload["stats"] = {
            name: {
                "pool": (info or {}).get("pool", {}).get("implementation"),
                "max-concurrency": (info or {}).get("pool", {}).get("max-concurrency"),
                "total": (info or {}).get("total", {}),
            }
            for name, info in stats.items()
        }
        payload["active_counts"] = {name: len(items or []) for name, items in active.items()}
        payload["online"] = sorted(ping.keys())
    except Exception as exc:
        payload["error"] = str(exc)
    return payload

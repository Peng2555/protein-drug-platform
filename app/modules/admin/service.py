"""Admin overview, job governance, and usage statistics."""

from __future__ import annotations

import logging
import shutil
import subprocess
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.database import engine
from app.core.job_control import (
    ENGINE_LABELS,
    engine_label,
    find_zombie_jobs,
    inspect_workers,
    known_engines,
)
from app.core.models import Job, JobStatus, PlatformAuditLog, User
from app.core.redis_client import get_queue_depths, get_redis_client
from app.core.security_checks import collect_disk_status, is_secret_key_weak
from app.schemas.admin import (
    AdminDiskOut,
    AdminGpuOut,
    AdminJobOut,
    AdminOverviewOut,
    AdminUserStatsOut,
)

logger = logging.getLogger("boltzfold.admin")


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def probe_database() -> str:
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        return "ok"
    except Exception as exc:
        return f"error: {exc}"


def probe_redis() -> tuple[str, dict[str, int], int]:
    try:
        r = get_redis_client()
        r.ping()
        queues, total = get_queue_depths(r)
        return "ok", queues, total
    except Exception as exc:
        return f"error: {exc}", {}, 0


def collect_gpu_stats() -> list[AdminGpuOut]:
    if not shutil.which("nvidia-smi"):
        return []
    try:
        out = subprocess.check_output(
            [
                "nvidia-smi",
                "--query-gpu=index,name,utilization.gpu,memory.used,memory.total",
                "--format=csv,noheader,nounits",
            ],
            text=True,
            timeout=3,
            stderr=subprocess.DEVNULL,
        )
    except Exception as exc:
        logger.warning("nvidia-smi failed: %s", exc)
        return []

    gpus: list[AdminGpuOut] = []
    for line in out.splitlines():
        parts = [p.strip() for p in line.split(",")]
        if len(parts) < 5:
            continue
        try:
            gpus.append(
                AdminGpuOut(
                    index=int(parts[0]),
                    name=parts[1] or None,
                    utilization_gpu=int(float(parts[2])),
                    memory_used_mb=int(float(parts[3])),
                    memory_total_mb=int(float(parts[4])),
                )
            )
        except ValueError:
            continue
    return gpus


def build_overview(db: Session) -> AdminOverviewOut:
    db_status = probe_database()
    redis_status, queues, queue_depth = probe_redis()
    workers = inspect_workers()
    disks = [AdminDiskOut(**item) for item in collect_disk_status()]
    gpus = collect_gpu_stats()

    status_rows = db.execute(
        select(Job.status, func.count()).group_by(Job.status)
    ).all()
    job_status_counts = {str(status): int(count) for status, count in status_rows}
    running_jobs = job_status_counts.get(JobStatus.running.value, 0)
    queued_jobs = job_status_counts.get(JobStatus.queued.value, 0)

    since = _utcnow() - timedelta(hours=24)
    failed_24h = db.scalar(
        select(func.count())
        .select_from(Job)
        .where(Job.status == JobStatus.failed.value, Job.finished_at >= since)
    ) or 0

    warnings: list[str] = []
    if is_secret_key_weak():
        warnings.append("SECRET_KEY 仍偏弱或为默认值")
    for disk in disks:
        if disk.level in ("warn", "critical"):
            warnings.append(
                f"磁盘 {disk.name}({disk.path}) 已用 {disk.used_percent}%（剩余 {disk.free_gb} GB）"
            )
    if redis_status != "ok":
        warnings.append(f"Redis 异常: {redis_status}")
    if db_status != "ok":
        warnings.append(f"数据库异常: {db_status}")
    if workers.get("error"):
        warnings.append(f"Celery inspect: {workers['error']}")
    elif not workers.get("online"):
        warnings.append("当前没有在线 Celery Worker")

    overall = "ok"
    if db_status != "ok" or redis_status != "ok":
        overall = "degraded"
    elif any(d.level == "critical" for d in disks):
        overall = "degraded"
    elif warnings:
        overall = "warn"

    return AdminOverviewOut(
        status=overall,
        database=db_status,
        redis=redis_status,
        queues=queues,
        queue_depth=queue_depth,
        running_jobs=running_jobs,
        queued_jobs=queued_jobs,
        failed_jobs_24h=int(failed_24h),
        job_status_counts=job_status_counts,
        gpu_workers_configured=settings.celery_gpu_count,
        workers=workers,
        gpus=gpus,
        disks=disks,
        engines=[{"id": eng, "label": ENGINE_LABELS.get(eng, eng)} for eng in known_engines()],
        warnings=warnings,
    )


def job_to_admin_out(job: Job, username: str | None = None) -> AdminJobOut:
    return AdminJobOut(
        id=job.id,
        name=job.name,
        engine=job.engine,
        engine_label=engine_label(job.engine),
        status=job.status,
        stage=job.stage,
        user_id=job.user_id,
        owner_username=username,
        batch_id=job.batch_id,
        celery_task_id=job.celery_task_id,
        error_message=job.error_message,
        runtime_seconds=job.runtime_seconds,
        created_at=job.created_at,
        started_at=job.started_at,
        finished_at=job.finished_at,
    )


def list_admin_jobs(
    db: Session,
    *,
    status: str | None = None,
    engine: str | None = None,
    username: str | None = None,
    q: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> tuple[list[AdminJobOut], int]:
    query = select(Job)
    count_q = select(func.count()).select_from(Job)
    if status:
        query = query.where(Job.status == status)
        count_q = count_q.where(Job.status == status)
    if engine:
        query = query.where(Job.engine == engine)
        count_q = count_q.where(Job.engine == engine)
    if username:
        user_ids = db.scalars(select(User.id).where(User.username.ilike(f"%{username}%"))).all()
        query = query.where(Job.user_id.in_(user_ids or ["__none__"]))
        count_q = count_q.where(Job.user_id.in_(user_ids or ["__none__"]))
    if q:
        like = f"%{q.strip()}%"
        query = query.where((Job.name.ilike(like)) | (Job.id.ilike(like)) | (Job.error_message.ilike(like)))
        count_q = count_q.where((Job.name.ilike(like)) | (Job.id.ilike(like)) | (Job.error_message.ilike(like)))

    total = int(db.scalar(count_q) or 0)
    rows = db.scalars(query.order_by(Job.created_at.desc()).limit(limit).offset(offset)).all()
    names = {
        uid: uname
        for uid, uname in db.execute(
            select(User.id, User.username).where(User.id.in_({r.user_id for r in rows} or {"__none__"}))
        ).all()
    }
    return [job_to_admin_out(row, names.get(row.user_id)) for row in rows], total


def list_zombie_admin_jobs(db: Session) -> list[AdminJobOut]:
    zombies = find_zombie_jobs(db)
    names = {
        uid: uname
        for uid, uname in db.execute(
            select(User.id, User.username).where(User.id.in_({z.user_id for z in zombies} or {"__none__"}))
        ).all()
    }
    return [job_to_admin_out(z, names.get(z.user_id)) for z in zombies]


def effective_queue_cap(user: User) -> int | None:
    if user.max_queued_jobs is not None:
        return int(user.max_queued_jobs)
    return int(settings.max_jobs_per_user_queued)


def list_user_stats(db: Session) -> list[AdminUserStatsOut]:
    users = db.scalars(select(User).order_by(User.created_at.asc())).all()
    counts = db.execute(
        select(Job.user_id, Job.status, func.count()).group_by(Job.user_id, Job.status)
    ).all()
    by_user: dict[str, dict[str, int]] = {}
    for user_id, status, count in counts:
        bucket = by_user.setdefault(str(user_id), {})
        bucket[str(status)] = int(count)
        bucket["total"] = bucket.get("total", 0) + int(count)

    items: list[AdminUserStatsOut] = []
    for user in users:
        c = by_user.get(user.id, {})
        items.append(
            AdminUserStatsOut(
                id=user.id,
                username=user.username,
                email=user.email,
                is_admin=bool(user.is_admin),
                account_status=user.account_status or ("active" if user.is_active else "pending"),
                max_queued_jobs=user.max_queued_jobs,
                effective_queue_cap=effective_queue_cap(user),
                last_login_at=user.last_login_at,
                created_at=user.created_at,
                job_total=c.get("total", 0),
                job_running=c.get(JobStatus.running.value, 0),
                job_queued=c.get(JobStatus.queued.value, 0),
                job_failed=c.get(JobStatus.failed.value, 0),
                job_done=c.get(JobStatus.done.value, 0),
            )
        )
    return items


def list_audit_logs(
    db: Session,
    *,
    action: str | None = None,
    actor: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> tuple[list[PlatformAuditLog], int]:
    query = select(PlatformAuditLog)
    count_q = select(func.count()).select_from(PlatformAuditLog)
    if action:
        query = query.where(PlatformAuditLog.action == action)
        count_q = count_q.where(PlatformAuditLog.action == action)
    if actor:
        query = query.where(PlatformAuditLog.actor_username.ilike(f"%{actor}%"))
        count_q = count_q.where(PlatformAuditLog.actor_username.ilike(f"%{actor}%"))
    total = int(db.scalar(count_q) or 0)
    rows = db.scalars(
        query.order_by(PlatformAuditLog.created_at.desc()).limit(limit).offset(offset)
    ).all()
    return list(rows), total

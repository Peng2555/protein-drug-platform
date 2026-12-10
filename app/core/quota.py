"""Unified per-user job quota enforcement across all 13 compute modules."""

from __future__ import annotations

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.models import Job, JobStatus, User

_ACTIVE_STATUSES = (JobStatus.queued.value, JobStatus.running.value)


def effective_single_job_cap(db: Session, user_id: str) -> int:
    """Return effective single-job active cap for user (0 = unlimited)."""
    user = db.get(User, user_id)
    if user is not None and user.max_queued_jobs is not None:
        return int(user.max_queued_jobs)
    return int(settings.max_jobs_per_user_queued)


def effective_batch_job_cap(db: Session, user_id: str) -> int:
    """Return effective batch-job active cap for user (0 = unlimited)."""
    user = db.get(User, user_id)
    # Explicit per-user override of 0 exempts VIP/admin-approved accounts from batch cap too
    if user is not None and user.max_queued_jobs == 0:
        return 0
    return int(settings.max_batch_jobs_per_user_queued)


def enforce_user_job_quota(
    db: Session,
    user_id: str,
    *,
    incoming: int = 1,
    is_batch: bool = False,
) -> None:
    """Enforce cross-engine active job quota before queueing new work.

    - Single jobs (is_batch=False): counts all active non-batch jobs across every engine.
    - Batch jobs (is_batch=True): counts all active batch jobs across every engine.
    """
    incoming = max(1, int(incoming))
    if is_batch:
        cap = effective_batch_job_cap(db, user_id)
        if cap <= 0:
            return
        pending = int(
            db.scalar(
                select(func.count())
                .select_from(Job)
                .where(
                    Job.user_id == user_id,
                    Job.batch_id.is_not(None),
                    Job.status.in_(_ACTIVE_STATUSES),
                )
            )
            or 0
        )
        if pending + incoming > cap:
            raise HTTPException(
                429,
                f"批量任务配额超限：当前有 {pending} 条批量任务排队/运行中，本次提交 {incoming} 条将超过上限 {cap}，请等待部分完成后再提交",
            )
        return

    cap = effective_single_job_cap(db, user_id)
    if cap <= 0:
        return
    pending = int(
        db.scalar(
            select(func.count())
            .select_from(Job)
            .where(
                Job.user_id == user_id,
                Job.batch_id.is_(None),
                Job.status.in_(_ACTIVE_STATUSES),
            )
        )
        or 0
    )
    if pending + incoming > cap:
        raise HTTPException(
            429,
            f"您当前有 {pending} 个排队/运行中任务，已达到个人上限 {cap}，请等待部分完成后再提交",
        )

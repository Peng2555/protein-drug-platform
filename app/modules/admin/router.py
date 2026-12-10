"""Admin platform API routes."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy.orm import Session

from app.core.audit import write_audit
from app.core.config import settings
from app.core.database import get_db
from app.core.dependencies import require_admin
from app.core.job_control import cancel_job, reclaim_zombie_jobs, requeue_job, retry_job
from app.core.models import Job, User
from app.modules.admin.service import (
    build_overview,
    job_to_admin_out,
    list_admin_jobs,
    list_audit_logs,
    list_user_stats,
    list_zombie_admin_jobs,
)
from app.schemas.admin import (
    AdminAuditListOut,
    AdminAuditOut,
    AdminJobListOut,
    AdminJobOut,
    AdminOverviewOut,
    AdminReclaimBody,
    AdminReclaimOut,
    AdminUserStatsListOut,
)

router = APIRouter(prefix="/api/admin", tags=["admin"])


@router.get("/overview", response_model=AdminOverviewOut)
def admin_overview(
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
):
    return build_overview(db)


@router.get("/jobs", response_model=AdminJobListOut)
def admin_list_jobs(
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
    status_filter: str | None = Query(default=None, alias="status"),
    engine: str | None = Query(default=None),
    username: str | None = Query(default=None),
    q: str | None = Query(default=None),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
):
    items, total = list_admin_jobs(
        db,
        status=status_filter,
        engine=engine,
        username=username,
        q=q,
        limit=limit,
        offset=offset,
    )
    return AdminJobListOut(items=items, total=total)


@router.get("/jobs/zombies", response_model=AdminJobListOut)
def admin_list_zombies(
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
):
    items = list_zombie_admin_jobs(db)
    return AdminJobListOut(items=items, total=len(items))


@router.post("/jobs/{job_id}/cancel", response_model=AdminJobOut)
def admin_cancel_job(
    job_id: str,
    request: Request,
    db: Session = Depends(get_db),
    actor: User = Depends(require_admin),
):
    job = db.get(Job, job_id)
    if not job:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "任务不存在")
    cancel_job(db, job, reason="管理员强制取消")
    write_audit(
        db,
        actor=actor,
        action="job.cancel",
        target_type="job",
        target_id=job.id,
        detail={"engine": job.engine, "name": job.name, "status": job.status},
        request=request,
    )
    db.commit()
    db.refresh(job)
    return job_to_admin_out(job)


@router.post("/jobs/{job_id}/retry", response_model=AdminJobOut)
def admin_retry_job(
    job_id: str,
    request: Request,
    db: Session = Depends(get_db),
    actor: User = Depends(require_admin),
):
    job = db.get(Job, job_id)
    if not job:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "任务不存在")
    retry_job(db, job)
    write_audit(
        db,
        actor=actor,
        action="job.retry",
        target_type="job",
        target_id=job.id,
        detail={"engine": job.engine, "name": job.name, "celery_task_id": job.celery_task_id},
        request=request,
    )
    db.commit()
    db.refresh(job)
    return job_to_admin_out(job)


@router.post("/jobs/{job_id}/requeue", response_model=AdminJobOut)
def admin_requeue_job(
    job_id: str,
    request: Request,
    db: Session = Depends(get_db),
    actor: User = Depends(require_admin),
):
    job = db.get(Job, job_id)
    if not job:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "任务不存在")
    requeue_job(db, job)
    write_audit(
        db,
        actor=actor,
        action="job.requeue",
        target_type="job",
        target_id=job.id,
        detail={"engine": job.engine, "name": job.name, "celery_task_id": job.celery_task_id},
        request=request,
    )
    db.commit()
    db.refresh(job)
    return job_to_admin_out(job)


@router.post("/jobs/reclaim-zombies", response_model=AdminReclaimOut)
def admin_reclaim_zombies(
    body: AdminReclaimBody,
    request: Request,
    db: Session = Depends(get_db),
    actor: User = Depends(require_admin),
):
    items = reclaim_zombie_jobs(
        db,
        action=body.action,
        running_stale_minutes=body.running_stale_minutes,
    )
    write_audit(
        db,
        actor=actor,
        action="job.reclaim_zombies",
        target_type="job",
        target_id=None,
        detail={"action": body.action, "count": len(items), "items": items[:50]},
        request=request,
    )
    db.commit()
    return AdminReclaimOut(count=len(items), items=items)


@router.get("/users", response_model=AdminUserStatsListOut)
def admin_user_stats(
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
):
    items = list_user_stats(db)
    return AdminUserStatsListOut(
        items=items,
        total=len(items),
        global_queue_cap=int(settings.max_jobs_per_user_queued),
    )


@router.get("/audit-logs", response_model=AdminAuditListOut)
def admin_audit_logs(
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
    action: str | None = Query(default=None),
    actor: str | None = Query(default=None),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
):
    rows, total = list_audit_logs(db, action=action, actor=actor, limit=limit, offset=offset)
    return AdminAuditListOut(
        items=[AdminAuditOut.model_validate(row) for row in rows],
        total=total,
    )

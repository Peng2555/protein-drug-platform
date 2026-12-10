"""Admin platform management schemas."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field


class AdminJobOut(BaseModel):
    id: str
    name: str | None = None
    engine: str
    engine_label: str = ""
    status: str
    stage: str | None = None
    user_id: str
    owner_username: str | None = None
    batch_id: str | None = None
    celery_task_id: str | None = None
    error_message: str | None = None
    runtime_seconds: float | None = None
    created_at: datetime
    started_at: datetime | None = None
    finished_at: datetime | None = None

    model_config = {"from_attributes": True}


class AdminJobListOut(BaseModel):
    items: list[AdminJobOut]
    total: int


class AdminReclaimBody(BaseModel):
    action: str = Field(default="fail", description="fail 或 requeue")
    running_stale_minutes: int | None = Field(default=None, ge=5, le=24 * 60)


class AdminReclaimOut(BaseModel):
    count: int
    items: list[dict[str, Any]]


class AdminDiskOut(BaseModel):
    name: str
    path: str
    total_gb: float
    used_gb: float
    free_gb: float
    used_percent: float
    level: str


class AdminGpuOut(BaseModel):
    index: int
    name: str | None = None
    utilization_gpu: int | None = None
    memory_used_mb: int | None = None
    memory_total_mb: int | None = None


class AdminOverviewOut(BaseModel):
    status: str
    database: str
    redis: str
    queues: dict[str, int]
    queue_depth: int
    running_jobs: int
    queued_jobs: int
    failed_jobs_24h: int
    job_status_counts: dict[str, int]
    gpu_workers_configured: int
    workers: dict[str, Any]
    gpus: list[AdminGpuOut]
    disks: list[AdminDiskOut]
    engines: list[dict[str, str]]
    warnings: list[str] = Field(default_factory=list)


class AdminUserStatsOut(BaseModel):
    id: str
    username: str
    email: str | None = None
    is_admin: bool = False
    account_status: str = "active"
    max_queued_jobs: int | None = None
    effective_queue_cap: int | None = None
    last_login_at: datetime | None = None
    created_at: datetime
    job_total: int = 0
    job_running: int = 0
    job_queued: int = 0
    job_failed: int = 0
    job_done: int = 0


class AdminUserStatsListOut(BaseModel):
    items: list[AdminUserStatsOut]
    total: int
    global_queue_cap: int


class AdminAuditOut(BaseModel):
    id: str
    actor_user_id: str | None = None
    actor_username: str
    action: str
    target_type: str
    target_id: str | None = None
    detail_json: dict[str, Any] | None = None
    ip_address: str | None = None
    request_id: str | None = None
    created_at: datetime

    model_config = {"from_attributes": True}


class AdminAuditListOut(BaseModel):
    items: list[AdminAuditOut]
    total: int

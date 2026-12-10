"""Celery application."""

from __future__ import annotations

from celery import Celery

from app.core.config import settings

celery_app = Celery(
    "boltzfold",
    broker=settings.redis_url,
    backend=settings.redis_url,
    include=["worker.tasks"],
)

_FOLD_LIMITS = {
    "soft_time_limit": settings.celery_soft_time_limit_fold,
    "time_limit": settings.celery_time_limit_fold,
}
_GPU_LIMITS = {
    "soft_time_limit": settings.celery_soft_time_limit_gpu,
    "time_limit": settings.celery_time_limit_gpu,
}
_CPU_LIMITS = {
    "soft_time_limit": settings.celery_soft_time_limit_cpu,
    "time_limit": settings.celery_time_limit_cpu,
}

celery_app.conf.update(
    task_serializer="json",
    accept_content=["json"],
    result_serializer="json",
    timezone="UTC",
    enable_utc=True,
    task_track_started=True,
    worker_prefetch_multiplier=1,
    task_acks_late=True,
    # 子进程被 SIGTERM 杀掉时不要确认消息，让任务回到队列，避免数据库一直停在运行中。
    task_reject_on_worker_lost=True,
    # 长于这个时间仍未确认的消息，Redis 会交给另一个 worker。必须盖住一次结构预测。
    broker_transport_options={
        "visibility_timeout": settings.celery_visibility_timeout,
    },
    broker_connection_retry_on_startup=True,
    task_routes={
        "worker.tasks.run_fold_job": {"queue": settings.celery_gpu_queue},
        "worker.tasks.run_md_job": {"queue": settings.celery_gpu_queue},
        "worker.tasks.run_tm_disulfide_job": {"queue": settings.celery_cpu_queue},
    },
    task_annotations={
        "worker.tasks.run_fold_job": _FOLD_LIMITS,
        "worker.tasks.run_md_job": _GPU_LIMITS,
        "worker.tasks.run_maturation_job": _GPU_LIMITS,
        "worker.tasks.run_ras_docking_job": _GPU_LIMITS,
        "worker.tasks.run_small_molecule_docking_job": _GPU_LIMITS,
        "worker.tasks.run_developability_job": _GPU_LIMITS,
        "worker.tasks.run_design_job": _GPU_LIMITS,
        "worker.tasks.run_rosetta_eval_job": _GPU_LIMITS,
        "worker.tasks.run_affinity_redesign_job": _GPU_LIMITS,
        "worker.tasks.run_masking_peptide_job": _GPU_LIMITS,
        "worker.tasks.run_hydro_redesign_job": _FOLD_LIMITS,
        "worker.tasks.run_cic_profile_job": _FOLD_LIMITS,
        "worker.tasks.run_tnp_profile_job": _GPU_LIMITS,
        "worker.tasks.run_tm_disulfide_job": _CPU_LIMITS,
    },
    task_default_queue=settings.celery_gpu_queue,
)

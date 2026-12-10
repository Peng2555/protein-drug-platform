"""Shared Redis connection pool and queue inspection helpers."""

from __future__ import annotations

import sys
import threading
from typing import Any

from app.core.config import settings

_LOCK = threading.Lock()
_POOL: Any = None
_POOL_URL: str | None = None
_POOL_REDIS_MOD_ID: int | None = None


def get_redis_client():
    """Return a pooled Redis client (gracefully compatible with monkeypatched test stubs)."""
    global _POOL, _POOL_URL, _POOL_REDIS_MOD_ID

    import redis  # local import so tests monkeypatching sys.modules["redis"] still work

    mod_id = id(redis)
    url = settings.redis_url

    # Test stubs often provide only SimpleNamespace(from_url=...) without ConnectionPool.
    if not hasattr(redis, "ConnectionPool") or not hasattr(redis, "Redis"):
        return redis.from_url(url)

    with _LOCK:
        if _POOL is None or _POOL_URL != url or _POOL_REDIS_MOD_ID != mod_id:
            if _POOL is not None:
                try:
                    _POOL.disconnect()
                except Exception:
                    pass
            _POOL = redis.ConnectionPool.from_url(
                url,
                max_connections=32,
                socket_connect_timeout=2,
                socket_timeout=3,
                health_check_interval=30,
                retry_on_timeout=False,
            )
            _POOL_URL = url
            _POOL_REDIS_MOD_ID = mod_id
        pool = _POOL

    return redis.Redis(connection_pool=pool)


def close_redis_client() -> None:
    """Close the shared Redis connection pool on application shutdown."""
    global _POOL, _POOL_URL, _POOL_REDIS_MOD_ID
    with _LOCK:
        if _POOL is not None:
            try:
                _POOL.disconnect()
            except Exception:
                pass
        _POOL = None
        _POOL_URL = None
        _POOL_REDIS_MOD_ID = None


def get_queue_depths(client=None) -> tuple[dict[str, int], int]:
    """Return per-queue lengths (fast + batch lanes) and combined queue depth."""
    r = client or get_redis_client()
    queues = {
        settings.celery_gpu_queue: int(r.llen(settings.celery_gpu_queue) or 0),
        settings.celery_gpu_batch_queue: int(r.llen(settings.celery_gpu_batch_queue) or 0),
        settings.celery_fold_queue: int(r.llen(settings.celery_fold_queue) or 0),
        settings.celery_fold_batch_queue: int(r.llen(settings.celery_fold_batch_queue) or 0),
        settings.celery_cpu_queue: int(r.llen(settings.celery_cpu_queue) or 0),
    }
    total = sum(queues.values())
    if total == 0:
        legacy = int(r.llen("celery") or 0)
        if legacy > 0:
            queues["celery"] = legacy
            total = legacy
    return queues, total


def is_redis_module_patched() -> bool:
    mod = sys.modules.get("redis")
    return mod is not None and not hasattr(mod, "ConnectionPool")

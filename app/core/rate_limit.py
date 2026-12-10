"""Lightweight rate limiting backed by Redis with thread-safe in-memory fallback."""

from __future__ import annotations

import logging
import threading
import time
from collections import deque

from fastapi import HTTPException, Request, status

from app.core.redis_client import get_redis_client, is_redis_module_patched

logger = logging.getLogger("boltzfold.rate_limit")

_MEM_LOCK = threading.Lock()
_MEM_BUCKETS: dict[str, deque[float]] = {}


def client_ip_from_request(request: Request) -> str:
    """Extract caller IP, honoring X-Forwarded-For when behind a reverse proxy."""
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        first = forwarded.split(",", 1)[0].strip()
        if first:
            return first
    real_ip = request.headers.get("x-real-ip")
    if real_ip and real_ip.strip():
        return real_ip.strip()
    if request.client and request.client.host:
        return request.client.host
    return "unknown"


def _check_memory(key: str, *, limit: int, window_seconds: int) -> tuple[bool, int]:
    now = time.monotonic()
    cutoff = now - window_seconds
    with _MEM_LOCK:
        bucket = _MEM_BUCKETS.setdefault(key, deque())
        while bucket and bucket[0] <= cutoff:
            bucket.popleft()
        if len(bucket) >= limit:
            retry_after = max(1, int(window_seconds - (now - bucket[0])))
            return False, retry_after
        bucket.append(now)
        # Opportunistic cleanup when map grows large
        if len(_MEM_BUCKETS) > 4096:
            stale = [k for k, dq in _MEM_BUCKETS.items() if not dq or dq[-1] <= cutoff]
            for k in stale:
                _MEM_BUCKETS.pop(k, None)
        return True, 0


def _check_redis(key: str, *, limit: int, window_seconds: int) -> tuple[bool, int] | None:
    if is_redis_module_patched():
        return None
    try:
        r = get_redis_client()
        redis_key = f"boltzfold:rl:{key}"
        count = int(r.incr(redis_key))
        if count == 1:
            r.expire(redis_key, window_seconds)
        if count > limit:
            ttl = int(r.ttl(redis_key) or window_seconds)
            return False, max(1, ttl)
        return True, 0
    except Exception:
        return None


def enforce_rate_limit(
    key: str,
    *,
    limit: int,
    window_seconds: int,
    detail: str = "请求过于频繁，请稍后再试",
) -> None:
    """Raise HTTP 429 if the key exceeds limit within window_seconds."""
    if limit <= 0 or window_seconds <= 0:
        return

    res = _check_redis(key, limit=limit, window_seconds=window_seconds)
    if res is None:
        res = _check_memory(key, limit=limit, window_seconds=window_seconds)
    allowed, retry_after = res
    if not allowed:
        logger.warning("rate limit exceeded key=%s retry_after=%ss", key, retry_after)
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=detail,
            headers={"Retry-After": str(retry_after)},
        )


def reset_memory_rate_limits() -> None:
    """Clear in-memory buckets (used in tests)."""
    with _MEM_LOCK:
        _MEM_BUCKETS.clear()

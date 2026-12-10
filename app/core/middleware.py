"""Pure ASGI middleware for request correlation, structured access logging, and security headers."""

from __future__ import annotations

import logging
import re
import time
import uuid

from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.core.logging import request_id_ctx

logger = logging.getLogger("boltzfold.http")

_SAFE_REQUEST_ID_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
_SLOW_REQUEST_MS = 2000.0


def _header_value(scope: Scope, target: bytes) -> str | None:
    for key, value in scope.get("headers", ()):
        if key.lower() == target:
            try:
                return value.decode("latin-1")
            except UnicodeDecodeError:
                return None
    return None


def _client_ip(scope: Scope) -> str:
    xff = _header_value(scope, b"x-forwarded-for")
    if xff:
        first = xff.split(",", 1)[0].strip()
        if first:
            return first
    client = scope.get("client")
    if client and client[0]:
        return str(client[0])
    return "-"


class RequestContextMiddleware:
    """Assign X-Request-ID and emit structured access logs for /api/* requests."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        incoming = (_header_value(scope, b"x-request-id") or "").strip()
        req_id = incoming if _SAFE_REQUEST_ID_RE.match(incoming) else uuid.uuid4().hex[:12]
        token = request_id_ctx.set(req_id)
        scope.setdefault("state", {})["request_id"] = req_id

        method = scope.get("method", "GET")
        path = scope.get("path", "")
        started = time.perf_counter()
        status_code = 500

        async def send_wrapper(message: Message) -> None:
            nonlocal status_code
            if message["type"] == "http.response.start":
                status_code = int(message.get("status", 200))
                headers = list(message.get("headers", ()))
                headers = [(k, v) for k, v in headers if k.lower() != b"x-request-id"]
                headers.append((b"x-request-id", req_id.encode("ascii")))
                message["headers"] = headers
            await send(message)

        try:
            await self.app(scope, receive, send_wrapper)
        finally:
            elapsed_ms = (time.perf_counter() - started) * 1000.0
            if path.startswith("/api/"):
                is_health_ok = path.startswith("/api/health") and status_code < 400
                if status_code >= 500:
                    logger.error(
                        "%s %s -> %d (%.1fms) ip=%s",
                        method,
                        path,
                        status_code,
                        elapsed_ms,
                        _client_ip(scope),
                    )
                elif elapsed_ms >= _SLOW_REQUEST_MS:
                    logger.warning(
                        "SLOW %s %s -> %d (%.1fms) ip=%s",
                        method,
                        path,
                        status_code,
                        elapsed_ms,
                        _client_ip(scope),
                    )
                elif status_code >= 400:
                    logger.info(
                        "%s %s -> %d (%.1fms) ip=%s",
                        method,
                        path,
                        status_code,
                        elapsed_ms,
                        _client_ip(scope),
                    )
                elif not is_health_ok:
                    logger.info(
                        "%s %s -> %d (%.1fms) ip=%s",
                        method,
                        path,
                        status_code,
                        elapsed_ms,
                        _client_ip(scope),
                    )
            request_id_ctx.reset(token)


class SecurityHeadersMiddleware:
    """Append defensive HTTP headers to all HTTP responses."""

    _HEADERS = (
        (b"x-content-type-options", b"nosniff"),
        # SAMEORIGIN preserves the built-in /legacy iframe route on the same host
        (b"x-frame-options", b"SAMEORIGIN"),
        (b"referrer-policy", b"strict-origin-when-cross-origin"),
        (b"permissions-policy", b"camera=(), microphone=(), geolocation=()"),
    )

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        async def send_wrapper(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = list(message.get("headers", ()))
                existing = {k.lower() for k, _ in headers}
                for key, value in self._HEADERS:
                    if key not in existing:
                        headers.append((key, value))
                message["headers"] = headers
            await send(message)

        await self.app(scope, receive, send_wrapper)

"""Platform audit log helpers."""

from __future__ import annotations

from typing import Any

from fastapi import Request
from sqlalchemy.orm import Session

from app.core.logging import request_id_ctx
from app.core.models import PlatformAuditLog, User
from app.core.rate_limit import client_ip_from_request


def write_audit(
    db: Session,
    *,
    actor: User | None,
    action: str,
    target_type: str = "",
    target_id: str | None = None,
    detail: dict[str, Any] | None = None,
    request: Request | None = None,
) -> PlatformAuditLog:
    ip = None
    req_id = request_id_ctx.get("-")
    if request is not None:
        ip = client_ip_from_request(request)
        req_id = str(getattr(request.state, "request_id", None) or req_id)
    row = PlatformAuditLog(
        actor_user_id=actor.id if actor else None,
        actor_username=(actor.username if actor else "system"),
        action=action,
        target_type=target_type,
        target_id=target_id,
        detail_json=detail,
        ip_address=ip,
        request_id=None if req_id in (None, "-", "") else str(req_id),
    )
    db.add(row)
    db.flush()
    return row

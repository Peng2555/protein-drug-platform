"""Startup security checks and host disk telemetry."""

from __future__ import annotations

import logging
import os
import shutil
from pathlib import Path
from typing import Any

from app.core.config import ROOT, settings

logger = logging.getLogger("boltzfold.security")

_WEAK_SECRETS = frozenset(
    {
        "",
        "change-me",
        "change-me-to-a-long-random-string",
        "dev-secret-change-in-production",
        "secret",
    }
)


def is_secret_key_weak(secret: str | None = None) -> bool:
    value = (settings.secret_key if secret is None else secret).strip()
    return value in _WEAK_SECRETS or len(value) < 32


def collect_disk_status() -> list[dict[str, Any]]:
    """Inspect disk usage for root filesystem and workspace/run data volume."""
    candidates: list[tuple[str, Path]] = [("root", Path("/"))]
    run_path = (ROOT / "run").resolve() if (ROOT / "run").exists() else ROOT.resolve()
    candidates.append(("data", run_path))

    seen_dev: set[int] = set()
    items: list[dict[str, Any]] = []
    for label, path in candidates:
        try:
            st = os.stat(path)
            if st.st_dev in seen_dev:
                continue
            seen_dev.add(st.st_dev)
            usage = shutil.disk_usage(path)
            used_pct = round((usage.used / usage.total) * 100.0, 1) if usage.total else 0.0
            if used_pct >= settings.disk_critical_percent:
                level = "critical"
            elif used_pct >= settings.disk_warn_percent:
                level = "warn"
            else:
                level = "ok"
            items.append(
                {
                    "name": label,
                    "path": str(path),
                    "total_gb": round(usage.total / (1024**3), 1),
                    "used_gb": round(usage.used / (1024**3), 1),
                    "free_gb": round(usage.free / (1024**3), 1),
                    "used_percent": used_pct,
                    "level": level,
                }
            )
        except OSError:
            continue
    return items


def run_startup_security_checks() -> list[str]:
    """Emit actionable startup warnings for weak secrets, default passwords, or disk pressure."""
    warnings: list[str] = []
    if is_secret_key_weak():
        msg = "SECRET_KEY 仍是默认值或长度不足 32 位，请尽快更新 .env 中的 SECRET_KEY"
        logger.warning(msg)
        warnings.append(msg)

    if settings.admin_password in ("", "admin123", "admin"):
        msg = "ADMIN_PASSWORD 配置为默认弱口令（仅首次建库生效，建议从 .env 中移除或修改）"
        logger.warning(msg)
        warnings.append(msg)

    for disk in collect_disk_status():
        if disk["level"] == "critical":
            msg = (
                f"磁盘空间严重告警 [{disk['name']}={disk['path']}]: "
                f"已用 {disk['used_percent']}%（剩余 {disk['free_gb']} GB）"
            )
            logger.error(msg)
            warnings.append(msg)
        elif disk["level"] == "warn":
            msg = (
                f"磁盘空间预警 [{disk['name']}={disk['path']}]: "
                f"已用 {disk['used_percent']}%（剩余 {disk['free_gb']} GB）"
            )
            logger.warning(msg)
            warnings.append(msg)

    return warnings

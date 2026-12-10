"""Structured logging configuration and per-request correlation context."""

from __future__ import annotations

import json
import logging
import sys
from contextvars import ContextVar
from datetime import datetime, timezone
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any

from app.core.config import ROOT, settings

request_id_ctx: ContextVar[str] = ContextVar("request_id", default="-")

_CONFIGURED_SERVICES: set[str] = set()


class RequestIdFilter(logging.Filter):
    """Attach the active request_id to every log record."""

    def filter(self, record: logging.LogRecord) -> bool:
        if not hasattr(record, "request_id"):
            record.request_id = request_id_ctx.get("-")
        return True


class JsonLogFormatter(logging.Formatter):
    """Compact JSON formatter for machine-parseable logs."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "ts": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "logger": record.name,
            "request_id": getattr(record, "request_id", request_id_ctx.get("-")),
            "message": record.getMessage(),
        }
        if record.exc_info:
            payload["exc"] = self.formatException(record.exc_info)
        return json.dumps(payload, ensure_ascii=False)


def _build_formatter() -> logging.Formatter:
    if settings.log_json:
        return JsonLogFormatter()
    return logging.Formatter(
        fmt="%(asctime)s %(levelname)-7s [%(name)s] [req=%(request_id)s] %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )


def configure_logging(
    service_name: str = "api",
    *,
    log_file: Path | None = None,
    enable_file_handler: bool = True,
) -> logging.Logger:
    """Configure root logging idempotently with optional rotating file output."""
    if service_name in _CONFIGURED_SERVICES:
        return logging.getLogger(f"boltzfold.{service_name}")

    level_name = str(settings.log_level or "INFO").upper()
    level = getattr(logging, level_name, logging.INFO)

    root_logger = logging.getLogger()
    root_logger.setLevel(level)

    req_filter = RequestIdFilter()
    formatter = _build_formatter()

    if not any(getattr(h, "_boltzfold_stream", False) for h in root_logger.handlers):
        stream_handler = logging.StreamHandler(sys.stdout)
        stream_handler.setLevel(level)
        stream_handler.setFormatter(formatter)
        stream_handler.addFilter(req_filter)
        stream_handler._boltzfold_stream = True  # type: ignore[attr-defined]
        root_logger.addHandler(stream_handler)

    if enable_file_handler:
        target = log_file or (ROOT / "logs" / f"{service_name}-app.log")
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            marker = f"file:{target.resolve()}"
            if not any(getattr(h, "_boltzfold_marker", None) == marker for h in root_logger.handlers):
                file_handler = RotatingFileHandler(
                    str(target),
                    maxBytes=max(1024 * 1024, int(settings.log_max_bytes)),
                    backupCount=max(1, int(settings.log_backup_count)),
                    encoding="utf-8",
                )
                file_handler.setLevel(level)
                file_handler.setFormatter(formatter)
                file_handler.addFilter(req_filter)
                file_handler._boltzfold_marker = marker  # type: ignore[attr-defined]
                root_logger.addHandler(file_handler)
        except OSError:
            # Never block startup if log path is read-only (e.g. restricted test env)
            pass

    # Avoid noisy duplicate access logs from third-party loggers
    logging.getLogger("urllib3").setLevel(logging.WARNING)
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("passlib").setLevel(logging.WARNING)

    _CONFIGURED_SERVICES.add(service_name)
    return logging.getLogger(f"boltzfold.{service_name}")

"""Centralized FastAPI exception handlers preserving frontend compatibility."""

from __future__ import annotations

import logging

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy.exc import SQLAlchemyError
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.core.logging import request_id_ctx

logger = logging.getLogger("boltzfold.errors")


def _request_id(request: Request) -> str:
    return str(getattr(request.state, "request_id", None) or request_id_ctx.get("-"))


def _format_validation_detail(exc: RequestValidationError) -> str:
    parts: list[str] = []
    for err in exc.errors()[:5]:
        loc = ".".join(str(x) for x in err.get("loc", ()) if x != "body")
        msg = str(err.get("msg") or "invalid value")
        parts.append(f"{loc}: {msg}" if loc else msg)
    return "请求参数校验失败: " + "; ".join(parts) if parts else "请求参数校验失败"


def register_exception_handlers(app: FastAPI) -> None:
    """Register unified exception handlers without leaking internal tracebacks."""

    @app.exception_handler(StarletteHTTPException)
    async def _http_exception_handler(request: Request, exc: StarletteHTTPException):
        req_id = _request_id(request)
        headers = dict(exc.headers or {})
        headers["X-Request-ID"] = req_id
        payload: dict[str, object] = {"detail": exc.detail, "request_id": req_id}
        if exc.status_code >= 500:
            logger.error(
                "HTTP %d on %s %s: %s",
                exc.status_code,
                request.method,
                request.url.path,
                exc.detail,
            )
        return JSONResponse(status_code=exc.status_code, content=payload, headers=headers)

    @app.exception_handler(RequestValidationError)
    async def _validation_exception_handler(request: Request, exc: RequestValidationError):
        req_id = _request_id(request)
        detail = _format_validation_detail(exc)
        logger.info("Validation error on %s %s: %s", request.method, request.url.path, detail)
        return JSONResponse(
            status_code=422,
            content={
                "detail": detail,
                "errors": exc.errors(),
                "request_id": req_id,
            },
            headers={"X-Request-ID": req_id},
        )

    @app.exception_handler(SQLAlchemyError)
    async def _sqlalchemy_exception_handler(request: Request, exc: SQLAlchemyError):
        req_id = _request_id(request)
        logger.exception("Database error on %s %s", request.method, request.url.path)
        return JSONResponse(
            status_code=500,
            content={
                "detail": f"数据库操作异常，请稍后重试（请求编号: {req_id}）",
                "request_id": req_id,
            },
            headers={"X-Request-ID": req_id},
        )

    @app.exception_handler(Exception)
    async def _unhandled_exception_handler(request: Request, exc: Exception):
        req_id = _request_id(request)
        logger.exception("Unhandled error on %s %s", request.method, request.url.path)
        return JSONResponse(
            status_code=500,
            content={
                "detail": f"服务器内部错误，请联系管理员并提供请求编号: {req_id}",
                "request_id": req_id,
            },
            headers={"X-Request-ID": req_id},
        )

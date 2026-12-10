"""BoltzFold platform API."""

from __future__ import annotations

from contextlib import asynccontextmanager
import logging
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.orm import Session
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.staticfiles import StaticFiles

from app.core.config import settings
from app.core.database import SessionLocal, engine
from app.core.errors import register_exception_handlers
from app.core.logging import configure_logging
from app.core.middleware import RequestContextMiddleware, SecurityHeadersMiddleware
from app.core.migrations import run_migrations
from app.core.models import Job, JobStatus
from app.core.redis_client import close_redis_client, get_queue_depths, get_redis_client
from app.core.security_checks import collect_disk_status, run_startup_security_checks
from app.modules import ROUTERS
from app.schemas import HealthOut

ROOT = Path(__file__).resolve().parents[1]
LEGACY_WEB_DIR = ROOT / "web"
VUE_DIST_DIR = ROOT / "frontend" / "dist"

logger = logging.getLogger("boltzfold.api")


_ASSET_SUFFIXES = (
    ".js",
    ".css",
    ".map",
    ".png",
    ".jpg",
    ".jpeg",
    ".svg",
    ".webp",
    ".ico",
    ".woff",
    ".woff2",
    ".ttf",
)


class SPAStaticFiles(StaticFiles):
    """Serve Vue dist; unknown paths fall back to index.html for client-side routing."""

    async def get_response(self, path: str, scope):
        try:
            response = await super().get_response(path, scope)
        except StarletteHTTPException as exc:
            # 未注册的 API、以及带扩展名的静态文件必须保留 404。
            # 否则旧的页面脚本会拿到首页 HTML，任务页会一直空白。
            clean = path.split("?", 1)[0]
            if clean.lstrip("/").startswith("api/") or clean.endswith(_ASSET_SUFFIXES):
                raise
            if exc.status_code == 404 and clean not in ("", "/"):
                response = await super().get_response("index.html", scope)
            else:
                raise
        media = str(getattr(response, "media_type", "") or "")
        if media.startswith("text/html"):
            response.headers["Cache-Control"] = "no-cache"
        return response


@asynccontextmanager
async def lifespan(_app: FastAPI):
    configure_logging("api")
    run_migrations()
    run_startup_security_checks()
    logger.info("BoltzFold API startup complete")
    try:
        yield
    finally:
        close_redis_client()
        engine.dispose()
        logger.info("BoltzFold API shutdown complete")


app = FastAPI(
    title="蛋白质-药物计算平台",
    version="1.0.0",
    description="Protein–drug computing platform",
    lifespan=lifespan,
)

_cors_origins = settings.cors_origins_list()
if _cors_origins:
    _allow_credentials = "*" not in _cors_origins
    app.add_middleware(
        CORSMiddleware,
        allow_origins=_cors_origins,
        allow_credentials=_allow_credentials,
        allow_methods=["*"],
        allow_headers=["*"],
    )
else:
    app.add_middleware(
        CORSMiddleware,
        allow_origin_regex=r"^https?://.*$",
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

app.add_middleware(SecurityHeadersMiddleware)
app.add_middleware(RequestContextMiddleware)
register_exception_handlers(app)

for router in ROUTERS:
    app.include_router(router)


def _probe_dependencies() -> tuple[str, str, dict[str, int], int | None, int | None]:
    db_status = "ok"
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
    except Exception as exc:
        logger.warning("Database health probe failed: %s", exc)
        db_status = f"error: {exc}"

    redis_status = "ok"
    queues: dict[str, int] = {}
    queue_depth: int | None = None
    try:
        r = get_redis_client()
        r.ping()
        queues, queue_depth = get_queue_depths(r)
    except Exception as exc:
        logger.warning("Redis health probe failed: %s", exc)
        redis_status = f"error: {exc}"

    running_jobs: int | None = None
    if db_status == "ok":
        db: Session = SessionLocal()
        try:
            running_jobs = (
                db.query(Job).filter(Job.status == JobStatus.running.value).count()
            )
        finally:
            db.close()

    return db_status, redis_status, queues, queue_depth, running_jobs


@app.get("/api/health", response_model=HealthOut)
def health():
    db_status, redis_status, _queues, queue_depth, running_jobs = _probe_dependencies()
    overall = "ok" if db_status == "ok" and redis_status == "ok" else "degraded"
    return HealthOut(
        status=overall,
        database=db_status,
        redis=redis_status,
        queue_depth=queue_depth,
        running_jobs=running_jobs,
        gpu_workers=settings.celery_gpu_count,
    )


@app.get("/api/health/live")
def health_live():
    return {"status": "ok"}


@app.get("/api/health/ready")
def health_ready():
    db_status, redis_status, queues, queue_depth, running_jobs = _probe_dependencies()
    disks = collect_disk_status()
    deps_ok = db_status == "ok" and redis_status == "ok"
    disk_critical = any(d["level"] == "critical" for d in disks)
    overall = "ok" if (deps_ok and not disk_critical) else "degraded"
    payload = {
        "status": overall,
        "database": db_status,
        "redis": redis_status,
        "queues": queues,
        "queue_depth": queue_depth,
        "running_jobs": running_jobs,
        "gpu_workers": settings.celery_gpu_count,
        "disks": disks,
    }
    return JSONResponse(status_code=200 if deps_ok else 503, content=payload)


if LEGACY_WEB_DIR.exists():
    app.mount(
        "/legacy-app",
        StaticFiles(directory=str(LEGACY_WEB_DIR), html=True),
        name="legacy-web",
    )

if VUE_DIST_DIR.exists():
    app.mount("/", SPAStaticFiles(directory=str(VUE_DIST_DIR), html=True), name="web")
elif LEGACY_WEB_DIR.exists():
    app.mount("/", StaticFiles(directory=str(LEGACY_WEB_DIR), html=True), name="web")

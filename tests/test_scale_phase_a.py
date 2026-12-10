"""Scale Phase A tests: disk-backed streaming ZIP, process-safe logging, DB composite indexes, scripts."""

from __future__ import annotations

import io
import logging
import zipfile
from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, inspect

from app.common.zip_stream import build_temp_zip_response
from app.core.config import ROOT
from app.core.database import Base
from app.core.logging import ProcessSafeRotatingFileHandler


def test_build_temp_zip_response_streams_and_cleans_up(tmp_path: Path):
    src1 = tmp_path / "model_0.cif"
    src2 = tmp_path / "model_1.cif"
    src1.write_text("data_m0\n", encoding="utf-8")
    src2.write_text("data_m1\n", encoding="utf-8")
    zip_tmp_dir = tmp_path / "zip_tmp"

    app = FastAPI()

    @app.get("/download")
    def download():
        return build_temp_zip_response(
            [(src1, "a/model_0.cif"), (src2, "b/model_1.cif"), (tmp_path / "missing.cif", "x.cif")],
            filename="batch_test.zip",
            temp_dir=zip_tmp_dir,
        )

    @app.get("/empty")
    def empty():
        return build_temp_zip_response(
            [(tmp_path / "missing.cif", "x.cif")],
            filename="empty.zip",
            empty_detail="nothing here",
            temp_dir=zip_tmp_dir,
        )

    client = TestClient(app)
    try:
        res = client.get("/download")
        assert res.status_code == 200
        assert res.headers["content-type"] == "application/zip"
        assert "batch_test.zip" in res.headers["content-disposition"]

        with zipfile.ZipFile(io.BytesIO(res.content), "r") as zf:
            assert sorted(zf.namelist()) == ["a/model_0.cif", "b/model_1.cif"]
            assert zf.read("a/model_0.cif") == b"data_m0\n"
            assert zf.read("b/model_1.cif") == b"data_m1\n"

        # BackgroundTask should remove temporary archive after response completes
        assert list(zip_tmp_dir.glob("*.zip")) == []

        res_empty = client.get("/empty")
        assert res_empty.status_code == 404
        assert res_empty.json()["detail"] == "nothing here"
        assert list(zip_tmp_dir.glob("*.zip")) == []
    finally:
        client.close()


def test_process_safe_rotating_file_handler_writes_and_rotates(tmp_path: Path):
    log_path = tmp_path / "api.log"
    handler = ProcessSafeRotatingFileHandler(
        str(log_path), maxBytes=200, backupCount=2, encoding="utf-8"
    )
    logger = logging.getLogger("boltzfold.test_rotating")
    logger.setLevel(logging.INFO)
    logger.handlers = [handler]
    logger.propagate = False
    try:
        for i in range(25):
            logger.info("line %02d %s", i, "x" * 30)
    finally:
        handler.close()

    assert log_path.is_file()
    assert (tmp_path / "api.log.1").is_file()


def test_scale_index_migration_creates_and_drops_indexes(tmp_path: Path):
    import importlib.util
    from alembic.migration import MigrationContext
    from alembic.operations import Operations

    engine = create_engine(f"sqlite:///{tmp_path / 'idx.db'}")
    Base.metadata.create_all(engine)
    mig_path = ROOT / "alembic" / "versions" / "0007_scale_indexes.py"
    spec = importlib.util.spec_from_file_location("mig_0007", mig_path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    with engine.begin() as conn:
        ctx = MigrationContext.configure(conn)
        with Operations.context(ctx):
            mod.upgrade()

    insp = inspect(engine)
    job_indexes = {idx["name"] for idx in insp.get_indexes("jobs")}
    assert {
        "ix_jobs_user_engine_created",
        "ix_jobs_engine_created",
        "ix_jobs_status_created",
        "ix_jobs_batch_status",
    }.issubset(job_indexes)

    batch_indexes = {idx["name"] for idx in insp.get_indexes("batches")}
    assert "ix_batches_user_type_created" in batch_indexes

    audit_indexes = {idx["name"] for idx in insp.get_indexes("platform_audit_logs")}
    assert {"ix_audit_created_at", "ix_audit_action_created"}.issubset(audit_indexes)

    with engine.begin() as conn:
        ctx = MigrationContext.configure(conn)
        with Operations.context(ctx):
            mod.downgrade()

    insp2 = inspect(engine)
    assert "ix_jobs_user_engine_created" not in {idx["name"] for idx in insp2.get_indexes("jobs")}
    engine.dispose()


def test_multiworker_and_postgres_tuning_configs_present():
    start = (ROOT / "scripts" / "start_platform.sh").read_text(encoding="utf-8")
    assert "--workers" in start
    assert "--proxy-headers" in start

    compose = (ROOT / "docker-compose.yml").read_text(encoding="utf-8")
    assert "max_connections=300" in compose
    assert "shared_buffers=2GB" in compose

    nginx = (ROOT / "deploy" / "nginx" / "boltzfold.conf").read_text(encoding="utf-8")
    assert "upstream boltzfold_api" in nginx
    assert "proxy_pass http://boltzfold_api" in nginx

"""Phase 1 platform hardening tests: logging/request-id, headers, errors, health, rate limit, path guard."""

from __future__ import annotations

import sys
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.core.errors import register_exception_handlers
from app.core.middleware import RequestContextMiddleware, SecurityHeadersMiddleware
from app.core.models import User
from app.core.rate_limit import reset_memory_rate_limits
from app.core.security import create_access_token, hash_password
from app.core.security_checks import collect_disk_status, is_secret_key_weak


def _stub_health_deps(monkeypatch: pytest.MonkeyPatch, main, sqlite_sessions, *, db_ok=True, redis_ok=True):
    class FakeConnection:
        def __enter__(self):
            if not db_ok:
                raise RuntimeError("db down")
            return self

        def __exit__(self, *_args):
            return None

        def execute(self, _stmt):
            return None

    class FakeRedis:
        def ping(self):
            if not redis_ok:
                raise RuntimeError("redis down")
            return True

        def llen(self, name):
            return {"gpu": 2, "fold": 1, "cpu": 0}.get(name, 0)

    monkeypatch.setattr(main.engine, "connect", lambda: FakeConnection())
    monkeypatch.setattr(main, "SessionLocal", sqlite_sessions)
    monkeypatch.setitem(
        sys.modules,
        "redis",
        SimpleNamespace(from_url=lambda _url: FakeRedis()),
    )


def test_request_id_and_security_headers(monkeypatch: pytest.MonkeyPatch, sqlite_sessions):
    import app.main as main

    _stub_health_deps(monkeypatch, main, sqlite_sessions)
    client = TestClient(main.app)
    try:
        res = client.get("/api/health/live")
        assert res.status_code == 200
        assert res.json() == {"status": "ok"}
        assert res.headers.get("x-request-id")
        assert res.headers.get("x-content-type-options") == "nosniff"
        assert res.headers.get("x-frame-options") == "SAMEORIGIN"
        assert res.headers.get("referrer-policy") == "strict-origin-when-cross-origin"

        # Valid incoming X-Request-ID is echoed
        res2 = client.get("/api/health/live", headers={"X-Request-ID": "trace-abc-123"})
        assert res2.headers.get("x-request-id") == "trace-abc-123"

        # Invalid incoming X-Request-ID is replaced
        res3 = client.get("/api/health/live", headers={"X-Request-ID": "bad\r\nid with space"})
        assert res3.headers.get("x-request-id") != "bad\r\nid with space"
    finally:
        client.close()


def test_health_ready_ok_and_503_on_dependency_failure(monkeypatch: pytest.MonkeyPatch, sqlite_sessions):
    import app.main as main

    _stub_health_deps(monkeypatch, main, sqlite_sessions, db_ok=True, redis_ok=True)
    client = TestClient(main.app)
    try:
        ok = client.get("/api/health/ready")
        assert ok.status_code == 200
        body = ok.json()
        assert body["database"] == "ok"
        assert body["redis"] == "ok"
        assert body["queue_depth"] == 3
        assert body["queues"]["gpu"] == 2
        assert body["queues"]["fold"] == 1
        assert isinstance(body["disks"], list) and len(body["disks"]) >= 1

        _stub_health_deps(monkeypatch, main, sqlite_sessions, db_ok=False, redis_ok=True)
        bad = client.get("/api/health/ready")
        assert bad.status_code == 503
        assert bad.json()["status"] == "degraded"
        assert bad.json()["database"].startswith("error:")
    finally:
        client.close()


def test_unhandled_exception_hides_internal_details_and_includes_request_id():
    test_app = FastAPI()
    test_app.add_middleware(SecurityHeadersMiddleware)
    test_app.add_middleware(RequestContextMiddleware)
    register_exception_handlers(test_app)

    @test_app.get("/boom")
    def boom():
        raise RuntimeError("sensitive internal secret path /var/lib/secret")

    client = TestClient(test_app, raise_server_exceptions=False)
    try:
        res = client.get("/boom", headers={"X-Request-ID": "req-500-test"})
        assert res.status_code == 500
        payload = res.json()
        assert payload["request_id"] == "req-500-test"
        assert "sensitive internal secret" not in payload["detail"]
        assert res.headers.get("x-request-id") == "req-500-test"
    finally:
        client.close()


def test_login_rate_limit_blocks_excessive_attempts(monkeypatch: pytest.MonkeyPatch, sqlite_sessions):
    import app.main as main
    from app.core.config import settings
    from app.core.database import get_db

    reset_memory_rate_limits()
    monkeypatch.setattr(settings, "rate_limit_login_max", 3)
    monkeypatch.setattr(settings, "rate_limit_login_window_seconds", 60)
    monkeypatch.setitem(sys.modules, "redis", SimpleNamespace(from_url=lambda _u: None))

    def isolated_db():
        with sqlite_sessions() as db:
            yield db

    main.app.dependency_overrides[get_db] = isolated_db
    client = TestClient(main.app)
    try:
        for _ in range(3):
            r = client.post("/api/auth/login", json={"username": "nobody", "password": "wrong"})
            assert r.status_code == 401
        blocked = client.post("/api/auth/login", json={"username": "nobody", "password": "wrong"})
        assert blocked.status_code == 429
        assert "retry-after" in {k.lower() for k in blocked.headers}
    finally:
        main.app.dependency_overrides.clear()
        reset_memory_rate_limits()
        client.close()


def test_md_local_structure_path_blocks_arbitrary_files(sqlite_sessions):
    import app.main as main
    from app.core.database import get_db

    with sqlite_sessions() as db:
        regular = User(
            id="u-regular",
            username="regular_md_user",
            password_hash=hash_password("pw123456"),
            is_active=True,
            is_admin=False,
            account_status="active",
            token_version=1,
        )
        admin = User(
            id="u-admin",
            username="admin_md_user",
            password_hash=hash_password("pw123456"),
            is_active=True,
            is_admin=True,
            account_status="active",
            token_version=1,
        )
        db.add_all([regular, admin])
        db.commit()

    def isolated_db():
        with sqlite_sessions() as db:
            yield db

    main.app.dependency_overrides[get_db] = isolated_db
    client = TestClient(main.app)
    try:
        reg_token = create_access_token("u-regular", 1)
        admin_token = create_access_token("u-admin", 1)

        r1 = client.post(
            "/api/md-jobs",
            json={"structure_path": "/etc/passwd"},
            headers={"Authorization": f"Bearer {reg_token}"},
        )
        assert r1.status_code == 403

        r2 = client.post(
            "/api/md-jobs",
            json={"structure_path": "/etc/passwd"},
            headers={"Authorization": f"Bearer {admin_token}"},
        )
        assert r2.status_code == 400  # rejected extension before filesystem access

        r3 = client.post(
            "/api/md-jobs",
            json={"structure_path": "/tmp/outside_platform.pdb"},
            headers={"Authorization": f"Bearer {admin_token}"},
        )
        assert r3.status_code == 403
    finally:
        main.app.dependency_overrides.clear()
        client.close()


def test_security_checks_helpers():
    assert is_secret_key_weak("change-me-to-a-long-random-string") is True
    assert is_secret_key_weak("short") is True
    assert is_secret_key_weak("a" * 40) is False
    disks = collect_disk_status()
    assert len(disks) >= 1
    assert all("used_percent" in d and d["level"] in {"ok", "warn", "critical"} for d in disks)

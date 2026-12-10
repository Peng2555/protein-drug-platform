"""Phase 2 admin governance: overview, jobs cancel/retry, quota, audit logs."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from app.core.models import Job, JobStatus, PlatformAuditLog, User
from app.core.security import create_access_token, hash_password


def _make_users(db):
    admin = User(
        id="admin-phase2",
        username="admin_phase2",
        password_hash=hash_password("pw123456"),
        is_active=True,
        is_admin=True,
        account_status="active",
        token_version=1,
    )
    regular = User(
        id="user-phase2",
        username="user_phase2",
        password_hash=hash_password("pw123456"),
        is_active=True,
        is_admin=False,
        account_status="active",
        token_version=1,
        max_queued_jobs=2,
    )
    db.add_all([admin, regular])
    db.commit()
    return admin, regular


def _make_job(db, user_id: str, *, status: str, engine: str = "boltz2", name: str = "j1") -> Job:
    job = Job(
        user_id=user_id,
        name=name,
        engine=engine,
        status=status,
        fasta_text=">A\nAAAA\n",
        sequence_hash=name,
        chains_json={"A": 4},
        total_length=4,
        celery_task_id=f"celery-{name}",
        started_at=datetime.now(timezone.utc) - timedelta(hours=3),
        created_at=datetime.now(timezone.utc) - timedelta(hours=3),
    )
    db.add(job)
    db.commit()
    db.refresh(job)
    return job


@pytest.fixture
def admin_client(monkeypatch: pytest.MonkeyPatch, sqlite_sessions):
    import app.main as main
    from app.core.database import get_db

    with sqlite_sessions() as db:
        admin, regular = _make_users(db)
        job = _make_job(db, regular.id, status=JobStatus.running.value, name="run-1")
        failed = _make_job(db, regular.id, status=JobStatus.failed.value, name="fail-1")
        failed.error_message = "boom"
        db.commit()

    def isolated_db():
        with sqlite_sessions() as db:
            yield db

    monkeypatch.setattr(
        "app.modules.admin.service.inspect_workers",
        lambda: {
            "online": ["gpu0@host"],
            "ping": {"gpu0@host": {"ok": "pong"}},
            "active_counts": {"gpu0@host": 0},
            "stats": {},
            "error": None,
        },
    )
    monkeypatch.setattr("app.modules.admin.service.collect_gpu_stats", lambda: [])
    monkeypatch.setattr("app.modules.admin.service.probe_database", lambda: "ok")
    monkeypatch.setattr(
        "app.modules.admin.service.probe_redis",
        lambda: ("ok", {"gpu": 0, "fold": 0, "cpu": 0}, 0),
    )
    monkeypatch.setattr(
        "app.modules.admin.service.collect_disk_status",
        lambda: [
            {
                "name": "root",
                "path": "/",
                "total_gb": 100.0,
                "used_gb": 50.0,
                "free_gb": 50.0,
                "used_percent": 50.0,
                "level": "ok",
            }
        ],
    )
    monkeypatch.setattr(
        "app.core.job_control.revoke_celery_task",
        lambda *_a, **_k: True,
    )
    monkeypatch.setattr(
        "app.core.job_control.dispatch_by_engine",
        lambda job: type("R", (), {"id": f"requeued-{job.id}"})(),
    )
    monkeypatch.setattr("app.core.job_control._inspect_task_ids", lambda: set())

    main.app.dependency_overrides[get_db] = isolated_db
    client = TestClient(main.app)
    token = create_access_token("admin-phase2", 1)
    headers = {"Authorization": f"Bearer {token}"}
    try:
        yield client, headers, sqlite_sessions
    finally:
        main.app.dependency_overrides.clear()
        client.close()


def test_admin_overview_and_jobs_require_admin(admin_client):
    client, headers, _sessions = admin_client
    denied = client.get("/api/admin/overview")
    assert denied.status_code == 401

    ok = client.get("/api/admin/overview", headers=headers)
    assert ok.status_code == 200
    body = ok.json()
    assert body["running_jobs"] >= 1
    assert "queues" in body
    assert isinstance(body["disks"], list)

    jobs = client.get("/api/admin/jobs", headers=headers)
    assert jobs.status_code == 200
    assert jobs.json()["total"] >= 2


def test_admin_cancel_retry_and_audit(admin_client):
    client, headers, sessions = admin_client
    with sessions() as db:
        running = db.query(Job).filter(Job.name == "run-1").one()
        failed = db.query(Job).filter(Job.name == "fail-1").one()
        running_id, failed_id = running.id, failed.id

    cancelled = client.post(f"/api/admin/jobs/{running_id}/cancel", headers=headers)
    assert cancelled.status_code == 200
    assert cancelled.json()["status"] == "cancelled"

    retried = client.post(f"/api/admin/jobs/{failed_id}/retry", headers=headers)
    assert retried.status_code == 200
    assert retried.json()["status"] == "queued"
    assert str(retried.json()["celery_task_id"]).startswith("requeued-")

    audits = client.get("/api/admin/audit-logs", headers=headers)
    assert audits.status_code == 200
    actions = {item["action"] for item in audits.json()["items"]}
    assert "job.cancel" in actions
    assert "job.retry" in actions


def test_admin_reclaim_zombies(admin_client):
    client, headers, sessions = admin_client
    listed = client.get("/api/admin/jobs/zombies", headers=headers)
    assert listed.status_code == 200
    assert listed.json()["total"] >= 1

    result = client.post(
        "/api/admin/jobs/reclaim-zombies",
        headers=headers,
        json={"action": "fail", "running_stale_minutes": 30},
    )
    assert result.status_code == 200
    assert result.json()["count"] >= 1


def test_user_quota_endpoint(admin_client):
    client, headers, sessions = admin_client
    with sessions() as db:
        user = db.query(User).filter(User.username == "user_phase2").one()
        user_id = user.id

    updated = client.patch(
        f"/api/auth/users/{user_id}/quota",
        headers=headers,
        json={"max_queued_jobs": 5},
    )
    assert updated.status_code == 200
    assert updated.json()["max_queued_jobs"] == 5

    stats = client.get("/api/admin/users", headers=headers)
    assert stats.status_code == 200
    row = next(item for item in stats.json()["items"] if item["id"] == user_id)
    assert row["max_queued_jobs"] == 5
    assert row["job_total"] >= 2

    with sessions() as db:
        assert db.query(PlatformAuditLog).filter(PlatformAuditLog.action == "user.set_quota").count() >= 1


def test_fold_cancel_revokes_celery(monkeypatch: pytest.MonkeyPatch, sqlite_sessions):
    import app.main as main
    from app.core.database import get_db

    revoked = {"called": False}

    def fake_revoke(task_id, terminate=True):
        revoked["called"] = True
        revoked["task_id"] = task_id
        return True

    monkeypatch.setattr("app.core.job_control.revoke_celery_task", fake_revoke)

    with sqlite_sessions() as db:
        owner = User(
            id="fold-owner",
            username="fold_owner",
            password_hash=hash_password("pw123456"),
            is_active=True,
            account_status="active",
            token_version=1,
        )
        db.add(owner)
        job = Job(
            user_id=owner.id,
            name="fold-cancel",
            engine="boltz2",
            status=JobStatus.running.value,
            fasta_text=">A\nAAAA\n",
            sequence_hash="x",
            chains_json={"A": 4},
            total_length=4,
            celery_task_id="celery-fold-1",
        )
        db.add(job)
        db.commit()
        job_id = job.id

    def isolated_db():
        with sqlite_sessions() as db:
            yield db

    main.app.dependency_overrides[get_db] = isolated_db
    client = TestClient(main.app)
    try:
        token = create_access_token("fold-owner", 1)
        res = client.post(
            f"/api/jobs/{job_id}/cancel",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert res.status_code == 200
        assert res.json()["status"] == "cancelled"
        assert revoked["called"] is True
        assert revoked["task_id"] == "celery-fold-1"
    finally:
        main.app.dependency_overrides.clear()
        client.close()

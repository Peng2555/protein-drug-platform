"""Scale Phase C tests: fair fast/batch queue position calculation and access control."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from app.core.config import settings
from app.core.models import Batch, Job, JobStatus, User
from app.core.security import create_access_token, hash_password


def test_queue_position_respects_fast_lane_priority_and_permissions(
    monkeypatch: pytest.MonkeyPatch,
    sqlite_sessions,
):
    import app.main as main
    from app.core.database import get_db

    monkeypatch.setattr(settings, "boltz_npu_remote", True)
    now = datetime.now(timezone.utc)

    with sqlite_sessions() as db:
        u1 = User(id="u-pos-1", username="pos_u1", password_hash=hash_password("pw123456"), is_active=True)
        u2 = User(id="u-pos-2", username="pos_u2", password_hash=hash_password("pw123456"), is_active=True)
        admin = User(id="u-pos-admin", username="pos_admin", password_hash=hash_password("pw123456"), is_active=True, is_admin=True)
        batch = Batch(
            id="b-pos-1",
            user_id=u1.id,
            name="big-batch",
            batch_type="vhh_panel",
            target_name="T",
            target_sequence="AAAA",
            heavy_chain_count=2,
        )
        db.add_all([u1, u2, admin, batch])

        # 1 running in fold pool
        j_run = Job(id="j-run", user_id=u1.id, engine="boltz2", status=JobStatus.running.value, fasta_text=">A\nAA", sequence_hash="0", chains_json={"A": 2}, total_length=2, created_at=now - timedelta(minutes=20))
        # 2 batch jobs queued EARLIER than the single fast jobs
        j_b1 = Job(id="j-b1", user_id=u1.id, batch_id=batch.id, engine="boltz2", status=JobStatus.queued.value, fasta_text=">A\nAA", sequence_hash="1", chains_json={"A": 2}, total_length=2, created_at=now - timedelta(minutes=10))
        j_b2 = Job(id="j-b2", user_id=u1.id, batch_id=batch.id, engine="boltz2", status=JobStatus.queued.value, fasta_text=">A\nAA", sequence_hash="2", chains_json={"A": 2}, total_length=2, created_at=now - timedelta(minutes=9))
        # 2 fast single jobs queued LATER
        j_f1 = Job(id="j-f1", user_id=u1.id, engine="boltz2", status=JobStatus.queued.value, fasta_text=">A\nAA", sequence_hash="3", chains_json={"A": 2}, total_length=2, created_at=now - timedelta(minutes=5))
        j_f2 = Job(id="j-f2", user_id=u2.id, engine="hydro_redesign", status=JobStatus.queued.value, fasta_text=">H\nAA", sequence_hash="4", chains_json={"H": 2}, total_length=2, created_at=now - timedelta(minutes=3))
        db.add_all([j_run, j_b1, j_b2, j_f1, j_f2])
        db.commit()

    def isolated_db():
        with sqlite_sessions() as db:
            yield db

    main.app.dependency_overrides[get_db] = isolated_db
    client = TestClient(main.app)
    try:
        tok1 = create_access_token("u-pos-1", 1)
        tok2 = create_access_token("u-pos-2", 1)
        tok_admin = create_access_token("u-pos-admin", 1)

        # Fast job 1 is #1 even though batch jobs were submitted earlier!
        r_f1 = client.get("/api/jobs/j-f1/queue-position", headers={"Authorization": f"Bearer {tok1}"})
        assert r_f1.status_code == 200
        assert r_f1.json()["lane"] == "fast"
        assert r_f1.json()["position"] == 1
        assert r_f1.json()["ahead"] == 0
        assert r_f1.json()["running_in_pool"] == 1

        # Fast job 2 (hydro_redesign shares fold pool when boltz_npu_remote=True) is #2
        r_f2 = client.get("/api/jobs/j-f2/queue-position", headers={"Authorization": f"Bearer {tok2}"})
        assert r_f2.status_code == 200
        assert r_f2.json()["position"] == 2
        assert r_f2.json()["ahead"] == 1

        # Batch job 1 waits behind BOTH fast jobs -> position 3
        r_b1 = client.get("/api/jobs/j-b1/queue-position", headers={"Authorization": f"Bearer {tok1}"})
        assert r_b1.status_code == 200
        assert r_b1.json()["lane"] == "batch"
        assert r_b1.json()["ahead_fast"] == 2
        assert r_b1.json()["position"] == 3

        # Batch job 2 waits behind 2 fast + 1 earlier batch -> position 4
        r_b2 = client.get("/api/jobs/j-b2/queue-position", headers={"Authorization": f"Bearer {tok1}"})
        assert r_b2.status_code == 200
        assert r_b2.json()["position"] == 4

        # Non-owner cannot view u1's job; admin can
        r_denied = client.get("/api/jobs/j-f1/queue-position", headers={"Authorization": f"Bearer {tok2}"})
        assert r_denied.status_code == 404
        r_admin = client.get("/api/jobs/j-f1/queue-position", headers={"Authorization": f"Bearer {tok_admin}"})
        assert r_admin.status_code == 200
    finally:
        main.app.dependency_overrides.clear()
        client.close()

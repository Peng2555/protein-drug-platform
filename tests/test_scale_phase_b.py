"""Scale Phase B tests: interactive-first fast/batch queues and cross-engine unified quotas."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app.core.config import ROOT, settings
from app.core.job_control import dispatch_by_engine
from app.core.models import Batch, Job, JobStatus, User
from app.core.queue import dispatch_fold_compute, dispatch_to_fold, dispatch_to_gpu
from app.core.quota import enforce_user_job_quota
from app.core.redis_client import get_queue_depths
from app.modules.fold.service import dispatch_job
from app.modules.hydro_redesign.service import dispatch_hydro_redesign_jobs
from app.modules.tnp_profile.service import dispatch_tnp_profile_jobs


class _RecordingTask:
    def __init__(self, name: str):
        self.name = name
        self.calls: list[tuple[list[str], str]] = []

    def apply_async(self, *, args, queue):
        self.calls.append((list(args), queue))
        return SimpleNamespace(id=f"{self.name}:{queue}:{args[0]}")


def test_fast_vs_batch_queue_routing(monkeypatch: pytest.MonkeyPatch):
    task = _RecordingTask("t")
    dispatch_to_gpu(task, "j1", batch=False)
    dispatch_to_gpu(task, "j2", batch=True)
    dispatch_to_fold(task, "j3", batch=False)
    dispatch_to_fold(task, "j4", batch=True)

    assert task.calls == [
        (["j1"], settings.celery_gpu_queue),
        (["j2"], settings.celery_gpu_batch_queue),
        (["j3"], settings.celery_fold_queue),
        (["j4"], settings.celery_fold_batch_queue),
    ]

    monkeypatch.setattr(settings, "boltz_npu_remote", True)
    task2 = _RecordingTask("f")
    dispatch_fold_compute(task2, "h1", batch=False)
    dispatch_fold_compute(task2, "h2", batch=True)
    assert task2.calls == [
        (["h1"], settings.celery_fold_queue),
        (["h2"], settings.celery_fold_batch_queue),
    ]


def test_service_and_job_control_dispatch_respect_batch_lane(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(settings, "boltz_npu_remote", True)
    dispatched: list[tuple[str, bool]] = []

    def fake_fold(task, job_id, *, batch=False):
        dispatched.append((f"fold:{job_id}", batch))
        return SimpleNamespace(id=f"c-{job_id}")

    def fake_gpu(task, job_id, *, batch=False):
        dispatched.append((f"gpu:{job_id}", batch))
        return SimpleNamespace(id=f"c-{job_id}")

    monkeypatch.setattr("app.modules.fold.service.dispatch_to_fold", fake_fold)
    monkeypatch.setattr("app.modules.fold.service.dispatch_to_gpu", fake_gpu)
    monkeypatch.setattr("app.core.job_control.dispatch_to_fold", fake_fold)
    monkeypatch.setattr("app.core.job_control.dispatch_to_gpu", fake_gpu)
    monkeypatch.setattr("app.modules.tnp_profile.service.dispatch_to_gpu", fake_gpu)
    monkeypatch.setattr(
        "app.modules.hydro_redesign.service.dispatch_fold_compute",
        lambda task, job_id, *, batch=False: fake_fold(task, job_id, batch=batch),
    )

    single_fold = Job(id="single-1", user_id="u", engine="boltz2", fasta_text=">A\nAA", sequence_hash="1", chains_json={"A": 2}, total_length=2, batch_id=None)
    batch_fold = Job(id="batch-1", user_id="u", engine="boltz2", fasta_text=">A\nAA", sequence_hash="2", chains_json={"A": 2}, total_length=2, batch_id="b1")
    batch_hydro = Job(id="hydro-1", user_id="u", engine="hydro_redesign", fasta_text=">H\nAA", sequence_hash="3", chains_json={"H": 2}, total_length=2, batch_id="b2")
    batch_tnp = Job(id="tnp-1", user_id="u", engine="tnp_profile", fasta_text=">H\nAA", sequence_hash="4", chains_json={"H": 2}, total_length=2, batch_id="b3")

    dispatch_job(None, single_fold)
    dispatch_job(None, batch_fold)
    dispatch_hydro_redesign_jobs([batch_hydro])
    dispatch_tnp_profile_jobs([batch_tnp])
    dispatch_by_engine(batch_fold)
    dispatch_by_engine(single_fold)

    assert dispatched == [
        ("fold:single-1", False),
        ("fold:batch-1", True),
        ("fold:hydro-1", True),
        ("gpu:tnp-1", True),
        ("fold:batch-1", True),
        ("fold:single-1", False),
    ]


def test_cross_engine_single_and_batch_quotas(monkeypatch: pytest.MonkeyPatch, sqlite_sessions):
    monkeypatch.setattr(settings, "max_jobs_per_user_queued", 2)
    monkeypatch.setattr(settings, "max_batch_jobs_per_user_queued", 3)

    with sqlite_sessions() as db:
        u = User(id="u-q", username="quota_user", password_hash="x", is_active=True)
        vip = User(id="u-vip", username="vip_user", password_hash="x", is_active=True, max_queued_jobs=0)
        b = Batch(
            id="b-q",
            user_id=u.id,
            name="batch1",
            batch_type="vhh_panel",
            target_name="T",
            target_sequence="AAAA",
            heavy_chain_count=2,
        )
        db.add_all([u, vip, b])
        # Two active single jobs across DIFFERENT engines
        db.add_all(
            [
                Job(id="j-s1", user_id=u.id, engine="boltz2", status=JobStatus.running.value, fasta_text=">A\nAA", sequence_hash="1", chains_json={"A": 2}, total_length=2),
                Job(id="j-s2", user_id=u.id, engine="protein_mpnn", status=JobStatus.queued.value, fasta_text=">A\nAA", sequence_hash="2", chains_json={"A": 2}, total_length=2),
                # Two active batch jobs do NOT block single jobs, and count toward batch cap
                Job(id="j-b1", user_id=u.id, batch_id=b.id, engine="boltz2", status=JobStatus.queued.value, fasta_text=">A\nAA", sequence_hash="3", chains_json={"A": 2}, total_length=2),
                Job(id="j-b2", user_id=u.id, batch_id=b.id, engine="boltz2", status=JobStatus.queued.value, fasta_text=">A\nAA", sequence_hash="4", chains_json={"A": 2}, total_length=2),
            ]
        )
        db.commit()

        # Third single job across ANY engine is blocked
        with pytest.raises(HTTPException) as exc:
            enforce_user_job_quota(db, u.id, incoming=1, is_batch=False)
        assert exc.value.status_code == 429

        # Batch of 1 more fits cap 3; batch of 2 exceeds cap 3
        enforce_user_job_quota(db, u.id, incoming=1, is_batch=True)
        with pytest.raises(HTTPException) as exc_b:
            enforce_user_job_quota(db, u.id, incoming=2, is_batch=True)
        assert exc_b.value.status_code == 429

        # VIP with explicit max_queued_jobs=0 is exempt from both
        enforce_user_job_quota(db, vip.id, incoming=50, is_batch=False)
        enforce_user_job_quota(db, vip.id, incoming=500, is_batch=True)


def test_queue_depths_and_start_script_listen_both_lanes():
    class FakeRedis:
        def llen(self, name):
            return {"gpu": 1, "gpu_batch": 2, "fold": 3, "fold_batch": 40, "cpu": 0}.get(name, 0)

    queues, total = get_queue_depths(FakeRedis())
    assert queues["gpu"] == 1
    assert queues["gpu_batch"] == 2
    assert queues["fold"] == 3
    assert queues["fold_batch"] == 40
    assert total == 46

    start = (ROOT / "scripts" / "start_platform.sh").read_text(encoding="utf-8")
    assert "${CELERY_GPU_QUEUE},${CELERY_GPU_BATCH_QUEUE}" in start
    assert "${queue},${batch_queue}" in start

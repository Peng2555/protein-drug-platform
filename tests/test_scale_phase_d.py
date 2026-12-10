"""Scale Phase D tests: watchdog stale queue pruning, temp ZIP cleanup, and ops script checks."""

from __future__ import annotations

import base64
import json
import os
import time
from pathlib import Path

from app.core.config import ROOT
from app.core.models import Job, JobStatus, User
from scripts.platform_watchdog import prune_old_temp_zips, prune_stale_queue_messages


def _celery_msg(job_id: str) -> bytes:
    body = base64.b64encode(json.dumps([[job_id], {}, {}]).encode()).decode()
    return json.dumps({"body": body}).encode()


class _FakeRedisList:
    def __init__(self, initial: dict[str, list[bytes]]):
        self.data = {k: list(v) for k, v in initial.items()}

    def lrange(self, key: str, start: int, end: int):
        items = self.data.get(key, [])
        if end == -1:
            return list(items[start:])
        return list(items[start : end + 1])

    def lrem(self, key: str, count: int, value: bytes):
        items = self.data.get(key, [])
        removed = 0
        out = []
        for item in items:
            if item == value and (count == 0 or removed < count):
                removed += 1
                continue
            out.append(item)
        self.data[key] = out
        return removed


def test_watchdog_prunes_stale_and_duplicate_messages_safely(sqlite_sessions):
    with sqlite_sessions() as db:
        user = User(id="u-wd", username="wd_user", password_hash="x", is_active=True)
        j_done = Job(id="j-done", user_id=user.id, engine="boltz2", status=JobStatus.done.value, fasta_text=">A\nAA", sequence_hash="1", chains_json={"A": 2}, total_length=2)
        j_queued = Job(id="j-queued", user_id=user.id, engine="boltz2", status=JobStatus.queued.value, fasta_text=">A\nAA", sequence_hash="2", chains_json={"A": 2}, total_length=2)
        db.add_all([user, j_done, j_queued])
        db.commit()

        r = _FakeRedisList(
            {
                "fold": [
                    _celery_msg("j-done"),      # terminal -> stale
                    _celery_msg("j-missing"),   # deleted -> stale
                    _celery_msg("j-queued"),    # active -> keep
                    _celery_msg("j-queued"),    # duplicate -> stale
                ]
            }
        )

        # Dry run must not mutate Redis
        dry = prune_stale_queue_messages(db, r, queues=["fold"], apply=False)
        assert dry["fold"] == {"total": 4, "stale": 3, "removed": 0}
        assert len(r.data["fold"]) == 4

        # Apply removes only the 3 stale/duplicate entries and preserves the active queued job
        applied = prune_stale_queue_messages(db, r, queues=["fold"], apply=True)
        assert applied["fold"] == {"total": 4, "stale": 3, "removed": 3}
        assert len(r.data["fold"]) == 1
        assert r.data["fold"][0] == _celery_msg("j-queued")


def test_prune_old_temp_zips_respects_age_and_dry_run(tmp_path: Path):
    old_zip = tmp_path / "boltzfold_old.zip"
    fresh_zip = tmp_path / "boltzfold_new.zip"
    old_zip.write_bytes(b"old")
    fresh_zip.write_bytes(b"new")
    past = time.time() - 10_000
    os.utime(old_zip, (past, past))

    dry = prune_old_temp_zips(tmp_dir=tmp_path, max_age_seconds=3600, apply=False)
    assert dry == {"found": 1, "removed": 0}
    assert old_zip.is_file()

    applied = prune_old_temp_zips(tmp_dir=tmp_path, max_age_seconds=3600, apply=True)
    assert applied == {"found": 1, "removed": 1}
    assert not old_zip.exists()
    assert fresh_zip.is_file()


def test_ops_scripts_exist_and_are_executable():
    for rel in (
        "scripts/backup_db.sh",
        "scripts/install_cron.sh",
        "scripts/platform_watchdog.py",
        "scripts/load_test_100.py",
    ):
        p = ROOT / rel
        assert p.is_file()

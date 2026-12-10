#!/usr/bin/env python3
"""BoltzFold 平台巡检与自愈看门狗。

功能：
  1. 探测 API /api/health/ready（DB、Redis、队列与磁盘水位）
  2. 清理 Redis 队列中已终态（done/failed/cancelled）或已删除任务的陈旧残留消息
  3. 巡检长时间僵尸任务（默认仅告警，传 --reclaim-zombies 时回收）
  4. 清理 run/tmp 中超过 2 小时的孤儿临时 ZIP 文件
"""

from __future__ import annotations

import argparse
import base64
import json
import sys
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.core.config import settings
from app.core.database import SessionLocal
from app.core.models import Job, JobStatus
from app.core.job_control import find_zombie_jobs, reclaim_zombie_jobs
from app.core.redis_client import get_redis_client
from app.core.security_checks import collect_disk_status

_TERMINAL_STATUSES = {
    JobStatus.done.value,
    JobStatus.failed.value,
    JobStatus.cancelled.value,
}


def _extract_job_id(raw_msg: bytes | str) -> str | None:
    try:
        msg = json.loads(raw_msg)
        body = msg.get("body")
        if isinstance(body, str):
            decoded = json.loads(base64.b64decode(body))
        else:
            decoded = body
        if isinstance(decoded, list) and decoded and isinstance(decoded[0], list) and decoded[0]:
            return str(decoded[0][0])
    except Exception:
        return None
    return None


def prune_stale_queue_messages(
    db,
    redis_client,
    *,
    queues: list[str] | None = None,
    apply: bool = False,
) -> dict[str, dict[str, int]]:
    """Scan Celery Redis queues and remove messages whose DB jobs are already terminal/deleted."""
    target_queues = queues or [
        settings.celery_gpu_queue,
        settings.celery_gpu_batch_queue,
        settings.celery_fold_queue,
        settings.celery_fold_batch_queue,
        settings.celery_cpu_queue,
    ]
    report: dict[str, dict[str, int]] = {}
    for q in target_queues:
        items = redis_client.lrange(q, 0, -1)
        total = len(items)
        stale_raws: list[bytes | str] = []
        seen_active: set[str] = set()
        for raw in items:
            job_id = _extract_job_id(raw)
            if not job_id:
                continue
            job = db.get(Job, job_id)
            if job is None or job.status in _TERMINAL_STATUSES or job.status == JobStatus.running.value:
                stale_raws.append(raw)
                continue
            if job_id in seen_active:
                stale_raws.append(raw)
                continue
            seen_active.add(job_id)

        removed = 0
        if apply and stale_raws:
            for raw in stale_raws:
                # LREM count=1 removes one matching stale copy without wiping concurrent new arrivals
                removed += int(redis_client.lrem(q, 1, raw) or 0)

        report[q] = {
            "total": total,
            "stale": len(stale_raws),
            "removed": removed,
        }
    return report


def prune_old_temp_zips(*, tmp_dir: Path | None = None, max_age_seconds: int = 7200, apply: bool = False) -> dict[str, int]:
    base = tmp_dir or (ROOT / "run" / "tmp")
    if not base.is_dir():
        return {"found": 0, "removed": 0}
    now = time.time()
    found = 0
    removed = 0
    for path in base.glob("boltzfold_*.zip"):
        try:
            age = now - path.stat().st_mtime
        except OSError:
            continue
        if age >= max_age_seconds:
            found += 1
            if apply:
                try:
                    path.unlink(missing_ok=True)
                    removed += 1
                except OSError:
                    pass
    return {"found": found, "removed": removed}


def probe_api_ready(port: int | None = None) -> tuple[bool, str]:
    target_port = port or int(settings.api_port)
    url = f"http://127.0.0.1:{target_port}/api/health/ready"
    try:
        with urllib.request.urlopen(url, timeout=5) as resp:
            body = json.loads(resp.read().decode("utf-8"))
            return resp.status == 200, f"HTTP {resp.status} status={body.get('status')} db={body.get('database')} redis={body.get('redis')}"
    except Exception as exc:
        return False, f"ERROR: {exc}"


def main() -> int:
    parser = argparse.ArgumentParser(description="BoltzFold 平台定时巡检与自愈")
    parser.add_argument("--dry-run", action="store_true", help="仅干跑预览（默认行为）")
    parser.add_argument("--apply", action="store_true", help="执行清理（默认仅干跑预览）")
    parser.add_argument(
        "--reclaim-zombies",
        action="store_true",
        help="配合 --apply 使用：将超长僵尸任务标记为失败",
    )
    args = parser.parse_args()

    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%SZ")
    mode = "APPLY" if args.apply else "DRY-RUN"
    print(f"[watchdog {stamp} mode={mode}]")

    ok, api_msg = probe_api_ready()
    print(f"  API ready: {'OK' if ok else 'FAIL'} ({api_msg})")

    disks = collect_disk_status()
    for d in disks:
        print(f"  Disk {d['name']} ({d['path']}): {d['used_percent']}% used, {d['free_gb']} GB free [{d['level']}]")

    tmp_res = prune_old_temp_zips(apply=args.apply)
    print(f"  Temp ZIPs (>2h): found={tmp_res['found']} removed={tmp_res['removed']}")

    db = SessionLocal()
    try:
        try:
            r = get_redis_client()
            q_report = prune_stale_queue_messages(db, r, apply=args.apply)
            for q, info in q_report.items():
                if info["total"] > 0 or info["stale"] > 0:
                    print(f"  Queue {q}: total={info['total']} stale={info['stale']} removed={info['removed']}")
        except Exception as exc:
            print(f"  Queue scan skipped: {exc}")

        zombies = find_zombie_jobs(db)
        print(f"  Zombie jobs detected: {len(zombies)}")
        if zombies and args.apply and args.reclaim_zombies:
            reclaimed = reclaim_zombie_jobs(db, action="fail")
            db.commit()
            print(f"  Zombie jobs reclaimed: {len(reclaimed)}")
    finally:
        db.close()

    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())

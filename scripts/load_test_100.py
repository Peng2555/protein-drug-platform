#!/usr/bin/env python3
"""100 人并发模拟压测工具（只读安全压测，不污染业务数据）。

用法：
  /home/pengpai/data/envs/boltz2/bin/python scripts/load_test_100.py --users 100 --rounds 3
"""

from __future__ import annotations

import argparse
import sys
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.core.database import SessionLocal
from app.core.models import User
from app.core.security import create_access_token


def _mint_admin_token() -> str | None:
    db = SessionLocal()
    try:
        user = db.query(User).filter(User.is_active.is_(True), User.is_admin.is_(True)).first()
        if not user:
            user = db.query(User).filter(User.is_active.is_(True)).first()
        if not user:
            return None
        return create_access_token(user.id, user.token_version or 1)
    finally:
        db.close()


def _percentile(sorted_vals: list[float], pct: float) -> float:
    if not sorted_vals:
        return 0.0
    idx = min(len(sorted_vals) - 1, max(0, int(len(sorted_vals) * pct / 100.0)))
    return sorted_vals[idx]


def main() -> int:
    parser = argparse.ArgumentParser(description="BoltzFold 100 用户并发安全压测")
    parser.add_argument("--base-url", default="http://127.0.0.1:8765")
    parser.add_argument("--users", type=int, default=100, help="并发线程数")
    parser.add_argument("--rounds", type=int, default=3, help="每个并发用户连续请求轮次")
    args = parser.parse_args()

    token = _mint_admin_token()
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    endpoints = [
        "/api/health/live",
        "/api/health",
        "/api/jobs?limit=50&singles_only=true",
        "/api/batches?limit=50",
        "/api/md-jobs?limit=50",
    ]
    if not token:
        endpoints = ["/api/health/live", "/api/health", "/api/health/ready"]

    tasks = [
        (i, endpoints[(i + r) % len(endpoints)])
        for r in range(args.rounds)
        for i in range(args.users)
    ]

    def worker(item: tuple[int, str]) -> tuple[str, int, float]:
        _idx, path = item
        req = urllib.request.Request(f"{args.base_url}{path}", headers=headers)
        t0 = time.perf_counter()
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                _ = resp.read()
                return path, resp.status, (time.perf_counter() - t0) * 1000.0
        except urllib.error.HTTPError as exc:
            return path, exc.code, (time.perf_counter() - t0) * 1000.0
        except Exception:
            return path, 0, (time.perf_counter() - t0) * 1000.0

    started = time.perf_counter()
    with ThreadPoolExecutor(max_workers=args.users) as pool:
        results = list(pool.map(worker, tasks))
    wall = time.perf_counter() - started

    ok = [ms for _p, code, ms in results if 200 <= code < 300]
    failed = [(p, code) for p, code, _ms in results if not (200 <= code < 300)]
    lat = sorted(ok)
    qps = len(results) / wall if wall > 0 else 0.0

    print(f"=== BoltzFold {args.users} 并发混合压测报告 ===")
    print(f"  总请求数: {len(results)}  并发数: {args.users}  总耗时: {wall:.2f}s  吞吐: {qps:.1f} req/s")
    print(f"  成功率:   {len(ok)}/{len(results)} ({(len(ok) / max(1, len(results))) * 100:.1f}%)")
    if lat:
        print(
            f"  响应延迟: P50={_percentile(lat, 50):.1f}ms | "
            f"P95={_percentile(lat, 95):.1f}ms | P99={_percentile(lat, 99):.1f}ms | max={lat[-1]:.1f}ms"
        )
    if failed:
        print(f"  失败样例 (前5): {failed[:5]}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

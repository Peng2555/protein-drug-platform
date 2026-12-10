#!/usr/bin/env bash
# 为当前用户安全安装/卸载 BoltzFold 自动运维定时任务（cron）
# - 每天 03:30 自动备份 PostgreSQL 数据库（保留 14 天）
# - 每 15 分钟自动运行平台巡检看门狗（清理陈旧队列消息与孤儿临时 ZIP）
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
PY="${PY:-/home/pengpai/data/envs/boltz2/bin/python}"
TAG="# boltzfold-managed"

EXISTING="$(crontab -l 2>/dev/null || true)"
CLEANED="$(printf '%s\n' "$EXISTING" | grep -v "$TAG" || true)"

if [[ "${1:-}" == "--uninstall" ]]; then
  printf '%s\n' "$CLEANED" | crontab -
  echo "已卸载 BoltzFold 定时运维任务。"
  exit 0
fi

BACKUP_JOB="30 3 * * * cd \"$ROOT\" && bash \"$ROOT/scripts/backup_db.sh\" >> \"$ROOT/logs/backup.log\" 2>&1 $TAG"
WATCHDOG_JOB="*/15 * * * * cd \"$ROOT\" && \"$PY\" \"$ROOT/scripts/platform_watchdog.py\" --apply >> \"$ROOT/logs/watchdog.log\" 2>&1 $TAG"

{
  [[ -n "$CLEANED" ]] && printf '%s\n' "$CLEANED"
  printf '%s\n' "$BACKUP_JOB"
  printf '%s\n' "$WATCHDOG_JOB"
} | crontab -

echo "已安装 BoltzFold 自动运维定时任务："
crontab -l | grep "$TAG"

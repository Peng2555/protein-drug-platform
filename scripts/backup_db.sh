#!/usr/bin/env bash
# BoltzFold PostgreSQL 自动备份脚本（默认保留最近 14 天，备份存放在 run/backups/postgres）
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
BACKUP_DIR="${BACKUP_DIR:-$ROOT/run/backups/postgres}"
RETENTION_DAYS="${RETENTION_DAYS:-14}"
CONTAINER="${PG_CONTAINER:-boltzfold-postgres}"
PG_USER="${PG_USER:-boltz}"
PG_DB="${PG_DB:-boltzfold}"

# shellcheck disable=SC1091
[[ -f "$ROOT/scripts/docker_rootless.env" ]] && source "$ROOT/scripts/docker_rootless.env"

mkdir -p "$BACKUP_DIR"
STAMP="$(date +%Y%m%d-%H%M%S)"
OUT_FILE="$BACKUP_DIR/${PG_DB}-${STAMP}.dump"
TMP_FILE="${OUT_FILE}.part"

if ! docker exec "$CONTAINER" pg_isready -U "$PG_USER" -d "$PG_DB" >/dev/null 2>&1; then
  echo "[backup_db] ERROR: PostgreSQL 容器 $CONTAINER 未就绪" >&2
  exit 1
fi

docker exec "$CONTAINER" pg_dump -U "$PG_USER" -d "$PG_DB" -Fc > "$TMP_FILE"

if [[ ! -s "$TMP_FILE" ]]; then
  rm -f "$TMP_FILE"
  echo "[backup_db] ERROR: 备份文件为空" >&2
  exit 1
fi

# 校验 dump 目录头可读，确保不是损坏备份
if ! docker exec -i "$CONTAINER" pg_restore -l < "$TMP_FILE" >/dev/null 2>&1; then
  rm -f "$TMP_FILE"
  echo "[backup_db] ERROR: 备份文件校验失败（pg_restore -l 不可读）" >&2
  exit 1
fi

mv "$TMP_FILE" "$OUT_FILE"
SIZE="$(du -h "$OUT_FILE" | awk '{print $1}')"
echo "[backup_db] OK: $OUT_FILE ($SIZE)"

# 清理超过保留期的旧备份
PRUNED="$(find "$BACKUP_DIR" -maxdepth 1 -name "${PG_DB}-*.dump" -type f -mtime +"$RETENTION_DAYS" -print -delete | wc -l | tr -d ' ')"
if [[ "${PRUNED:-0}" -gt 0 ]]; then
  echo "[backup_db] 已清理超过 ${RETENTION_DAYS} 天的旧备份: ${PRUNED} 份"
fi

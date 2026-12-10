#!/usr/bin/env bash
# Start BoltzFold in background (API + Celery). Safe to close terminal after run.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
PY="${PY:-/home/pengpai/data/envs/boltz2/bin/python}"
PORT="${PORT:-8765}"
LOG_DIR="$ROOT/logs"
PID_DIR="$LOG_DIR"

pid_is_worker() {
  local pid="$1" cmd
  [[ -r "/proc/${pid}/cmdline" ]] || return 1
  cmd="$(tr '\0' ' ' < "/proc/${pid}/cmdline")"
  # Celery 启动后会改写进程标题，cmdline 里不再有原来的 python -c。
  [[ "$cmd" == *celery_app.worker_main* || "$cmd" == *celeryd:* ]]
}

cd "$ROOT"
mkdir -p "$LOG_DIR"

# shellcheck disable=SC1091
[[ -f "$ROOT/scripts/docker_rootless.env" ]] && source "$ROOT/scripts/docker_rootless.env"

# 快照写失败时继续接受队列写入。运行中的容器还是旧启动参数，所以每次拉起平台都再设一次。
docker exec boltzfold-redis redis-cli CONFIG SET stop-writes-on-bgsave-error no >/dev/null 2>&1 || true

if [[ -f "$ROOT/.env" ]]; then
  set -a
  # shellcheck disable=SC1091
  source "$ROOT/.env"
  set +a
fi

CELERY_GPU_COUNT="${CELERY_GPU_COUNT:-4}"
CELERY_GPU_QUEUE="${CELERY_GPU_QUEUE:-gpu}"
CELERY_GPU_BATCH_QUEUE="${CELERY_GPU_BATCH_QUEUE:-gpu_batch}"
CELERY_FOLD_QUEUE="${CELERY_FOLD_QUEUE:-fold}"
CELERY_FOLD_BATCH_QUEUE="${CELERY_FOLD_BATCH_QUEUE:-fold_batch}"
API_WORKERS="${API_WORKERS:-4}"

if [[ ! -f "$ROOT/frontend/dist/index.html" ]]; then
  echo "WARNING: frontend/dist 不存在，Web 将回退到旧版 web/ 或空白页。"
  echo "         运行: bash scripts/build_frontend.sh"
fi

export PYTHONPATH="$ROOT:$ROOT/workflows/affinity_redesign/src:${PYTHONPATH:-}"
export HMMER_PATH="${HMMER_PATH:-/home/pengpai/data/envs/IgGM/bin}"
export GMX_BIN="${GMX_BIN:-/home/pengpai/data/envs/IgGM/bin/gmx}"
export GEMMI_PY="${GEMMI_PY:-/home/pengpai/data/envs/IgGM/bin/python}"

"$PY" -c "import fastapi, celery, sqlalchemy, alembic" 2>/dev/null || \
  "$PY" -m pip install -q -r "$ROOT/requirements-platform.txt"

echo "=== Init DB ==="
"$PY" "$ROOT/scripts/init_db.py"

start_gpu_workers() {
  if [[ -f "$PID_DIR/celery.pid" ]]; then
    legacy_pid="$(cat "$PID_DIR/celery.pid")"
    if kill -0 "$legacy_pid" 2>/dev/null; then
      echo "Stopping legacy Celery worker (PID $legacy_pid)..."
      kill "$legacy_pid" 2>/dev/null || true
      sleep 1
    fi
    rm -f "$PID_DIR/celery.pid"
  fi

  # Stop legacy separate MD workers if present
  for pid_file in "$PID_DIR"/celery-md*.pid; do
    [[ -f "$pid_file" ]] || continue
    pid="$(cat "$pid_file")"
    if kill -0 "$pid" 2>/dev/null; then
      echo "Stopping legacy MD worker (PID $pid)..."
      kill "$pid" 2>/dev/null || true
    fi
    rm -f "$pid_file"
  done

  echo "=== Start GPU workers (queues=${CELERY_GPU_QUEUE},${CELERY_GPU_BATCH_QUEUE}, MD/ESMFold, count=${CELERY_GPU_COUNT}) ==="
  for (( gpu=0; gpu<CELERY_GPU_COUNT; gpu++ )); do
    pid_file="$PID_DIR/celery-gpu${gpu}.pid"
    if [[ -f "$pid_file" ]] && pid_is_worker "$(cat "$pid_file")"; then
      echo "  GPU $gpu: already running (PID $(cat "$pid_file"))"
      continue
    fi
    CUDA_VISIBLE_DEVICES="$gpu" nohup "$PY" -c "import app.main; from app.core.celery import celery_app; celery_app.worker_main(['worker','--loglevel=info','--concurrency=1','-Q','${CELERY_GPU_QUEUE},${CELERY_GPU_BATCH_QUEUE}','-n','gpu${gpu}@%h'])" \
      >> "$LOG_DIR/celery-gpu${gpu}.log" 2>&1 &
    echo $! > "$pid_file"
    echo "  GPU $gpu: started PID $(cat "$pid_file")"
  done
}

start_fold_workers() {
  local remote="${BOLTZ_NPU_REMOTE:-false}"
  remote="${remote,,}"
  if [[ "$remote" != "1" && "$remote" != "true" && "$remote" != "yes" && "$remote" != "on" ]]; then
    echo "=== Skip fold workers (BOLTZ_NPU_REMOTE 未开启) ==="
    return
  fi
  local queue="${CELERY_FOLD_QUEUE:-fold}"
  local batch_queue="${CELERY_FOLD_BATCH_QUEUE:-fold_batch}"
  local conc="${CELERY_FOLD_CONCURRENCY:-8}"
  local pid_file="$PID_DIR/celery-fold.pid"
  local lock_file="$PID_DIR/celery-fold.lock"
  if [[ -f "$pid_file" ]] && pid_is_worker "$(cat "$pid_file")"; then
    echo "Fold worker already running (PID $(cat "$pid_file"))"
    return
  fi
  # 进程自己也会占这把锁。手动再起一个同名 worker 时，这里先拒绝，避免两套进程抢同一队列。
  if ! flock -n "$lock_file" -c true; then
    if [[ -s "$lock_file" ]]; then
      cp "$lock_file" "$pid_file"
    fi
    echo "Fold worker already running (lock ${lock_file})"
    return
  fi
  echo "=== Start fold workers (queues=${queue},${batch_queue}, NPU remote, concurrency=${conc}) ==="
  CUDA_VISIBLE_DEVICES="" nohup "$PY" -c "import app.main; from app.core.celery import celery_app; celery_app.worker_main(['worker','--loglevel=info','--concurrency=${conc}','-Q','${queue},${batch_queue}','-n','fold@%h'])" \
    >> "$LOG_DIR/celery-fold.log" 2>&1 &
  echo $! > "$pid_file"
  echo "  Fold: started PID $(cat "$pid_file")"
}

start_cpu_workers() {
  local queue="${CELERY_CPU_QUEUE:-cpu}"
  local conc="${CELERY_CPU_CONCURRENCY:-2}"
  local pid_file="$PID_DIR/celery-cpu.pid"
  if [[ -f "$pid_file" ]] && pid_is_worker "$(cat "$pid_file")"; then
    echo "CPU worker already running (PID $(cat "$pid_file"))"
    return
  fi
  echo "=== Start CPU workers (queue=${queue}, PyRosetta/ANARCI, concurrency=${conc}) ==="
  CUDA_VISIBLE_DEVICES="" nohup "$PY" -c "import app.main; from app.core.celery import celery_app; celery_app.worker_main(['worker','--loglevel=info','--concurrency=${conc}','-Q','${queue}','-n','cpu@%h'])" \
    >> "$LOG_DIR/celery-cpu.log" 2>&1 &
  echo $! > "$pid_file"
  echo "  CPU: started PID $(cat "$pid_file")"
}

start_api() {
  if [[ -f "$PID_DIR/api.pid" ]] && kill -0 "$(cat "$PID_DIR/api.pid")" 2>/dev/null; then
    echo "API already running (PID $(cat "$PID_DIR/api.pid"))"
    return
  fi
  if pgrep -f "uvicorn app.main:app" >/dev/null 2>&1; then
    pkill -f "uvicorn app.main:app" || true
    sleep 1
  fi
  nohup "$PY" -m uvicorn app.main:app \
    --host 0.0.0.0 \
    --port "$PORT" \
    --workers "$API_WORKERS" \
    --proxy-headers \
    --forwarded-allow-ips="*" \
    >> "$LOG_DIR/api.log" 2>&1 &
  echo $! > "$PID_DIR/api.pid"
  sleep 2
  echo "API started PID $(cat "$PID_DIR/api.pid") (workers=${API_WORKERS})"
}

start_gpu_workers
start_fold_workers
start_cpu_workers

echo "=== Start API (background) ==="
start_api

LAN_IP=$(hostname -I 2>/dev/null | awk '{print $1}')
echo ""
echo "=========================================="
echo "  BoltzFold 已在后台运行（可关闭此终端）"
echo "  本机:     http://127.0.0.1:${PORT}/"
[[ -n "${LAN_IP:-}" ]] && echo "  局域网:   http://${LAN_IP}:${PORT}/"
echo "  访问地址: bash scripts/show_access_urls.sh"
echo "  防火墙:   bash scripts/open_firewall_port.sh"
echo "  用户管理: bash scripts/manage_users.sh list --pending  # 审批待开通账号"
echo "  API:      ${API_WORKERS} 进程 · 端口 ${PORT}"
echo "  GPU:      ${CELERY_GPU_COUNT} Worker · 队列 ${CELERY_GPU_QUEUE}（MD 等）"
echo "  折叠:     远程 NPU（BOLTZ_NPU_REMOTE=${BOLTZ_NPU_REMOTE:-false}）· 队列 ${CELERY_FOLD_QUEUE:-fold}"
echo "  CPU:      队列 ${CELERY_CPU_QUEUE:-cpu} · 并发 ${CELERY_CPU_CONCURRENCY:-2}（额外二硫键）"
echo "  日志:     $LOG_DIR/api.log  $LOG_DIR/celery-gpu*.log  $LOG_DIR/celery-fold.log  $LOG_DIR/celery-cpu.log"
echo "  状态:     bash scripts/status_platform.sh"
echo "  停止:     bash scripts/stop_platform.sh"
echo "=========================================="

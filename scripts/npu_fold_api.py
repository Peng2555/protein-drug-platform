#!/usr/bin/env python3
"""独立的 NPU 折叠接口。不接入现有网站和 Celery。

只在本机 127.0.0.1:8776 监听。收到 JSON 后，仍调用现有 scripts/npu_fold/submit_one.sh
把任务送到 npu-3。现有平台的提交路径不会走到这里。

启动：
  python scripts/npu_fold_api.py
"""

import json
import os
import subprocess
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

ROOT = Path(__file__).resolve().parents[1]
SUBMIT_SH = ROOT / "scripts" / "npu_fold" / "submit_one.sh"
JOBS_ROOT = ROOT / "run" / "npu_fold_api" / "jobs"
AA = set("ACDEFGHIKLMNPQRSTVWY")

_queue: list[str] = []
_queue_lock = threading.Lock()
_wake = threading.Event()
_worker_started = False


class ChainIn(BaseModel):
    id: str = Field(min_length=1, max_length=4)
    sequence: str = Field(min_length=5)


class FoldIn(BaseModel):
    sequences: list[ChainIn] = Field(min_length=1)
    use_msa_server: bool = True
    recycling_steps: int = Field(default=3, ge=0, le=20)
    sampling_steps: int = Field(default=200, ge=1, le=1000)
    diffusion_samples: int = Field(default=1, ge=1, le=5)


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _job_dir(job_id: str) -> Path:
    return JOBS_ROOT / job_id


def _state_path(job_id: str) -> Path:
    return _job_dir(job_id) / "state.json"


def _read_state(job_id: str) -> dict:
    path = _state_path(job_id)
    if not path.is_file():
        raise HTTPException(404, "任务不存在")
    return json.loads(path.read_text(encoding="utf-8"))


def _write_state(job_id: str, state: dict) -> None:
    path = _state_path(job_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def build_yaml(body: FoldIn) -> str:
    seen: set[str] = set()
    lines = ["version: 1", "sequences:"]
    for chain in body.sequences:
        chain_id = chain.id.strip()
        if not chain_id.isalnum():
            raise HTTPException(400, f"链名只能是字母和数字: {chain.id}")
        if chain_id in seen:
            raise HTTPException(400, f"链名重复: {chain_id}")
        seen.add(chain_id)
        seq = "".join(chain.sequence.split()).upper()
        bad = sorted(set(seq) - AA)
        if bad:
            raise HTTPException(400, f"链 {chain_id} 含有非法氨基酸: {''.join(bad)}")
        lines.append("  - protein:")
        lines.append(f"      id: {chain_id}")
        lines.append(f"      sequence: {seq}")
    return "\n".join(lines) + "\n"


def _flag(value: bool) -> str:
    return "1" if value else "0"


def run_submit(job_id: str, body: FoldIn) -> subprocess.CompletedProcess:
    """调用现有提交脚本。测试时可以换成假的运行函数。"""
    job_dir = _job_dir(job_id)
    yaml_path = job_dir / "input.yaml"
    out_dir = job_dir / "output"
    out_dir.mkdir(parents=True, exist_ok=True)
    env = os.environ.copy()
    env["NPU_SSH_HOST"] = env.get("NPU_SSH_HOST") or env.get("BOLTZ_NPU_SSH_HOST") or "npu-3"
    env["USE_MSA_SERVER"] = _flag(body.use_msa_server)
    env["RECYCLING_STEPS"] = str(body.recycling_steps)
    env["SAMPLING_STEPS"] = str(body.sampling_steps)
    env["DIFFUSION_SAMPLES"] = str(body.diffusion_samples)
    env["MAX_PARALLEL_SAMPLES"] = "1"
    env["MAX_MSA_SEQS"] = "8192"
    env["SUBSAMPLE_MSA"] = "0"
    env["NUM_SUBSAMPLED_MSA"] = "1024"
    env["DRY_RUN"] = "0"
    cmd = [
        "bash",
        str(SUBMIT_SH),
        "--job-id",
        f"api_{job_id}",
        "--yaml",
        str(yaml_path),
        "--device",
        "auto",
        "--local-out",
        str(out_dir),
    ]
    return subprocess.run(cmd, capture_output=True, text=True, env=env, check=False)


def find_structure(job_id: str) -> Path | None:
    out_dir = _job_dir(job_id) / "output"
    if not out_dir.is_dir():
        return None
    preferred = sorted(out_dir.rglob("*_model_0.cif"))
    if preferred:
        return preferred[0]
    cifs = sorted(out_dir.rglob("*.cif"))
    return cifs[0] if cifs else None


def _execute(job_id: str, runner) -> None:
    state = _read_state(job_id)
    state["status"] = "running"
    state["started_at"] = _now()
    _write_state(job_id, state)
    body = FoldIn.model_validate(state["request"])
    try:
        proc = runner(job_id, body)
    except OSError as exc:
        state["status"] = "failed"
        state["finished_at"] = _now()
        state["error"] = f"启动提交脚本失败: {exc}"
        _write_state(job_id, state)
        return
    log = "\n".join(filter(None, [proc.stdout, proc.stderr]))
    (_job_dir(job_id) / "run.log").write_text(log, encoding="utf-8")
    state["finished_at"] = _now()
    state["returncode"] = proc.returncode
    if proc.returncode == 0 and find_structure(job_id):
        state["status"] = "done"
        state["error"] = None
    else:
        state["status"] = "failed"
        tail = log.strip()[-500:]
        state["error"] = tail or f"远程退出码 {proc.returncode}"
    _write_state(job_id, state)


def _worker(runner) -> None:
    while True:
        _wake.wait()
        while True:
            with _queue_lock:
                if not _queue:
                    _wake.clear()
                    break
                job_id = _queue.pop(0)
            _execute(job_id, runner)


def enqueue(job_id: str) -> None:
    global _worker_started
    with _queue_lock:
        _queue.append(job_id)
        if not _worker_started:
            threading.Thread(target=_worker, args=(RUNNER,), name="npu-fold-api", daemon=True).start()
            _worker_started = True
    _wake.set()


RUNNER = run_submit

app = FastAPI(title="NPU fold API", version="0.1.0")


@app.get("/v1/health")
def health() -> dict:
    return {"status": "ok"}


@app.post("/v1/fold", status_code=202)
def create_fold(body: FoldIn) -> dict:
    yaml_text = build_yaml(body)
    job_id = uuid.uuid4().hex
    job_dir = _job_dir(job_id)
    job_dir.mkdir(parents=True, exist_ok=True)
    (job_dir / "input.yaml").write_text(yaml_text, encoding="utf-8")
    state = {
        "id": job_id,
        "status": "queued",
        "created_at": _now(),
        "request": body.model_dump(),
        "error": None,
    }
    _write_state(job_id, state)
    enqueue(job_id)
    return {"id": job_id, "status": "queued"}


@app.get("/v1/fold/{job_id}")
def get_fold(job_id: str) -> dict:
    state = _read_state(job_id)
    return {
        "id": state["id"],
        "status": state["status"],
        "created_at": state.get("created_at"),
        "started_at": state.get("started_at"),
        "finished_at": state.get("finished_at"),
        "error": state.get("error"),
    }


@app.get("/v1/fold/{job_id}/structure")
def get_structure(job_id: str):
    state = _read_state(job_id)
    if state["status"] != "done":
        raise HTTPException(409, "结构还没好")
    path = find_structure(job_id)
    if path is None:
        raise HTTPException(404, "没有找到结构文件")
    return FileResponse(path, media_type="chemical/x-mmcif", filename=path.name)


def main() -> None:
    import uvicorn

    uvicorn.run(app, host="127.0.0.1", port=8776, log_level="info")


if __name__ == "__main__":
    main()

"""Structure prediction task."""

from __future__ import annotations

import fcntl
import json
import os

from celery.signals import worker_init
from sqlalchemy.orm import Session

from app.common.job_paths import job_output_dir, write_job_info
from app.core.config import ROOT
from boltz_runner import fold_sequences as boltz_fold_sequences, parse_fasta_text
from worker.fold_singleton import ensure_single_fold_worker
from worker.task_runtime import (
    Job,
    JobStatus,
    Path,
    SessionLocal,
    User,
    celery_app,
    settings,
    utcnow,
)


# 一张卡大约三分钟。240 次、每次约 30 秒，能盖住卡被占满的两小时，而不是把任务记成永久失败。
NPU_BUSY_MAX_RETRIES = 240
NPU_BUSY_RETRY_SECONDS = 30


def npu_is_busy(error: str | None) -> bool:
    """远程脚本抢不到 NPU 锁时退出码是 75。"""
    text = error or ""
    return "远程退出码: 75" in text or "NPU 都在忙" in text


def fold_already_running(error: str | None) -> bool:
    """同一条远程任务已经占着卡时退出码是 76，不能当成失败。"""
    text = error or ""
    return "远程退出码: 76" in text or "任务已在运行" in text


def try_lock_fold_job(job_id: str) -> int | None:
    """同一条折叠任务只允许一个 worker 真正去跑。锁随进程退出释放。"""
    safe = "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in job_id)[:80] or "job"
    path = ROOT / "logs" / "fold-jobs" / f"{safe}.lock"
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_CREAT | os.O_RDWR, 0o644)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        os.close(fd)
        return None
    os.ftruncate(fd, 0)
    os.write(fd, f"{os.getpid()}\n".encode())
    return fd


def release_fold_job_lock(fd: int | None) -> None:
    if fd is None:
        return
    try:
        fcntl.flock(fd, fcntl.LOCK_UN)
    finally:
        os.close(fd)


@worker_init.connect
def _lock_fold_worker_on_startup(sender=None, **kwargs) -> None:
    ensure_single_fold_worker(sender=sender)


def _append_fold_error(job: Job, message: str) -> None:
    """把失败记到 logs/fold-errors.log，不依赖 Celery 那份总日志还在不在。"""
    import fcntl
    from datetime import datetime, timezone

    path = ROOT / "logs" / "fold-errors.log"
    path.parent.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    text = (message or "").strip() or "unknown error"
    block = (
        f"{stamp} job={job.id} name={job.name or ''} batch={job.batch_id or ''} "
        f"engine={job.engine}\n{text}\n---\n"
    )
    with path.open("a", encoding="utf-8") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        try:
            handle.write(block)
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)


def _needs_pdockq(job: Job) -> bool:
    """Recompute when missing or stuck at 0 (ESMFold subprocess often wrote 0 before worker fix)."""
    if len(job.chains_json or {}) <= 1:
        return False
    return job.pdockq is None or job.pdockq == 0.0


def _ensure_pdockq(work_dir: Path, job: Job) -> None:
    """Compute pDockQ in the worker env (has gemmi); ESMFold subprocess lacks it."""
    if not _needs_pdockq(job):
        return
    try:
        from pdockq_runner import compute_pdockq_from_boltz_dir

        pq = compute_pdockq_from_boltz_dir(work_dir)
        if pq.pdockq is None and pq.pdockq2 is None:
            return
        if pq.pdockq is not None:
            job.pdockq = pq.pdockq
        if pq.pdockq2 is not None:
            job.pdockq2 = pq.pdockq2
        metrics_path = work_dir / "metrics.json"
        if metrics_path.is_file() and job.pdockq is not None:
            payload = json.loads(metrics_path.read_text(encoding="utf-8"))
            payload["pdockq"] = job.pdockq
            if job.pdockq2 is not None:
                payload["pdockq2"] = job.pdockq2
            if job.confidence_score is None:
                iptm = payload.get("iptm", job.iptm)
                ptm = payload.get("ptm", job.ptm)
                n_chains = len(job.chains_json or {})
                if n_chains <= 1 or payload.get("has_interface") is False:
                    if ptm is not None:
                        job.confidence_score = float(ptm)
                        payload["confidence_score"] = job.confidence_score
                elif iptm is not None and ptm is not None:
                    job.confidence_score = 0.8 * float(iptm) + 0.2 * float(ptm)
                    payload["confidence_score"] = job.confidence_score
                elif iptm is not None:
                    job.confidence_score = float(iptm)
                    payload["confidence_score"] = job.confidence_score
            metrics_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    except Exception:
        pass


def _run_structure_fold(job: Job, seqs: dict[str, str], work_dir: Path):
    common = {
        "seqs": seqs,
        "out_root": settings.boltz2_out_root,
        "job_id": work_dir.name,
        "skip_if_done": False,
    }
    params = job.params_json or {}
    if job.engine == "esmfold2":
        from esmfold_runner import fold_sequences as esmfold_fold_sequences

        return esmfold_fold_sequences(
            **common,
            num_loops=params.get("num_loops"),
            num_sampling_steps=params.get("num_sampling_steps"),
            num_diffusion_samples=params.get("num_diffusion_samples"),
            seed=params.get("seed"),
        )
    return boltz_fold_sequences(
        **common,
        use_msa_server=bool(params.get("use_msa_server", job.use_msa_server)),
        recycling_steps=int(params.get("recycling_steps", 3)),
        sampling_steps=int(params.get("sampling_steps", 200)),
        diffusion_samples=int(params.get("diffusion_samples", 1)),
        max_parallel_samples=params.get("max_parallel_samples", 5),
        step_scale=params.get("step_scale"),
        seed=params.get("seed"),
        output_format=str(params.get("output_format") or "mmcif"),
        model=str(params.get("model") or "boltz2"),
        method=params.get("method"),
        use_potentials=bool(params.get("use_potentials", False)),
        msa_pairing_strategy=str(params.get("msa_pairing_strategy") or "greedy"),
        max_msa_seqs=int(params.get("max_msa_seqs", 8192)),
        subsample_msa=bool(params.get("subsample_msa", False)),
        num_subsampled_msa=int(params.get("num_subsampled_msa", 1024)),
        write_full_pae=bool(params.get("write_full_pae", False)),
        write_full_pde=bool(params.get("write_full_pde", False)),
        write_embeddings=bool(params.get("write_embeddings", False)),
        write_pdb=False,
        yaml_text=params.get("input_yaml"),
    )


@celery_app.task(bind=True, name="worker.tasks.run_fold_job", max_retries=5)
def run_fold_job(self, job_id: str) -> dict:
    lock_fd = try_lock_fold_job(job_id)
    if lock_fd is None:
        return {"job_id": job_id, "status": "already_running"}
    db: Session | None = None
    try:
        db = SessionLocal()
        job = db.get(Job, job_id)
        if not job:
            if self.request.retries < self.max_retries:
                raise self.retry(countdown=2, exc=RuntimeError(f"job not found yet: {job_id}"))
            return {"error": "job not found"}
        if job.status == JobStatus.cancelled.value:
            return {"status": "cancelled"}

        job.status = JobStatus.running.value
        job.started_at = utcnow()
        job.celery_task_id = self.request.id
        db.commit()

        seqs = parse_fasta_text(job.fasta_text)
        user = db.get(User, job.user_id)
        work_dir = job_output_dir(settings.boltz2_out_root, job.name, job.id, job.chains_json)
        job.work_dir = str(work_dir)
        db.commit()

        write_job_info(
            work_dir,
            job_id=job.id,
            name=job.name,
            username=user.username if user else None,
            status=job.status,
            chains_json=job.chains_json,
            engine=job.engine,
            created_at=job.created_at,
            started_at=job.started_at,
        )

        result = _run_structure_fold(job, seqs, work_dir)

        job.finished_at = utcnow()
        job.runtime_seconds = result.seconds

        if result.status == "ok":
            job.status = JobStatus.done.value
            job.iptm = result.iptm
            job.ptm = result.ptm
            if len(job.chains_json or {}) <= 1 or result.num_chains <= 1:
                job.iptm = None
            job.confidence_score = result.confidence_score
            if job.iptm is None and job.ptm is not None and job.confidence_score is None:
                job.confidence_score = job.ptm
            job.complex_plddt = result.complex_plddt
            job.pdockq = result.pdockq
            job.pdockq2 = result.pdockq2
            job.structure_path = result.pred_cif or result.pred_pdb
            job.error_message = None
            _ensure_pdockq(work_dir, job)

            metrics_path = work_dir / "metrics.json"
            if metrics_path.is_file():
                try:
                    metrics = json.loads(metrics_path.read_text(encoding="utf-8"))
                    job.results_json = {
                        **(job.results_json or {}),
                        "has_interface": metrics.get("has_interface"),
                        "n_samples": metrics.get("n_samples"),
                        "selected_model": metrics.get("selected_model"),
                        "iptm_median": metrics.get("iptm_median"),
                        "iptm_max": metrics.get("iptm_max"),
                        "samples": metrics.get("samples"),
                    }
                except json.JSONDecodeError:
                    pass

            params = job.params_json or {}
            ref_path = params.get("reference_pdb")
            if params.get("compute_dockq") and ref_path and result.pred_cif:
                try:
                    from dockq_runner import cif_to_pdb, dockq_score

                    pred_pdb = work_dir / "pred.pdb"
                    cif_to_pdb(Path(result.pred_cif), pred_pdb)
                    dq = dockq_score(pred_pdb, Path(ref_path))
                    job.dockq = dq.get("dockq")
                    if dq.get("dockq") is None and dq.get("error"):
                        job.error_message = f"DockQ failed: {dq['error'][:500]}"
                except Exception as exc:
                    job.error_message = f"DockQ failed: {exc}"[:800]
        elif npu_is_busy(result.error) and self.request.retries < NPU_BUSY_MAX_RETRIES:
            job.status = JobStatus.queued.value
            job.error_message = "NPU 正忙，稍后重试"
            job.finished_at = None
            db.commit()
            write_job_info(
                work_dir,
                job_id=job.id,
                name=job.name,
                username=user.username if user else None,
                status=job.status,
                chains_json=job.chains_json,
                engine=job.engine,
                created_at=job.created_at,
                started_at=job.started_at,
                error_message=job.error_message,
            )
            raise self.retry(
                countdown=NPU_BUSY_RETRY_SECONDS + (self.request.retries % 8) * 3,
                max_retries=NPU_BUSY_MAX_RETRIES,
                exc=RuntimeError("NPU busy"),
            )
        elif fold_already_running(result.error):
            return {"job_id": job_id, "status": "already_running"}
        else:
            job.status = JobStatus.failed.value
            job.error_message = (result.error or "unknown error")[:8000]
            _append_fold_error(job, job.error_message or "")

        if not db.get(Job, job_id):
            return {"job_id": job_id, "status": "deleted"}

        write_job_info(
            work_dir,
            job_id=job.id,
            name=job.name,
            username=user.username if user else None,
            status=job.status,
            chains_json=job.chains_json,
            engine=job.engine,
            created_at=job.created_at,
            started_at=job.started_at,
            finished_at=job.finished_at,
            iptm=job.iptm,
            ptm=job.ptm,
            confidence_score=job.confidence_score,
            complex_plddt=job.complex_plddt,
            pdockq=job.pdockq,
            pdockq2=job.pdockq2,
            runtime_seconds=job.runtime_seconds,
            error_message=job.error_message,
        )
        if job.pdockq is not None or job.pdockq2 is not None or job.dockq is not None:
            payload = json.loads((work_dir / "job_info.json").read_text(encoding="utf-8"))
            if job.pdockq is not None:
                payload["pdockq"] = job.pdockq
            if job.pdockq2 is not None:
                payload["pdockq2"] = job.pdockq2
            if job.dockq is not None:
                payload["dockq"] = job.dockq
            (work_dir / "job_info.json").write_text(
                json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
            )

        db.commit()
        return {"job_id": job_id, "status": job.status}

    except Exception as exc:
        from celery.exceptions import Ignore, Retry

        if isinstance(exc, (Retry, Ignore)):
            raise
        if db is not None and (job := db.get(Job, job_id)):
            job.status = JobStatus.failed.value
            job.error_message = str(exc)[:8000]
            job.finished_at = utcnow()
            _append_fold_error(job, job.error_message or "")
            db.commit()
        raise
    finally:
        release_fold_job_lock(lock_fd)
        if db is not None:
            db.close()

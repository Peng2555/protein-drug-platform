"""VHH panel batch jobs: one target × many heavy chains."""

from __future__ import annotations

import base64
import io
import re
import sys
import zipfile
from pathlib import Path

from fastapi import APIRouter, Depends, File, HTTPException, Query, Response, UploadFile, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.database import get_db
from app.core.dependencies import get_current_user
from app.common.job_paths import remove_job_outputs
from app.modules.fold.service import create_and_queue_job, dispatch_job, sequence_hash
from app.core.models import Batch, Job, JobStatus, User
from app.schemas import (
    AntibodyOnlyCreate,
    AntibodyParseOut,
    AntibodyParseRow,
    BatchDetailOut,
    BatchJobOut,
    BatchJobsListOut,
    BatchListOut,
    HeavyCsvParseOut,
    HeavyCsvParseRow,
    HeavyCsvParseB64,
    VhhPanelCreate,
    VhhPanelCreateOut,
)
from app.common.csv_decode import (
    decode_upload_bytes,
    format_heavy_chain_display,
    parse_heavy_chain_text,
)
from app.common.antibody_only import (
    AntibodySpec,
    format_antibody_display,
    parse_antibody_text,
    prepare_antibody_only_jobs,
)
from app.common.batch_common import batch_out
from app.modules.fold.access import (
    FOLD_BATCH_TYPES,
    owned_fold_batch,
    readable_fold_batch,
    usernames_for,
)
from app.modules.fold.samples import list_fold_samples
from app.common.vhh_panel import HeavyChainSpec, prepare_panel_jobs

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts"))
from boltz_runner import parse_fasta_text, validate_boltz_chain_ids

router = APIRouter(prefix="/api/batches", tags=["batches"])


def _batch_job_out(job: Job) -> BatchJobOut:
    out = BatchJobOut.model_validate(job)
    if len(job.chains_json or {}) <= 1:
        out.iptm = None
    return out


def _parse_heavy_csv_bytes(raw: bytes, filename: str) -> HeavyCsvParseOut:
    if len(raw) > 10 * 1024 * 1024:
        raise HTTPException(400, "文件过大（最大 10MB）")
    try:
        text, encoding = decode_upload_bytes(raw, filename)
        rows, fmt = parse_heavy_chain_text(text)
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(400, f"文件解析失败: {exc}") from exc
    display = format_heavy_chain_display(rows, fmt) if rows else text
    return HeavyCsvParseOut(
        text=display,
        encoding=encoding,
        format=fmt,
        rows=[HeavyCsvParseRow(id=hid, sequence=seq) for hid, seq in rows],
        row_count=len(rows),
    )


@router.post("/parse-heavy-csv", response_model=HeavyCsvParseOut)
async def parse_heavy_csv_upload(file: UploadFile = File(...)):
    raw = await file.read()
    return _parse_heavy_csv_bytes(raw, file.filename or "")


@router.post("/parse-heavy-csv-b64", response_model=HeavyCsvParseOut)
def parse_heavy_csv_b64(body: HeavyCsvParseB64):
    try:
        raw = base64.b64decode(body.content_b64, validate=True)
    except Exception as exc:
        raise HTTPException(400, "文件内容无效") from exc
    return _parse_heavy_csv_bytes(raw, body.filename)


@router.post("/vhh-panel", response_model=VhhPanelCreateOut, status_code=status.HTTP_201_CREATED)
def create_vhh_panel(body: VhhPanelCreate, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    heavy_chains = [HeavyChainSpec(id=hc.id, sequence=hc.sequence) for hc in body.heavy_chains]

    batch_name, target, job_specs, skipped = prepare_panel_jobs(
        batch_name=body.batch_name,
        target_name=body.target.name,
        target_chain_id=body.target.chain_id,
        target_sequence=body.target.sequence,
        heavy_chain_id=body.heavy_chain_id,
        heavy_chains=heavy_chains,
    )

    if body.engine == "boltz2":
        try:
            validate_boltz_chain_ids({target.chain_id: target.sequence, body.heavy_chain_id: "A"})
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc

    from app.core.quota import enforce_user_job_quota

    enforce_user_job_quota(db, user.id, incoming=len(job_specs), is_batch=True)

    boltz_dump = body.boltz_params.model_dump() if body.engine == "boltz2" and body.boltz_params else None
    if body.engine == "boltz2":
        if boltz_dump is None:
            boltz_dump = {"use_msa_server": body.use_msa_server}
        use_msa = bool(boltz_dump.get("use_msa_server", body.use_msa_server))
    else:
        use_msa = False

    batch = Batch(
        user_id=user.id,
        name=batch_name,
        batch_type="vhh_panel",
        target_name=target.name,
        target_chain_id=target.chain_id,
        target_sequence=target.sequence,
        heavy_chain_id=body.heavy_chain_id,
        heavy_chain_count=len(job_specs),
        use_msa_server=use_msa,
    )
    db.add(batch)
    db.flush()

    job_ids: list[str] = []
    pending_jobs: list[Job] = []
    for job_name, hid, fasta_text in job_specs:
        seqs = parse_fasta_text(fasta_text)
        job = create_and_queue_job(
            db,
            user_id=user.id,
            name=job_name,
            fasta_text=fasta_text,
            chains_json={k: len(v) for k, v in seqs.items()},
            total_length=sum(len(v) for v in seqs.values()),
            seq_hash=sequence_hash(seqs),
            use_msa_server=use_msa,
            batch_id=batch.id,
            heavy_chain_id=hid,
            skip_running_limit=True,
            engine=body.engine,
            boltz_params=boltz_dump if body.engine == "boltz2" else None,
            esmfold_params=body.esmfold_params.model_dump() if body.engine == "esmfold2" and body.esmfold_params else None,
            defer_dispatch=True,
        )
        pending_jobs.append(job)
        job_ids.append(job.id)

    db.commit()
    for job in pending_jobs:
        dispatch_job(db, job)
    db.commit()
    db.refresh(batch)
    return VhhPanelCreateOut(
        batch=batch_out(batch, db),
        job_ids=job_ids,
        skipped_duplicates=skipped,
    )


@router.post("/antibody-only", response_model=VhhPanelCreateOut, status_code=status.HTTP_201_CREATED)
def create_antibody_only(body: AntibodyOnlyCreate, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    antibodies = [
        AntibodySpec(
            id=ab.id,
            heavy=ab.heavy,
            light=(ab.light.strip() if ab.light and ab.light.strip() else None),
        )
        for ab in body.antibodies
    ]
    batch_name, job_specs, skipped = prepare_antibody_only_jobs(
        batch_name=body.batch_name,
        antibodies=antibodies,
        heavy_chain_id=body.heavy_chain_id,
        light_chain_id=body.light_chain_id,
    )

    if body.engine == "boltz2":
        try:
            sample = {body.heavy_chain_id: "A"}
            if any(ab.light for ab in antibodies):
                sample[body.light_chain_id] = "A"
            validate_boltz_chain_ids(sample)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc

    from app.core.quota import enforce_user_job_quota

    enforce_user_job_quota(db, user.id, incoming=len(job_specs), is_batch=True)

    boltz_dump = body.boltz_params.model_dump() if body.engine == "boltz2" and body.boltz_params else None
    if body.engine == "boltz2":
        if boltz_dump is None:
            boltz_dump = {"use_msa_server": body.use_msa_server}
        use_msa = bool(boltz_dump.get("use_msa_server", body.use_msa_server))
    else:
        use_msa = False

    batch = Batch(
        user_id=user.id,
        name=batch_name,
        batch_type="antibody_only",
        target_name="",
        target_chain_id="",
        target_sequence="",
        heavy_chain_id=body.heavy_chain_id,
        heavy_chain_count=len(job_specs),
        use_msa_server=use_msa,
    )
    db.add(batch)
    db.flush()

    job_ids: list[str] = []
    pending_jobs: list[Job] = []
    for job_name, hid, fasta_text in job_specs:
        seqs = parse_fasta_text(fasta_text)
        job = create_and_queue_job(
            db,
            user_id=user.id,
            name=job_name,
            fasta_text=fasta_text,
            chains_json={k: len(v) for k, v in seqs.items()},
            total_length=sum(len(v) for v in seqs.values()),
            seq_hash=sequence_hash(seqs),
            use_msa_server=use_msa,
            batch_id=batch.id,
            heavy_chain_id=hid,
            skip_running_limit=True,
            engine=body.engine,
            boltz_params=boltz_dump if body.engine == "boltz2" else None,
            esmfold_params=body.esmfold_params.model_dump() if body.engine == "esmfold2" and body.esmfold_params else None,
            defer_dispatch=True,
        )
        pending_jobs.append(job)
        job_ids.append(job.id)

    db.commit()
    for job in pending_jobs:
        dispatch_job(db, job)
    db.commit()
    db.refresh(batch)
    return VhhPanelCreateOut(
        batch=batch_out(batch, db),
        job_ids=job_ids,
        skipped_duplicates=skipped,
    )


def _parse_antibody_bytes(raw: bytes, filename: str) -> AntibodyParseOut:
    if len(raw) > 10 * 1024 * 1024:
        raise HTTPException(400, "文件过大（最大 10MB）")
    try:
        text, encoding = decode_upload_bytes(raw, filename)
        rows, fmt = parse_antibody_text(text)
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(400, f"文件解析失败: {exc}") from exc
    display = format_antibody_display(rows, fmt) if rows else text
    return AntibodyParseOut(
        text=display,
        encoding=encoding,
        format=fmt,
        rows=[AntibodyParseRow(id=ab.id, heavy=ab.heavy, light=ab.light) for ab in rows],
        row_count=len(rows),
    )


@router.post("/parse-antibody-csv", response_model=AntibodyParseOut)
async def parse_antibody_csv_upload(file: UploadFile = File(...)):
    raw = await file.read()
    return _parse_antibody_bytes(raw, file.filename or "")


@router.post("/parse-antibody-csv-b64", response_model=AntibodyParseOut)
def parse_antibody_csv_b64(body: HeavyCsvParseB64):
    try:
        raw = base64.b64decode(body.content_b64, validate=True)
    except Exception as exc:
        raise HTTPException(400, "文件内容无效") from exc
    return _parse_antibody_bytes(raw, body.filename)


@router.get("", response_model=BatchListOut)
def list_batches(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
):
    scope = [Batch.batch_type.in_(FOLD_BATCH_TYPES)]
    if not user.is_admin:
        scope.append(Batch.user_id == user.id)
    total = (
        db.scalar(
            select(func.count())
            .select_from(Batch)
            .where(*scope)
        )
        or 0
    )
    rows = db.scalars(
        select(Batch)
        .where(*scope)
        .order_by(Batch.created_at.desc())
        .limit(limit)
        .offset(offset)
    ).all()
    names = usernames_for(db, {item.user_id for item in rows})
    return BatchListOut(
        items=[batch_out(item, db, owner_username=names.get(item.user_id)) for item in rows],
        total=total,
    )


@router.get("/{batch_id}", response_model=BatchDetailOut)
def get_batch(batch_id: str, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    batch = readable_fold_batch(user, db.get(Batch, batch_id))
    owner = usernames_for(db, {batch.user_id}).get(batch.user_id)
    base = batch_out(batch, db, owner_username=owner)
    return BatchDetailOut(
        **base.model_dump(),
        target_sequence=batch.target_sequence,
    )


def _zip_seq_dir(raw: str, used: set[str], job_id: str) -> str:
    base = re.sub(r"[^\w.\-]+", "_", (raw or "").strip(), flags=re.UNICODE).strip("._")[:80]
    name = base or "structure"
    if name in used:
        name = f"{name}_{job_id[:8]}"
    used.add(name)
    return name


@router.get("/{batch_id}/structures.zip")
def download_batch_structures(
    batch_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    from app.common.zip_stream import build_temp_zip_response

    batch = readable_fold_batch(user, db.get(Batch, batch_id))

    jobs = db.scalars(
        select(Job)
        .where(Job.batch_id == batch_id, Job.status == JobStatus.done.value)
        .order_by(Job.created_at)
    ).all()

    def _iter_entries():
        used: set[str] = set()
        for job in jobs:
            folder = _zip_seq_dir(job.heavy_chain_id or job.name or job.id, used, job.id)
            samples = list_fold_samples(job)
            for row in samples:
                src = Path(row["cif"])
                tag = "_best" if row.get("is_selected") else ""
                yield src, f"{folder}/model_{row['index']}{tag}.cif"

    safe = re.sub(r"[^\w.\-]+", "_", batch.name)[:80] or "batch"
    return build_temp_zip_response(
        _iter_entries(),
        filename=f"{safe}_structures.zip",
        empty_detail="批次中还没有可下载的结构（需至少一条已完成）",
    )


@router.get("/{batch_id}/jobs", response_model=BatchJobsListOut)
def list_batch_jobs(
    batch_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0),
    status: str | None = Query(default=None, description="Filter: done, running, queued, failed"),
):
    batch = readable_fold_batch(user, db.get(Batch, batch_id))
    owner = usernames_for(db, {batch.user_id}).get(batch.user_id)

    q = select(Job).where(Job.batch_id == batch_id)
    count_q = select(func.count()).select_from(Job).where(Job.batch_id == batch_id)
    if status:
        q = q.where(Job.status == status)
        count_q = count_q.where(Job.status == status)

    total = db.scalar(count_q) or 0
    jobs = db.scalars(
        q.order_by(Job.iptm.desc().nullslast(), Job.created_at).limit(limit).offset(offset)
    ).all()
    items = []
    for item in jobs:
        out = _batch_job_out(item)
        out.owner_username = owner
        items.append(out)
    return BatchJobsListOut(
        items=items,
        total=total,
        limit=limit,
        offset=offset,
    )


@router.delete("/{batch_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_batch(batch_id: str, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    batch = owned_fold_batch(user, db.get(Batch, batch_id))

    jobs = db.scalars(select(Job).where(Job.batch_id == batch_id)).all()
    from app.core.celery import celery_app

    for job in jobs:
        if job.status in (JobStatus.queued.value, JobStatus.running.value):
            job.status = JobStatus.cancelled.value
            if job.celery_task_id:
                celery_app.control.revoke(job.celery_task_id, terminate=True, signal="SIGTERM")
        remove_job_outputs(
            settings.boltz2_out_root,
            job.id,
            job.name,
            job.chains_json,
            job.work_dir,
        )
        db.delete(job)

    db.delete(batch)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)

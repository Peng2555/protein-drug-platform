"""Disk-backed streaming ZIP responses to avoid holding large archives in worker RAM."""

from __future__ import annotations

import os
import tempfile
import zipfile
from pathlib import Path
from typing import Iterable

from fastapi import HTTPException
from fastapi.responses import FileResponse
from starlette.background import BackgroundTask

from app.common.job_paths import attachment_content_disposition
from app.core.config import ROOT


def _safe_unlink(path: Path) -> None:
    try:
        path.unlink(missing_ok=True)
    except OSError:
        pass


def build_temp_zip_response(
    entries: Iterable[tuple[Path, str]],
    *,
    filename: str,
    empty_detail: str = "没有可下载的文件",
    temp_dir: Path | None = None,
) -> FileResponse:
    """Write ZIP entries to a temp file under run/tmp and stream it via FileResponse.

    Temp file is automatically deleted by Starlette's BackgroundTask after the response finishes.
    """
    base_tmp = temp_dir or (ROOT / "run" / "tmp")
    base_tmp.mkdir(parents=True, exist_ok=True)

    fd, raw_path = tempfile.mkstemp(prefix="boltzfold_", suffix=".zip", dir=str(base_tmp))
    os.close(fd)
    tmp_path = Path(raw_path)

    packed = 0
    try:
        with zipfile.ZipFile(tmp_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            for src, arcname in entries:
                if not src.is_file():
                    continue
                zf.write(src, arcname=arcname)
                packed += 1
        if packed == 0:
            _safe_unlink(tmp_path)
            raise HTTPException(404, empty_detail)
    except Exception:
        _safe_unlink(tmp_path)
        raise

    return FileResponse(
        path=tmp_path,
        media_type="application/zip",
        headers={"Content-Disposition": attachment_content_disposition(filename)},
        background=BackgroundTask(_safe_unlink, tmp_path),
    )

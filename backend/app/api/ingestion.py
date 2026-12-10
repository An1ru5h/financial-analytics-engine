from fastapi.concurrency import run_in_threadpool
from fastapi import APIRouter, UploadFile, File, Depends, Form, HTTPException
from sqlalchemy.orm import Session
from app.db.session import get_db, engine as app_engine
from app.db import models
from app.core.auth import get_current_user
from app.ingestion.loader import load_tabular, physical_table_name
from app.api.datasets import _default_role
from app.core.config import settings
from typing import Optional
import uuid

router = APIRouter(prefix="/api/ingestion", tags=["ingestion"])


async def _read_upload_capped(file: UploadFile) -> bytes:
    """Read the upload in chunks and abort as soon as it crosses the limit,
    instead of buffering an arbitrarily large body into memory first and
    only checking its size afterward."""
    limit = settings.MAX_UPLOAD_BYTES
    chunks: list = []
    total = 0
    while True:
        chunk = await file.read(1024 * 1024)
        if not chunk:
            break
        total += len(chunk)
        if total > limit:
            raise HTTPException(
                status_code=413,
                detail=f"File too large — max {limit // (1024 * 1024)}MB.",
            )
        chunks.append(chunk)
    return b"".join(chunks)


@router.post("/dataset")
async def upload_dataset(
    file: UploadFile = File(...),
    name: Optional[str] = Form(None),
    db: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    """Load a CSV/XLSX file into a new queryable dataset (a 'file' source)."""
    content = await _read_upload_capped(file)
    try:
        # Parsing and loading a large workbook is seconds of blocking work:
        # off the event loop, so other requests keep being served meanwhile.
        ds, columns, n_rows = await run_in_threadpool(register_upload, db, user, content, file.filename, name)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return {"dataset_id": ds.id, "rows_loaded": n_rows, "columns": columns}


def register_upload(db: Session, user: models.User, content: bytes, filename: str,
                    name: Optional[str] = None):
    """Load file bytes into an org-scoped table and register it as a Dataset.

    Returns (dataset, columns, row_count). Raises ValueError for unreadable files.
    """
    display = (name or filename.rsplit(".", 1)[0]).strip()
    # A unique suffix per upload: next month's "GL detail.xlsx" must not
    # replace this month's table, which earlier datasets and recipe runs
    # still point at.
    physical = f"{physical_table_name(user.org_id, display)[:54]}_{uuid.uuid4().hex[:8]}"
    columns, n_rows = load_tabular(app_engine, content, filename, physical)

    src = models.DataSource(
        org_id=user.org_id,
        name=f"{display} (file)",
        kind="file",
        config_json={"physical_name": physical, "original_filename": filename},
        status="connected",
    )
    db.add(src)
    db.flush()
    ds = models.Dataset(
        org_id=user.org_id,
        data_source_id=src.id,
        physical_name=physical,
        display_name=display or physical,
        kind="file",
        schema_snapshot_json={"columns": columns},
    )
    db.add(ds)
    db.flush()
    for c in columns:
        db.add(
            models.Field(
                dataset_id=ds.id,
                name=c["name"],
                data_type=c["type"],
                semantic_role=_default_role(c["name"], c["type"]),
                display_name=c["name"].replace("_", " ").title(),
            )
        )
    db.commit()
    return ds, columns, n_rows

# NOTE: this router used to also expose POST /upload (raw CSV -> the global,
# org-unscoped `transactions`/`budgets` tables) and POST /seed (wipe + reseed
# those same tables with synthetic data). Both predate multi-tenancy: the
# sample `transactions`/`budgets` tables have no org_id and are shared by
# every organisation's built-in "Sample Data" source (see app/engine/resolver.py).
# That made both endpoints a cross-tenant hazard — any authenticated user
# (including the AUTH_OPTIONAL local-dev fallback) could wipe or pollute the
# demo dataset every other org sees, with no ownership check at all. Neither
# endpoint is called by the frontend (uploads go through POST /dataset above,
# which is properly org-scoped via physical_table_name(org_id, ...)), so they
# were removed rather than patched. Use `python seed.py` for local reseeding.

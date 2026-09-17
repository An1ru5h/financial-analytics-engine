from fastapi import APIRouter, UploadFile, File, Depends, Form, HTTPException
from sqlalchemy.orm import Session
from app.db.session import get_db, engine as app_engine
from app.db import models
from app.core.auth import get_current_user
from app.core.client_scope import get_current_client_id
from app.ingestion.loader import load_tabular, physical_table_name
from app.api.datasets import _default_role
from app.core.config import settings
from typing import Optional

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
    client_id: int = Depends(get_current_client_id),
):
    """Load a CSV/XLSX file into a new queryable dataset (a 'file' source)."""
    display = (name or file.filename.rsplit(".", 1)[0]).strip()
    # Physical table namespacing stays org-scoped (not per-client): a
    # client-name collision within an org just creates a second physical
    # table, which is harmless, and isn't worth changing loader.py's
    # signature for.
    physical = physical_table_name(user.org_id, display)
    content = await _read_upload_capped(file)
    try:
        columns, n_rows = load_tabular(app_engine, content, file.filename, physical)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

    src = models.DataSource(
        org_id=user.org_id,
        client_id=client_id,
        name=f"{display} (file)",
        kind="file",
        config_json={"physical_name": physical, "original_filename": file.filename},
        status="connected",
    )
    db.add(src)
    db.flush()
    ds = models.Dataset(
        org_id=user.org_id,
        client_id=client_id,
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
    return {"dataset_id": ds.id, "rows_loaded": n_rows, "columns": columns}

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

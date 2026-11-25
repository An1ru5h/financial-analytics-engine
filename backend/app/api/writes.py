"""Write path for registered datasets: POST /api/datasets/{dataset_id}/write.

Read access (preview, chat, scheduled pulls) has always been "any connected
source is fair game." Writes are held to a higher bar -- refused unless the
source's owner has explicitly opted in via POST /api/sources/{id}/write-enable
-- because mutating a customer's live database is a different order of
consequence than reading from it.

Every attempt is logged to WriteAuditLog, success or failure: an audit trail
that only recorded successes would hide exactly the events (a bad batch, a
rejected write) an operator most needs to see.

Row validation/formatting is the caller's responsibility (per spec) -- this
endpoint checks authorization, mode, and a row-count ceiling, then hands the
rows to the connector as-is.
"""
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, field_validator
from sqlalchemy.orm import Session

from app.connectors.base import WRITE_MODES
from app.connectors.factory import get_connector
from app.core.auth import get_current_user
from app.db import models
from app.db.session import get_db

router = APIRouter(prefix="/api/datasets", tags=["writes"])

# A generous ceiling, not a real batching strategy -- guards against an
# accidental single request trying to shove millions of rows through one
# transaction, not against legitimate bulk loads (those should be chunked by
# the caller).
MAX_WRITE_ROWS = 5000


class WriteRequest(BaseModel):
    rows: List[Dict[str, Any]]
    mode: str = "append"
    key_columns: Optional[List[str]] = None

    @field_validator("mode")
    @classmethod
    def _check_mode(cls, v: str) -> str:
        if v not in WRITE_MODES:
            raise ValueError(f"mode must be one of {WRITE_MODES}")
        return v


@router.post("/{dataset_id}/write")
def write_dataset(
    dataset_id: int,
    req: WriteRequest,
    db: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    return perform_write(db, user, dataset_id, req.rows, req.mode, req.key_columns)


def perform_write(
    db: Session,
    user: models.User,
    dataset_id: int,
    rows: List[Dict[str, Any]],
    mode: str = "append",
    key_columns: Optional[List[str]] = None,
) -> dict:
    """The actual write: authorization, the row-count ceiling, the connector
    call, and the audit log entry. Shared by the raw write endpoint above and
    any higher-level domain endpoint (e.g. app/api/journal_entries.py) that
    wants the same guarantees without re-implementing them -- in particular,
    every write still gets logged here, success or failure, regardless of
    which route produced it.

    Callers other than the raw endpoint are still responsible for their own
    domain validation (e.g. a journal entry balancing) before calling this;
    `mode` here is not re-validated against WRITE_MODES since a caller like
    that only ever passes a mode it controls itself, not user input.
    """
    ds = _owned_dataset(db, user, dataset_id)
    src = ds.data_source
    if src is None or not src.write_enabled:
        raise HTTPException(
            status_code=403,
            detail=(
                "Writes are not enabled for this source. An organization owner can "
                "enable them via POST /api/sources/{source_id}/write-enable."
            ),
        )
    if len(rows) > MAX_WRITE_ROWS:
        raise HTTPException(
            status_code=413, detail=f"Too many rows in one request -- max {MAX_WRITE_ROWS}."
        )

    connector = get_connector(src)
    if not connector.supports_write():
        raise HTTPException(status_code=400, detail=f"'{src.kind}' sources do not support writes.")

    status_ = "success"
    error_message = None
    rows_written = 0
    try:
        result = connector.write_rows(ds.physical_name, rows, mode=mode, key_columns=key_columns)
        rows_written = result.rows_written
    except Exception as e:
        status_ = "error"
        error_message = str(e)[:2000]

    log = models.WriteAuditLog(
        org_id=user.org_id,
        user_id=user.id,
        dataset_id=ds.id,
        data_source_id=src.id,
        table_name=ds.physical_name,
        mode=mode,
        row_count=len(rows),
        status=status_,
        error_message=error_message,
    )
    db.add(log)
    db.commit()
    db.refresh(log)

    if status_ == "error":
        raise HTTPException(status_code=502, detail=f"Write failed: {error_message}")

    return {
        "success": True,
        "mode": mode,
        "rows_written": rows_written,
        "audit_log_id": log.id,
    }


def _owned_dataset(db: Session, user: models.User, dataset_id: int) -> models.Dataset:
    ds = (
        db.query(models.Dataset)
        .filter(models.Dataset.id == dataset_id, models.Dataset.org_id == user.org_id)
        .first()
    )
    if ds is None:
        raise HTTPException(status_code=404, detail="Dataset not found")
    return ds

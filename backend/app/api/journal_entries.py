"""Domain-specific write path for journal entries: POST /api/journal-entries.

This is the sample finance-skill integration -- a finance skill (e.g.
journal-entry-prep) that has already built a balanced double-entry journal
entry posts it here directly, instead of hand-flattening it into raw write
rows itself. Balance is validated here (debits == credits, every line has
exactly one side set); everything after that -- authorization,
write_enabled, the connector call, the audit log entry -- is the same
app.api.writes.perform_write() used by the raw write endpoint, so a journal
entry gets exactly the same guarantees (and shows up in the same audit
trail) as any other write.

Target dataset: an existing, write-enabled, SQL-backed Dataset whose table
already has journal_entry_id/entry_date/memo/account/debit/credit columns.
This endpoint doesn't create or migrate that table -- see
tests/test_journal_entries.py for a worked example of setting one up.

Journal entries are append-only: history is corrected with a reversing
entry, never edited or replaced in place, so `mode` is always "append" and
isn't a caller-controlled option here.
"""
import uuid
from datetime import date
from typing import List

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, field_validator, model_validator
from sqlalchemy.orm import Session

from app.api.writes import perform_write
from app.core.auth import get_current_user
from app.db import models
from app.db.session import get_db

router = APIRouter(prefix="/api/journal-entries", tags=["journal-entries"])

# A half-cent tolerance absorbs float rounding noise without letting a
# genuinely unbalanced entry (a real bug in whatever produced it) through.
_BALANCE_EPSILON = 0.005


class JournalEntryLine(BaseModel):
    account: str
    debit: float = 0.0
    credit: float = 0.0

    @field_validator("debit", "credit")
    @classmethod
    def _not_negative(cls, v: float) -> float:
        if v < 0:
            raise ValueError("debit/credit amounts cannot be negative")
        return v

    @model_validator(mode="after")
    def _exactly_one_side(self) -> "JournalEntryLine":
        if (self.debit > 0) == (self.credit > 0):
            raise ValueError(
                "each line must have exactly one of debit or credit set (not both, not neither)"
            )
        return self


class JournalEntryCreate(BaseModel):
    dataset_id: int
    entry_date: date
    memo: str = ""
    lines: List[JournalEntryLine]

    @field_validator("lines")
    @classmethod
    def _at_least_two_lines(cls, v: List[JournalEntryLine]) -> List[JournalEntryLine]:
        if len(v) < 2:
            raise ValueError("A journal entry needs at least two lines.")
        return v


@router.post("")
def create_journal_entry(
    req: JournalEntryCreate,
    db: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    total_debit = sum(line.debit for line in req.lines)
    total_credit = sum(line.credit for line in req.lines)
    if abs(total_debit - total_credit) > _BALANCE_EPSILON:
        raise HTTPException(
            status_code=400,
            detail=f"Journal entry is not balanced: debits={total_debit:.2f}, credits={total_credit:.2f}.",
        )

    journal_entry_id = str(uuid.uuid4())
    rows = [
        {
            "journal_entry_id": journal_entry_id,
            "entry_date": req.entry_date.isoformat(),
            "memo": req.memo,
            "account": line.account,
            "debit": line.debit,
            "credit": line.credit,
        }
        for line in req.lines
    ]

    result = perform_write(db, user, req.dataset_id, rows, mode="append")
    result["journal_entry_id"] = journal_entry_id
    return result

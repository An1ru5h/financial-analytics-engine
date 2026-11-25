"""Tests for the sample finance-skill integration: POST /api/journal-entries
(app/api/journal_entries.py), which validates double-entry balance and then
delegates to app.api.writes.perform_write -- the same authorization,
write_enabled gate, and audit logging as the raw write endpoint.
"""
import os
import tempfile

import pytest
from sqlalchemy import create_engine, text

from app.db import models


@pytest.fixture
def journal_dataset(db_session, make_org_owner):
    """An owned, write-enabled Dataset backed by a real sqlite table shaped
    like a GL journal line table."""
    fd, path = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    eng = create_engine(f"sqlite:///{path}")
    with eng.begin() as c:
        c.execute(
            text(
                "CREATE TABLE journal_entries ("
                "journal_entry_id TEXT, entry_date TEXT, memo TEXT, "
                "account TEXT, debit REAL, credit REAL)"
            )
        )

    owner = make_org_owner()
    src = models.DataSource(
        org_id=owner.org_id,
        name="Books",
        kind="sqlite",
        config_json={"database": path},
        status="connected",
        write_enabled=True,
    )
    db_session.add(src)
    db_session.flush()
    ds = models.Dataset(
        org_id=owner.org_id,
        data_source_id=src.id,
        physical_name="journal_entries",
        display_name="Journal Entries",
        kind="table",
    )
    db_session.add(ds)
    db_session.commit()
    db_session.refresh(ds)

    yield owner, ds, eng
    eng.dispose()
    try:
        os.remove(path)
    except (PermissionError, OSError):
        pass


def _rows(eng):
    with eng.connect() as conn:
        return [dict(r._mapping) for r in conn.execute(text("SELECT * FROM journal_entries"))]


def test_balanced_entry_is_written_and_logged(journal_dataset, authed_client, db_session):
    owner, ds, eng = journal_dataset
    api = authed_client(owner)

    resp = api.post(
        "/api/journal-entries",
        json={
            "dataset_id": ds.id,
            "entry_date": "2026-09-30",
            "memo": "Month-end accrual",
            "lines": [
                {"account": "6100", "debit": 500.0, "credit": 0},
                {"account": "2100", "debit": 0, "credit": 500.0},
            ],
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["rows_written"] == 2
    assert body["mode"] == "append"
    assert body["journal_entry_id"]

    rows = _rows(eng)
    assert len(rows) == 2
    assert {r["account"] for r in rows} == {"6100", "2100"}
    assert all(r["journal_entry_id"] == body["journal_entry_id"] for r in rows)
    assert all(r["memo"] == "Month-end accrual" for r in rows)

    log = db_session.query(models.WriteAuditLog).filter_by(id=body["audit_log_id"]).first()
    assert log is not None
    assert log.mode == "append"
    assert log.row_count == 2
    assert log.status == "success"
    assert log.user_id == owner.id


def test_unbalanced_entry_is_rejected_and_nothing_is_written(journal_dataset, authed_client):
    owner, ds, eng = journal_dataset
    api = authed_client(owner)

    resp = api.post(
        "/api/journal-entries",
        json={
            "dataset_id": ds.id,
            "entry_date": "2026-09-30",
            "lines": [
                {"account": "6100", "debit": 500.0, "credit": 0},
                {"account": "2100", "debit": 0, "credit": 400.0},
            ],
        },
    )
    assert resp.status_code == 400
    assert _rows(eng) == []


def test_entry_needs_at_least_two_lines(journal_dataset, authed_client):
    owner, ds, _ = journal_dataset
    api = authed_client(owner)
    resp = api.post(
        "/api/journal-entries",
        json={
            "dataset_id": ds.id,
            "entry_date": "2026-09-30",
            "lines": [{"account": "6100", "debit": 500.0, "credit": 0}],
        },
    )
    assert resp.status_code == 422


def test_line_cannot_have_both_debit_and_credit(journal_dataset, authed_client):
    owner, ds, _ = journal_dataset
    api = authed_client(owner)
    resp = api.post(
        "/api/journal-entries",
        json={
            "dataset_id": ds.id,
            "entry_date": "2026-09-30",
            "lines": [
                {"account": "6100", "debit": 500.0, "credit": 500.0},
                {"account": "2100", "debit": 0, "credit": 500.0},
            ],
        },
    )
    assert resp.status_code == 422


def test_line_cannot_have_neither_debit_nor_credit(journal_dataset, authed_client):
    owner, ds, _ = journal_dataset
    api = authed_client(owner)
    resp = api.post(
        "/api/journal-entries",
        json={
            "dataset_id": ds.id,
            "entry_date": "2026-09-30",
            "lines": [
                {"account": "6100", "debit": 0, "credit": 0},
                {"account": "2100", "debit": 0, "credit": 500.0},
            ],
        },
    )
    assert resp.status_code == 422


def test_negative_amounts_are_rejected(journal_dataset, authed_client):
    owner, ds, _ = journal_dataset
    api = authed_client(owner)
    resp = api.post(
        "/api/journal-entries",
        json={
            "dataset_id": ds.id,
            "entry_date": "2026-09-30",
            "lines": [
                {"account": "6100", "debit": -500.0, "credit": 0},
                {"account": "2100", "debit": 0, "credit": 500.0},
            ],
        },
    )
    assert resp.status_code == 422


def test_entry_requires_write_enabled_source(db_session, make_org_owner, authed_client):
    fd, path = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    eng = create_engine(f"sqlite:///{path}")
    with eng.begin() as c:
        c.execute(
            text(
                "CREATE TABLE journal_entries (journal_entry_id TEXT, entry_date TEXT, "
                "memo TEXT, account TEXT, debit REAL, credit REAL)"
            )
        )
    owner = make_org_owner()
    src = models.DataSource(
        org_id=owner.org_id, name="Not Enabled", kind="sqlite",
        config_json={"database": path}, status="connected", write_enabled=False,
    )
    db_session.add(src)
    db_session.flush()
    ds = models.Dataset(
        org_id=owner.org_id, data_source_id=src.id, physical_name="journal_entries",
        display_name="Journal Entries",
    )
    db_session.add(ds)
    db_session.commit()
    db_session.refresh(ds)

    api = authed_client(owner)
    resp = api.post(
        "/api/journal-entries",
        json={
            "dataset_id": ds.id,
            "entry_date": "2026-09-30",
            "lines": [
                {"account": "6100", "debit": 500.0, "credit": 0},
                {"account": "2100", "debit": 0, "credit": 500.0},
            ],
        },
    )
    assert resp.status_code == 403
    eng.dispose()
    try:
        os.remove(path)
    except (PermissionError, OSError):
        pass


def test_entry_requires_dataset_ownership(journal_dataset, make_org_owner, authed_client):
    _, ds, _ = journal_dataset
    other_owner = make_org_owner()
    api = authed_client(other_owner)
    resp = api.post(
        "/api/journal-entries",
        json={
            "dataset_id": ds.id,
            "entry_date": "2026-09-30",
            "lines": [
                {"account": "6100", "debit": 500.0, "credit": 0},
                {"account": "2100", "debit": 0, "credit": 500.0},
            ],
        },
    )
    assert resp.status_code == 404


def test_balanced_multi_line_entry_with_rounding_tolerance(journal_dataset, authed_client):
    """1/3 split three ways introduces float noise; the epsilon tolerance
    should absorb it without requiring the caller to hand-round."""
    owner, ds, eng = journal_dataset
    api = authed_client(owner)
    resp = api.post(
        "/api/journal-entries",
        json={
            "dataset_id": ds.id,
            "entry_date": "2026-09-30",
            "lines": [
                {"account": "6100", "debit": 33.33, "credit": 0},
                {"account": "6200", "debit": 33.33, "credit": 0},
                {"account": "6300", "debit": 33.34, "credit": 0},
                {"account": "2100", "debit": 0, "credit": 100.00},
            ],
        },
    )
    assert resp.status_code == 200
    assert len(_rows(eng)) == 4

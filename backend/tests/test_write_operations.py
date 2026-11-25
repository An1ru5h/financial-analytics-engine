"""Tests for write support:
  - SQLAlchemyConnector.write_rows -- append/upsert/replace, unique-constraint
    handling, and rollback-on-failure -- against a real (temp) SQLite DB
  - the write_enabled opt-in gate on DataSource
  - POST /api/datasets/{dataset_id}/write and its audit trail
  - other connectors (SampleConnector) correctly refusing writes
"""
import os
import tempfile

import pytest
from sqlalchemy import create_engine, text

from app.connectors.sample_connector import SampleConnector
from app.connectors.sqlalchemy_connector import SQLAlchemyConnector
from app.db import models

# ---------------------------------------------------------------------------
# Connector-level: SQLAlchemyConnector.write_rows
# ---------------------------------------------------------------------------


@pytest.fixture
def sqlite_db():
    fd, path = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    eng = create_engine(f"sqlite:///{path}")
    with eng.begin() as c:
        c.execute(
            text("CREATE TABLE widgets (id INTEGER PRIMARY KEY, name TEXT, qty INTEGER NOT NULL)")
        )
    yield eng, path
    eng.dispose()
    try:
        os.remove(path)
    except (PermissionError, OSError):
        pass


@pytest.fixture
def connector(sqlite_db):
    _, path = sqlite_db
    c = SQLAlchemyConnector("sqlite", {"database": path}, None)
    yield c
    if c._engine is not None:
        c._engine.dispose()
    if c._write_engine is not None:
        c._write_engine.dispose()


def _rows(eng, table="widgets", order_by="id"):
    with eng.connect() as conn:
        return list(conn.execute(text(f"SELECT * FROM {table} ORDER BY {order_by}")))


def test_append_inserts_all_rows(sqlite_db, connector):
    eng, _ = sqlite_db
    result = connector.write_rows(
        "widgets", [{"id": 1, "name": "a", "qty": 1}, {"id": 2, "name": "b", "qty": 2}], mode="append"
    )
    assert result.ok is True
    assert result.rows_written == 2
    assert _rows(eng) == [(1, "a", 1), (2, "b", 2)]


def test_upsert_auto_detects_primary_key(sqlite_db, connector):
    eng, _ = sqlite_db
    connector.write_rows("widgets", [{"id": 1, "name": "a", "qty": 1}], mode="append")

    result = connector.write_rows(
        "widgets",
        [{"id": 1, "name": "a-updated", "qty": 99}, {"id": 2, "name": "b", "qty": 2}],
        mode="upsert",
    )
    assert result.rows_written == 2
    assert _rows(eng) == [(1, "a-updated", 99), (2, "b", 2)]


def test_upsert_requires_key_columns_when_no_primary_key(sqlite_db, connector):
    eng, _ = sqlite_db
    with eng.begin() as c:
        c.execute(text("CREATE TABLE events (event_id TEXT UNIQUE, payload TEXT)"))

    with pytest.raises(ValueError, match="no primary key"):
        connector.write_rows("events", [{"event_id": "e1", "payload": "x"}], mode="upsert")

    result = connector.write_rows(
        "events", [{"event_id": "e1", "payload": "x"}], mode="upsert", key_columns=["event_id"]
    )
    assert result.ok is True
    assert _rows(eng, "events", order_by="event_id") == [("e1", "x")]


def test_replace_deletes_existing_rows_first(sqlite_db, connector):
    eng, _ = sqlite_db
    connector.write_rows(
        "widgets", [{"id": 1, "name": "a", "qty": 1}, {"id": 2, "name": "b", "qty": 2}], mode="append"
    )

    result = connector.write_rows("widgets", [{"id": 9, "name": "z", "qty": 9}], mode="replace")
    assert result.rows_written == 1
    assert _rows(eng) == [(9, "z", 9)]


def test_write_rows_is_a_noop_for_an_empty_batch(connector):
    result = connector.write_rows("widgets", [], mode="append")
    assert result.ok is True
    assert result.rows_written == 0


def test_unknown_mode_is_rejected(connector):
    with pytest.raises(ValueError, match="Unknown write mode"):
        connector.write_rows("widgets", [{"id": 1, "name": "a", "qty": 1}], mode="delete_everything")


def test_write_rolls_back_the_whole_batch_on_failure(sqlite_db, connector):
    eng, _ = sqlite_db
    connector.write_rows("widgets", [{"id": 1, "name": "a", "qty": 1}], mode="append")
    before = _rows(eng)

    with pytest.raises(Exception):
        connector.write_rows(
            "widgets",
            # second row violates qty NOT NULL -- nothing from this batch,
            # including the first (valid) row, should land.
            [{"id": 10, "name": "ok", "qty": 5}, {"id": 11, "name": "bad", "qty": None}],
            mode="append",
        )

    assert _rows(eng) == before


def test_replace_rolls_back_the_delete_too_on_failure(sqlite_db, connector):
    """A failure partway through 'replace' must not leave the table empty --
    the DELETE and the failed INSERT share one transaction."""
    eng, _ = sqlite_db
    connector.write_rows("widgets", [{"id": 1, "name": "a", "qty": 1}], mode="append")

    with pytest.raises(Exception):
        connector.write_rows("widgets", [{"id": 2, "name": "b", "qty": None}], mode="replace")

    assert _rows(eng) == [(1, "a", 1)]


# ---------------------------------------------------------------------------
# Other connectors correctly refuse writes
# ---------------------------------------------------------------------------


def test_sample_connector_does_not_support_write():
    assert SampleConnector().supports_write() is False


def test_sample_connector_write_rows_raises_not_implemented():
    with pytest.raises(NotImplementedError):
        SampleConnector().write_rows("transactions", [{"id": 1}], mode="append")


# ---------------------------------------------------------------------------
# API: POST /api/sources/{id}/write-enable + POST /api/datasets/{id}/write
# ---------------------------------------------------------------------------


@pytest.fixture
def writable_dataset(db_session, make_org_owner, sqlite_db):
    """An owned Dataset backed by a real sqlite table, with write_enabled=True."""
    eng, path = sqlite_db
    owner = make_org_owner()
    src = models.DataSource(
        org_id=owner.org_id,
        name="Widgets DB",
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
        physical_name="widgets",
        display_name="Widgets",
        kind="table",
    )
    db_session.add(ds)
    db_session.commit()
    db_session.refresh(ds)
    return owner, ds, eng


def test_write_endpoint_requires_write_enabled(db_session, make_org_owner, authed_client, sqlite_db):
    eng, path = sqlite_db
    owner = make_org_owner()
    src = models.DataSource(
        org_id=owner.org_id, name="Not Enabled", kind="sqlite",
        config_json={"database": path}, status="connected", write_enabled=False,
    )
    db_session.add(src)
    db_session.flush()
    ds = models.Dataset(
        org_id=owner.org_id, data_source_id=src.id, physical_name="widgets", display_name="Widgets"
    )
    db_session.add(ds)
    db_session.commit()
    db_session.refresh(ds)

    api = authed_client(owner)
    resp = api.post(f"/api/datasets/{ds.id}/write", json={"rows": [{"id": 1, "name": "a", "qty": 1}]})
    assert resp.status_code == 403


def test_write_endpoint_succeeds_once_enabled_and_logs_audit_row(
    writable_dataset, authed_client, db_session
):
    owner, ds, eng = writable_dataset
    api = authed_client(owner)

    resp = api.post(
        f"/api/datasets/{ds.id}/write",
        json={"rows": [{"id": 1, "name": "a", "qty": 1}, {"id": 2, "name": "b", "qty": 2}], "mode": "append"},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["rows_written"] == 2
    assert body["mode"] == "append"

    with eng.connect() as conn:
        rows = list(conn.execute(text("SELECT * FROM widgets ORDER BY id")))
    assert rows == [(1, "a", 1), (2, "b", 2)]

    log = db_session.query(models.WriteAuditLog).filter_by(id=body["audit_log_id"]).first()
    assert log is not None
    assert log.user_id == owner.id
    assert log.dataset_id == ds.id
    assert log.data_source_id == ds.data_source_id
    assert log.mode == "append"
    assert log.row_count == 2
    assert log.status == "success"
    assert log.created_at is not None


def test_write_endpoint_logs_a_failed_attempt_and_returns_502(writable_dataset, authed_client, db_session):
    owner, ds, eng = writable_dataset
    api = authed_client(owner)

    resp = api.post(
        f"/api/datasets/{ds.id}/write",
        json={"rows": [{"id": 1, "name": "a", "qty": None}], "mode": "append"},
    )
    assert resp.status_code == 502

    log = (
        db_session.query(models.WriteAuditLog)
        .filter_by(dataset_id=ds.id)
        .order_by(models.WriteAuditLog.id.desc())
        .first()
    )
    assert log.status == "error"
    assert log.row_count == 1
    assert log.error_message

    with eng.connect() as conn:
        rows = list(conn.execute(text("SELECT * FROM widgets")))
    assert rows == []  # the failed row never landed


def test_write_endpoint_rejects_unknown_mode(writable_dataset, authed_client):
    owner, ds, _ = writable_dataset
    api = authed_client(owner)
    resp = api.post(
        f"/api/datasets/{ds.id}/write",
        json={"rows": [{"id": 1, "name": "a", "qty": 1}], "mode": "obliterate"},
    )
    assert resp.status_code == 422


def test_write_endpoint_rejects_oversized_batch(writable_dataset, authed_client, monkeypatch):
    owner, ds, _ = writable_dataset
    import app.api.writes as writes_module

    monkeypatch.setattr(writes_module, "MAX_WRITE_ROWS", 2)
    api = authed_client(owner)
    resp = api.post(
        f"/api/datasets/{ds.id}/write",
        json={"rows": [{"id": i, "name": "a", "qty": 1} for i in range(5)], "mode": "append"},
    )
    assert resp.status_code == 413


def test_write_endpoint_requires_ownership(writable_dataset, make_org_owner, authed_client):
    _, ds, _ = writable_dataset
    other_owner = make_org_owner()
    api = authed_client(other_owner)
    resp = api.post(f"/api/datasets/{ds.id}/write", json={"rows": [{"id": 1}], "mode": "append"})
    assert resp.status_code == 404


def test_write_enable_toggle_requires_owner_role(make_org_owner, authed_client):
    owner = make_org_owner()
    owner.role = "member"
    api = authed_client(owner)
    resp = api.post("/api/sources/1/write-enable", json={"enabled": True})
    assert resp.status_code == 403


def test_write_enable_toggle_rejects_sample_source(make_org_owner, authed_client):
    owner = make_org_owner()
    api = authed_client(owner)
    sample = next(s for s in api.get("/api/sources").json() if s["kind"] == "sample")

    resp = api.post(f"/api/sources/{sample['id']}/write-enable", json={"enabled": True})
    assert resp.status_code == 400


def test_write_enable_toggle_flips_the_flag(monkeypatch, make_org_owner, authed_client):
    import app.api.sources as sources_module
    from app.connectors.sample_connector import SampleConnector as _SampleConnector

    monkeypatch.setattr(sources_module, "get_connector", lambda src: _SampleConnector())
    owner = make_org_owner()
    api = authed_client(owner)
    src = api.post(
        "/api/sources",
        json={
            "name": "Togglable",
            "kind": "postgres",
            "config": {"host": "db.internal", "database": "app", "username": "u"},
            "password": "pw",
        },
    ).json()
    assert src["write_enabled"] is False

    resp = api.post(f"/api/sources/{src['id']}/write-enable", json={"enabled": True})
    assert resp.status_code == 200
    assert resp.json()["write_enabled"] is True

    resp = api.post(f"/api/sources/{src['id']}/write-enable", json={"enabled": False})
    assert resp.json()["write_enabled"] is False

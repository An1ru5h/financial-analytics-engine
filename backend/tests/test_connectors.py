"""Tests for the Connectors hub:
  - app/connectors/catalog.py -- the catalog, status classification, redaction
  - GET /api/connectors -- catalog joined with the org's connections
  - PATCH /api/sources/{id}, POST /api/sources/{id}/sync, DELETE revocation
"""
import json
import os
import tempfile
from unittest.mock import MagicMock, patch

import pytest
from sqlalchemy import create_engine, text

import app.tasks.pull as pull_module
from app.connectors.base import ConnectionResult
from app.connectors.catalog import (
    CATALOG,
    STATUS_AUTH_REQUIRED,
    STATUS_ERROR,
    classify_failure,
    redact_secrets,
    spec_for_kind,
)
from app.core.crypto import encrypt
from app.db import models
from app.tasks.pull import run_pull


# -- catalog ---------------------------------------------------------------


def test_catalog_ids_and_kinds_are_unique():
    ids = [s.id for s in CATALOG]
    kinds = [k for s in CATALOG for k in s.kinds]
    assert len(ids) == len(set(ids))
    assert len(kinds) == len(set(kinds))


def test_every_available_connector_explains_its_access():
    for spec in CATALOG:
        if spec.status == "available":
            assert spec.permissions, f"{spec.id} must list what it can access"


def test_planned_connectors_are_never_connectable():
    planned = [s for s in CATALOG if s.status == "planned"]
    assert planned
    for spec in planned:
        available, reason = spec.availability()
        assert available is False
        assert reason


def test_spec_for_kind_maps_datasource_kinds():
    assert spec_for_kind("postgresql").id == "postgres"
    assert spec_for_kind("quickbooks").id == "quickbooks"
    assert spec_for_kind("file").id == "file"
    assert spec_for_kind("nope") is None


@pytest.mark.parametrize(
    "message",
    [
        'connection to server failed: FATAL:  password authentication failed for user "ro"',
        "(1045, \"Access denied for user 'ro'@'10.0.0.1' (using password: YES)\")",
        'QuickBooks token request failed (400): {"error":"invalid_grant"}',
        "This QuickBooks connection has no refresh token -- it needs to be reconnected via OAuth.",
        "QuickBooks API error (401): AuthenticationFailed -- token expired",
    ],
)
def test_classify_failure_detects_rejected_credentials(message):
    assert classify_failure(message) == STATUS_AUTH_REQUIRED


@pytest.mark.parametrize(
    "message",
    ["could not translate host name \"db.example\" to address", "timeout expired", None, ""],
)
def test_classify_failure_leaves_other_errors_as_errors(message):
    assert classify_failure(message) == STATUS_ERROR


def test_redact_secrets_strips_credential_shapes():
    msg = (
        "failed for postgresql+psycopg2://admin:hunter2@db:5432/gl; "
        "password=hunter2 refresh_token: abc.def Authorization: Bearer eyJabc.def"
    )
    out = redact_secrets(msg)
    assert "hunter2" not in out
    assert "abc.def" not in out
    assert "eyJabc" not in out
    assert "admin:***@" in out


# -- GET /api/connectors ----------------------------------------------------


def _connector(payload, connector_id):
    return next(c for c in payload["connectors"] if c["id"] == connector_id)


def test_hub_lists_catalog_with_org_connections(make_org_owner, authed_client, db_session):
    owner = make_org_owner()
    other = make_org_owner()
    db_session.add_all(
        [
            models.DataSource(org_id=owner.org_id, name="GL", kind="postgres",
                              config_json={"host": "h", "database": "gl"}, status="connected"),
            models.DataSource(org_id=other.org_id, name="Not mine", kind="postgres",
                              config_json={"host": "h", "database": "x"}, status="connected"),
        ]
    )
    db_session.commit()

    resp = authed_client(owner).get("/api/connectors")
    assert resp.status_code == 200
    payload = resp.json()
    assert {c["id"] for c in payload["categories"]} >= {"database", "accounting", "files"}

    pg = _connector(payload, "postgres")
    assert [c["name"] for c in pg["connections"]] == ["GL"]
    assert pg["connections"][0]["connector_id"] == "postgres"
    assert pg["available"] is True
    assert {f["key"] for f in pg["fields"]} >= {"host", "database", "password"}

    # The built-in sample source is provisioned and shown as a connection.
    assert len(_connector(payload, "sample")["connections"]) == 1
    assert payload["viewer"]["can_manage_permissions"] is True


def test_hub_never_returns_secrets(make_org_owner, authed_client, db_session):
    owner = make_org_owner()
    db_session.add(models.DataSource(
        org_id=owner.org_id, name="GL", kind="postgres",
        config_json={"host": "h", "database": "gl"},
        secret_ciphertext=encrypt("super-secret-pw"), status="connected",
    ))
    db_session.commit()
    body = authed_client(owner).get("/api/connectors").text
    assert "super-secret-pw" not in body
    assert "secret_ciphertext" not in body


def test_quickbooks_unavailable_until_configured(monkeypatch, make_org_owner, authed_client):
    import app.core.config as config_module

    api = authed_client(make_org_owner())
    monkeypatch.setattr(config_module.settings, "QBO_CLIENT_ID", "")
    qb = _connector(api.get("/api/connectors").json(), "quickbooks")
    assert qb["available"] is False and qb["unavailable_reason"]

    monkeypatch.setattr(config_module.settings, "QBO_CLIENT_ID", "id")
    monkeypatch.setattr(config_module.settings, "QBO_CLIENT_SECRET", "secret")
    monkeypatch.setattr(config_module.settings, "QBO_REDIRECT_URI", "http://x/cb")
    assert _connector(api.get("/api/connectors").json(), "quickbooks")["available"] is True


def test_hub_requires_auth_when_auth_is_not_optional(monkeypatch):
    from fastapi.testclient import TestClient

    import app.core.config as config_module
    from app.main import app

    monkeypatch.setattr(config_module.settings, "AUTH_OPTIONAL", False)
    assert TestClient(app).get("/api/connectors").status_code == 401


# -- PATCH /api/sources/{id} -------------------------------------------------


@pytest.fixture
def pg_source(db_session, make_org_owner):
    owner = make_org_owner()
    src = models.DataSource(
        org_id=owner.org_id, name="GL", kind="postgres",
        config_json={"host": "db.internal", "port": 5432, "database": "gl", "username": "ro"},
        secret_ciphertext=encrypt("old-pw"), status="connected",
    )
    db_session.add(src)
    db_session.commit()
    db_session.refresh(src)
    return owner, src


def _fake_connector(ok, message):
    conn = MagicMock()
    conn.test_connection.return_value = ConnectionResult(ok=ok, message=message)
    return conn


def test_rename_does_not_retest(pg_source, authed_client):
    owner, src = pg_source
    with patch("app.api.sources.get_connector") as gc:
        resp = authed_client(owner).patch(f"/api/sources/{src.id}", json={"name": "  Ledger  "})
    assert resp.status_code == 200
    assert resp.json()["name"] == "Ledger"
    gc.assert_not_called()


def test_rename_rejects_blank_name(pg_source, authed_client):
    owner, src = pg_source
    resp = authed_client(owner).patch(f"/api/sources/{src.id}", json={"name": "   "})
    assert resp.status_code == 400


def test_moving_host_requires_password(pg_source, authed_client):
    owner, src = pg_source
    resp = authed_client(owner).patch(
        f"/api/sources/{src.id}",
        json={"config": {"host": "attacker.example", "port": 5432, "database": "gl", "username": "ro"}},
    )
    assert resp.status_code == 400
    assert "password" in resp.json()["detail"].lower()


def test_reauthenticate_updates_password_and_status(pg_source, authed_client, db_session):
    owner, src = pg_source
    with patch("app.api.sources.get_connector", return_value=_fake_connector(True, "Connected.")):
        resp = authed_client(owner).patch(f"/api/sources/{src.id}", json={"password": "new-pw"})
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "connected"
    assert body["test_result"]["success"] is True
    db_session.refresh(src)
    from app.core.crypto import decrypt

    assert decrypt(src.secret_ciphertext) == "new-pw"


def test_rejected_credentials_mark_auth_required(pg_source, authed_client):
    owner, src = pg_source
    fake = _fake_connector(False, 'FATAL: password authentication failed for user "ro"')
    with patch("app.api.sources.get_connector", return_value=fake):
        resp = authed_client(owner).post(f"/api/sources/{src.id}/test")
    assert resp.status_code == 200
    listing = authed_client(owner).get("/api/connectors").json()
    conn = _connector(listing, "postgres")["connections"][0]
    assert conn["status"] == "auth_required"


def test_file_sources_cannot_be_reconfigured(make_org_owner, authed_client, db_session):
    owner = make_org_owner()
    src = models.DataSource(org_id=owner.org_id, name="x (file)", kind="file",
                            config_json={"physical_name": "t"}, status="connected")
    db_session.add(src)
    db_session.commit()
    resp = authed_client(owner).patch(
        f"/api/sources/{src.id}", json={"config": {"host": "h", "database": "d"}}
    )
    assert resp.status_code == 400


def test_patch_is_org_scoped(pg_source, make_org_owner, authed_client):
    _, src = pg_source
    intruder = make_org_owner()
    resp = authed_client(intruder).patch(f"/api/sources/{src.id}", json={"name": "pwned"})
    assert resp.status_code == 404


def test_sslmode_is_whitelisted(make_org_owner, authed_client):
    resp = authed_client(make_org_owner()).post(
        "/api/sources/test",
        json={"kind": "postgres", "config": {"host": "h", "database": "d", "sslmode": "require&x=y"}},
    )
    assert resp.status_code == 422


# -- POST /api/sources/{id}/sync ---------------------------------------------


@pytest.fixture
def sqlite_source(db_session, make_org_owner):
    fd, path = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    eng = create_engine(f"sqlite:///{path}")
    with eng.begin() as c:
        c.execute(text("CREATE TABLE ledger (id INTEGER, amount REAL)"))
        c.execute(text("INSERT INTO ledger VALUES (1, 10.5), (2, 4.5)"))
    eng.dispose()
    owner = make_org_owner()
    src = models.DataSource(org_id=owner.org_id, name="Ledger DB", kind="sqlite",
                            config_json={"database": path}, status="connected")
    db_session.add(src)
    db_session.commit()
    db_session.refresh(src)
    yield owner, src
    try:
        os.remove(path)
    except OSError:
        pass


def test_sync_requires_a_schedule(sqlite_source, authed_client):
    owner, src = sqlite_source
    resp = authed_client(owner).post(f"/api/sources/{src.id}/sync")
    assert resp.status_code == 400


def test_sync_now_runs_the_pull(sqlite_source, authed_client):
    owner, src = sqlite_source
    api = authed_client(owner)
    sched = api.post(f"/api/sources/{src.id}/schedule",
                     json={"table_name": "ledger", "frequency": "daily", "is_active": True})
    assert sched.status_code == 200

    resp = api.post(f"/api/sources/{src.id}/sync")
    assert resp.status_code == 200
    assert resp.json()["last_status"] == "success"

    conn = next(c for c in api.get("/api/sources").json() if c["id"] == src.id)
    assert conn["schedule"]["last_status"] == "success"
    assert conn["dataset_count"] == 1  # the staging dataset


def test_sync_now_runs_a_paused_schedule_without_resuming_it(sqlite_source, authed_client):
    owner, src = sqlite_source
    api = authed_client(owner)
    api.post(f"/api/sources/{src.id}/schedule",
             json={"table_name": "ledger", "frequency": "daily", "is_active": False})
    body = api.post(f"/api/sources/{src.id}/sync").json()
    assert body["last_status"] == "success"
    assert body["is_active"] is False
    assert body["next_run"] is None


def test_pull_auth_failure_flags_the_connection(sqlite_source, db_session, monkeypatch):
    owner, src = sqlite_source
    pull = models.ScheduledPull(org_id=owner.org_id, data_source_id=src.id,
                                table_name="ledger", frequency="daily", is_active=True)
    db_session.add(pull)
    db_session.commit()
    monkeypatch.setattr(pull_module, "RETRY_BACKOFF_SECONDS", 0)

    failing = MagicMock()
    failing.read_table.side_effect = RuntimeError(
        "postgresql://ro:hunter2@h/gl FATAL: password authentication failed"
    )
    with patch("app.tasks.pull.get_connector", return_value=failing):
        run_pull(pull.id)

    db_session.expire_all()
    pull = db_session.query(models.ScheduledPull).get(pull.id)
    src = db_session.query(models.DataSource).get(src.id)
    assert src.status == "auth_required"
    assert "hunter2" not in pull.last_error
    assert "hunter2" not in src.status_detail


# -- DELETE revokes OAuth grants ---------------------------------------------


@pytest.fixture
def qbo_source(db_session, make_org_owner, monkeypatch):
    import app.core.config as config_module

    monkeypatch.setattr(config_module.settings, "QBO_CLIENT_ID", "id")
    monkeypatch.setattr(config_module.settings, "QBO_CLIENT_SECRET", "secret")
    owner = make_org_owner()
    src = models.DataSource(
        org_id=owner.org_id, name="QuickBooks Online", kind="quickbooks",
        config_json={"realm_id": "123", "environment": "sandbox"},
        secret_ciphertext=encrypt(json.dumps({"access_token": "at", "refresh_token": "rt-xyz"})),
        status="connected",
    )
    db_session.add(src)
    db_session.commit()
    db_session.refresh(src)
    return owner, src


@patch("app.connectors.quickbooks_connector.requests.post")
def test_disconnecting_quickbooks_revokes_the_grant(mock_post, qbo_source, authed_client, db_session):
    owner, src = qbo_source
    src_id = src.id
    mock_post.return_value = MagicMock(status_code=200)
    resp = authed_client(owner).delete(f"/api/sources/{src_id}")
    assert resp.status_code == 200
    assert resp.json()["remote_access_revoked"] is True
    assert mock_post.call_args.kwargs["json"] == {"token": "rt-xyz"}
    db_session.expire_all()
    assert db_session.get(models.DataSource, src_id) is None


@patch("app.connectors.quickbooks_connector.requests.post")
def test_disconnect_still_removes_when_revoke_fails(mock_post, qbo_source, authed_client, db_session):
    owner, src = qbo_source
    src_id = src.id
    mock_post.return_value = MagicMock(status_code=503)
    resp = authed_client(owner).delete(f"/api/sources/{src_id}")
    assert resp.status_code == 200
    assert resp.json()["remote_access_revoked"] is False
    db_session.expire_all()
    assert db_session.get(models.DataSource, src_id) is None


def test_quickbooks_callback_lands_on_connectors(make_org_owner, authed_client):
    api = authed_client(make_org_owner())
    resp = api.get("/api/sources/quickbooks/callback",
                   params={"error": "access_denied&quickbooks_connected=1"},
                   follow_redirects=False)
    location = resp.headers["location"]
    assert "/connectors?quickbooks_error=" in location
    # The provider-supplied error is encoded, not spliced in as extra params.
    assert "&quickbooks_connected" not in location

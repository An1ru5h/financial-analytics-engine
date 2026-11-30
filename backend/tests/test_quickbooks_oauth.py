"""Tests for the QuickBooks OAuth endpoints (app/api/quickbooks.py):
GET /api/sources/quickbooks/connect (authenticated, starts the flow) and
GET /api/sources/quickbooks/callback (unauthenticated -- Intuit's redirect,
attributed back to an org via the signed `state` param).

Intuit's token endpoint and the post-connect test_connection() API call are
both mocked; there's no live sandbox here (see test_quickbooks_connector.py
module docstring).
"""
import json
from unittest.mock import MagicMock, patch
from urllib.parse import parse_qs, urlsplit

import pytest

from app.core.crypto import decrypt
from app.db import models


@pytest.fixture(autouse=True)
def qbo_configured(monkeypatch):
    import app.core.config as config_module

    monkeypatch.setattr(config_module.settings, "QBO_CLIENT_ID", "test-client-id")
    monkeypatch.setattr(config_module.settings, "QBO_CLIENT_SECRET", "test-client-secret")
    monkeypatch.setattr(config_module.settings, "QBO_REDIRECT_URI", "http://testserver/api/sources/quickbooks/callback")
    monkeypatch.setattr(config_module.settings, "QBO_ENVIRONMENT", "sandbox")


def test_connect_returns_authorize_url(make_org_owner, authed_client):
    owner = make_org_owner()
    api = authed_client(owner)
    resp = api.get("/api/sources/quickbooks/connect")
    assert resp.status_code == 200
    url = resp.json()["authorize_url"]
    assert url.startswith("https://appcenter.intuit.com/connect/oauth2?")
    assert "client_id=test-client-id" in url
    assert "state=" in url


def test_connect_fails_cleanly_when_unconfigured(monkeypatch, make_org_owner, authed_client):
    import app.core.config as config_module

    monkeypatch.setattr(config_module.settings, "QBO_CLIENT_ID", "")
    owner = make_org_owner()
    api = authed_client(owner)
    resp = api.get("/api/sources/quickbooks/connect")
    assert resp.status_code == 500


def _extract_state(authorize_url: str) -> str:
    query = urlsplit(authorize_url).query
    return parse_qs(query)["state"][0]


def _state_for(make_org_owner, authed_client, owner=None):
    owner = owner or make_org_owner()
    api = authed_client(owner)
    url = api.get("/api/sources/quickbooks/connect").json()["authorize_url"]
    return owner, _extract_state(url)


def test_callback_missing_params_redirects_with_error(make_org_owner, authed_client):
    _, state = _state_for(make_org_owner, authed_client)
    api = authed_client(make_org_owner())
    resp = api.get("/api/sources/quickbooks/callback", follow_redirects=False)
    assert resp.status_code in (302, 307)
    assert "quickbooks_error=missing_params" in resp.headers["location"]


def test_callback_rejects_tampered_state(make_org_owner, authed_client):
    api = authed_client(make_org_owner())
    resp = api.get(
        "/api/sources/quickbooks/callback",
        params={"code": "abc", "realmId": "999", "state": "not-a-real-state-token"},
        follow_redirects=False,
    )
    assert resp.status_code in (302, 307)
    assert "quickbooks_error=invalid_state" in resp.headers["location"]


def test_callback_surfaces_intuit_error_param(make_org_owner, authed_client):
    api = authed_client(make_org_owner())
    resp = api.get(
        "/api/sources/quickbooks/callback",
        params={"error": "access_denied"},
        follow_redirects=False,
    )
    assert "quickbooks_error=access_denied" in resp.headers["location"]


@patch("app.connectors.quickbooks_connector.requests.get")
@patch("app.connectors.quickbooks_connector.requests.post")
def test_callback_creates_a_quickbooks_datasource(mock_post, mock_get, make_org_owner, authed_client, db_session):
    owner, state = _state_for(make_org_owner, authed_client)
    api = authed_client(owner)

    mock_post.return_value = MagicMock(
        status_code=200,
        json=lambda: {"access_token": "at-1", "refresh_token": "rt-1", "expires_in": 3600},
    )
    mock_get.return_value = MagicMock(
        status_code=200, json=lambda: {"CompanyInfo": {"CompanyName": "Sandbox Co"}}
    )

    resp = api.get(
        "/api/sources/quickbooks/callback",
        params={"code": "auth-code", "realmId": "999888777", "state": state},
        follow_redirects=False,
    )
    assert resp.status_code in (302, 307)
    assert "quickbooks_connected=" in resp.headers["location"]

    src = (
        db_session.query(models.DataSource)
        .filter(models.DataSource.org_id == owner.org_id, models.DataSource.kind == "quickbooks")
        .first()
    )
    assert src is not None
    assert src.config_json["realm_id"] == "999888777"
    assert src.status == "connected"
    tokens = json.loads(decrypt(src.secret_ciphertext))
    assert tokens["access_token"] == "at-1"
    assert tokens["refresh_token"] == "rt-1"


@patch("app.connectors.quickbooks_connector.requests.get")
@patch("app.connectors.quickbooks_connector.requests.post")
def test_callback_reconnecting_same_realm_updates_not_duplicates(
    mock_post, mock_get, make_org_owner, authed_client, db_session
):
    owner = make_org_owner()
    api = authed_client(owner)
    mock_post.return_value = MagicMock(
        status_code=200,
        json=lambda: {"access_token": "at-1", "refresh_token": "rt-1", "expires_in": 3600},
    )
    mock_get.return_value = MagicMock(
        status_code=200, json=lambda: {"CompanyInfo": {"CompanyName": "Sandbox Co"}}
    )

    state1 = _extract_state(api.get("/api/sources/quickbooks/connect").json()["authorize_url"])
    api.get(
        "/api/sources/quickbooks/callback",
        params={"code": "code-1", "realmId": "555", "state": state1},
        follow_redirects=False,
    )

    mock_post.return_value = MagicMock(
        status_code=200,
        json=lambda: {"access_token": "at-2", "refresh_token": "rt-2", "expires_in": 3600},
    )
    state2 = _extract_state(api.get("/api/sources/quickbooks/connect").json()["authorize_url"])
    api.get(
        "/api/sources/quickbooks/callback",
        params={"code": "code-2", "realmId": "555", "state": state2},
        follow_redirects=False,
    )

    sources = (
        db_session.query(models.DataSource)
        .filter(models.DataSource.org_id == owner.org_id, models.DataSource.kind == "quickbooks")
        .all()
    )
    assert len(sources) == 1
    tokens = json.loads(decrypt(sources[0].secret_ciphertext))
    assert tokens["access_token"] == "at-2"  # updated, not stuck on the first connection


@patch("app.connectors.quickbooks_connector.requests.post")
def test_callback_token_exchange_failure_redirects_with_error(mock_post, make_org_owner, authed_client):
    owner, state = _state_for(make_org_owner, authed_client)
    api = authed_client(owner)
    mock_post.return_value = MagicMock(status_code=400, text="invalid_grant")

    resp = api.get(
        "/api/sources/quickbooks/callback",
        params={"code": "bad-code", "realmId": "999", "state": state},
        follow_redirects=False,
    )
    assert "quickbooks_error=token_exchange_failed" in resp.headers["location"]


# ---------------------------------------------------------------------------
# End-to-end through the *existing*, connector-agnostic Sources/Datasets API
# -- nothing in sources.py/datasets.py was changed for QuickBooks; this checks
# that claim rather than just asserting it.
# ---------------------------------------------------------------------------


@patch("app.connectors.quickbooks_connector.requests.get")
@patch("app.connectors.quickbooks_connector.requests.post")
def test_connected_source_flows_through_generic_tables_and_dataset_apis(
    mock_post, mock_get, make_org_owner, authed_client, db_session
):
    owner, state = _state_for(make_org_owner, authed_client)
    api = authed_client(owner)
    mock_post.return_value = MagicMock(
        status_code=200,
        json=lambda: {"access_token": "at-1", "refresh_token": "rt-1", "expires_in": 3600},
    )
    mock_get.return_value = MagicMock(
        status_code=200, json=lambda: {"CompanyInfo": {"CompanyName": "Sandbox Co"}}
    )
    api.get(
        "/api/sources/quickbooks/callback",
        params={"code": "auth-code", "realmId": "42", "state": state},
        follow_redirects=False,
    )
    src = (
        db_session.query(models.DataSource)
        .filter(models.DataSource.org_id == owner.org_id, models.DataSource.kind == "quickbooks")
        .first()
    )

    # GET /api/sources/{id}/tables -- generic, drives off connector.list_tables()
    tables_resp = api.get(f"/api/sources/{src.id}/tables")
    assert tables_resp.status_code == 200
    table_names = {t["name"] for t in tables_resp.json()}
    assert table_names == {
        "accounts", "journal_entries", "gl_balances",
        "trial_balance", "pnl_by_month", "gl_detail",  # standard ledger tables
    }

    # POST /api/datasets -- generic, drives off connector.introspect()
    register_resp = api.post(
        "/api/datasets", json={"data_source_id": src.id, "physical_name": "accounts"}
    )
    assert register_resp.status_code == 200
    ds = register_resp.json()
    assert ds["source_kind"] == "quickbooks"
    assert {c["name"] for c in ds["columns"]} == {
        "id", "name", "account_type", "account_sub_type", "classification",
        "current_balance", "active", "fully_qualified_name",
    }

    # GET /api/datasets/{id}/preview -- generic, drives off connector.read_table()
    mock_get.return_value = MagicMock(
        status_code=200,
        json=lambda: {"QueryResponse": {"Account": [{"Id": "1", "Name": "Checking", "CurrentBalance": 100.0}]}},
    )
    preview_resp = api.get(f"/api/datasets/{ds['id']}/preview")
    assert preview_resp.status_code == 200
    assert preview_resp.json()[0]["name"] == "Checking"

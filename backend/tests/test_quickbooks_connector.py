"""Tests for the QuickBooks Online connector (app/connectors/quickbooks_connector.py).

No live Intuit sandbox is available here (needs a registered Intuit
Developer app + an interactive OAuth consent screen), so all HTTP calls to
Intuit are mocked. Token persistence, on the other hand, runs against the
real test app-DB (via db_session), since that's the part most worth catching
a regression in -- see module docstring on why it can't just rely on the
caller committing.
"""
import json
from datetime import datetime, timedelta
from unittest.mock import MagicMock, patch

import pytest

from app.connectors.quickbooks_connector import (
    QuickBooksApiError,
    QuickBooksConnector,
    TABLES,
    build_authorize_url,
    exchange_code_for_tokens,
    flatten_trial_balance,
)
from app.core.crypto import decrypt
from app.db import models

# ---------------------------------------------------------------------------
# flatten_trial_balance -- pure function, no HTTP involved
# ---------------------------------------------------------------------------

TRIAL_BALANCE_FIXTURE = {
    "Columns": {"Column": [{"ColTitle": "", "ColType": "Account"}, {"ColTitle": "Debit", "ColType": "Money"}, {"ColTitle": "Credit", "ColType": "Money"}]},
    "Rows": {
        "Row": [
            {"ColData": [{"value": "Checking", "id": "35"}, {"value": "1000.00"}, {"value": ""}], "type": "Data"},
            {
                "Header": {"ColData": [{"value": "Liabilities"}, {"value": ""}, {"value": ""}]},
                "Rows": {
                    "Row": [
                        {"ColData": [{"value": "Accounts Payable", "id": "41"}, {"value": ""}, {"value": "250.50"}], "type": "Data"},
                    ]
                },
                "type": "Section",
            },
            {"Summary": {"ColData": [{"value": "TOTAL"}, {"value": "1000.00"}, {"value": "250.50"}]}, "type": "Section", "group": "GrandTotal"},
        ]
    },
}


def test_flatten_trial_balance_extracts_leaf_rows():
    rows = flatten_trial_balance(TRIAL_BALANCE_FIXTURE)
    assert rows == [
        {"account_id": "35", "account": "Checking", "debit": 1000.0, "credit": None},
        {"account_id": "41", "account": "Accounts Payable", "debit": None, "credit": 250.5},
    ]


def test_flatten_trial_balance_drops_summary_only_rows():
    # The GrandTotal row has no ColData of its own (only a nested "Summary"
    # key) -- it must not appear as a fake "account" in the output.
    rows = flatten_trial_balance(TRIAL_BALANCE_FIXTURE)
    assert all(r["account"] not in ("TOTAL", "Liabilities") for r in rows)


def test_flatten_trial_balance_handles_empty_report():
    assert flatten_trial_balance({}) == []
    assert flatten_trial_balance({"Rows": {}}) == []


# ---------------------------------------------------------------------------
# OAuth helper functions
# ---------------------------------------------------------------------------


def test_build_authorize_url_includes_required_params(monkeypatch):
    import app.core.config as config_module

    monkeypatch.setattr(config_module.settings, "QBO_CLIENT_ID", "test-client-id")
    url = build_authorize_url("opaque-state", "https://app.sidwell.ai/callback")
    assert "client_id=test-client-id" in url
    assert "state=opaque-state" in url
    assert "response_type=code" in url
    assert "scope=com.intuit.quickbooks.accounting" in url
    assert "redirect_uri=https%3A%2F%2Fapp.sidwell.ai%2Fcallback" in url


@patch("app.connectors.quickbooks_connector.requests.post")
def test_exchange_code_for_tokens_success(mock_post):
    mock_post.return_value = MagicMock(
        status_code=200,
        json=lambda: {"access_token": "at", "refresh_token": "rt", "expires_in": 3600},
    )
    result = exchange_code_for_tokens("auth-code", "https://app.sidwell.ai/callback")
    assert result == {"access_token": "at", "refresh_token": "rt", "expires_in": 3600}
    _, kwargs = mock_post.call_args
    assert kwargs["data"] == {
        "grant_type": "authorization_code",
        "code": "auth-code",
        "redirect_uri": "https://app.sidwell.ai/callback",
    }


@patch("app.connectors.quickbooks_connector.requests.post")
def test_exchange_code_for_tokens_raises_on_error(mock_post):
    mock_post.return_value = MagicMock(status_code=400, text="invalid_grant")
    with pytest.raises(QuickBooksApiError, match="token request failed"):
        exchange_code_for_tokens("bad-code", "https://app.sidwell.ai/callback")


# ---------------------------------------------------------------------------
# Connector: schema / list_tables
# ---------------------------------------------------------------------------


def _connector(**overrides):
    defaults = dict(
        data_source_id=1,
        org_id=1,
        realm_id="123145",
        environment="sandbox",
        access_token="valid-token",
        refresh_token="refresh-token",
        access_token_expires_at=datetime.utcnow() + timedelta(hours=1),
    )
    defaults.update(overrides)
    return QuickBooksConnector(**defaults)


def test_list_tables_returns_the_three_fixed_tables():
    names = {t.name for t in _connector().list_tables()}
    assert names == set(TABLES)


def test_introspect_known_tables_returns_columns():
    conn = _connector()
    for table in TABLES:
        cols = conn.introspect(table)
        assert len(cols) > 0
        assert all(c.name for c in cols)


def test_introspect_unknown_table_raises():
    with pytest.raises(ValueError, match="Unknown QuickBooks table"):
        _connector().introspect("not_a_real_table")


def test_read_table_unknown_table_raises():
    with pytest.raises(ValueError, match="Unknown QuickBooks table"):
        _connector().read_table("not_a_real_table")


def test_supports_write_is_false_and_write_rows_raises():
    conn = _connector()
    assert conn.supports_write() is False
    with pytest.raises(NotImplementedError):
        conn.write_rows("accounts", [{"id": "1"}], mode="append")


# ---------------------------------------------------------------------------
# Connector: HTTP-backed reads (mocked)
# ---------------------------------------------------------------------------


@patch("app.connectors.quickbooks_connector.requests.get")
def test_test_connection_success(mock_get):
    mock_get.return_value = MagicMock(
        status_code=200, json=lambda: {"CompanyInfo": {"CompanyName": "Acme Sandbox Co"}}
    )
    result = _connector().test_connection()
    assert result.ok is True
    assert "Acme Sandbox Co" in result.message
    assert result.diagnostics["realm_id"] == "123145"


@patch("app.connectors.quickbooks_connector.requests.get")
def test_test_connection_failure_is_reported_not_raised(mock_get):
    mock_get.return_value = MagicMock(status_code=401, text='{"Fault":{"Error":[{"Message":"Unauthorized"}]}}', json=lambda: {"Fault": {"Error": [{"Message": "Unauthorized"}]}})
    result = _connector().test_connection()
    assert result.ok is False
    assert "Unauthorized" in result.message


@patch("app.connectors.quickbooks_connector.requests.get")
def test_read_accounts_maps_fields(mock_get):
    mock_get.return_value = MagicMock(
        status_code=200,
        json=lambda: {
            "QueryResponse": {
                "Account": [
                    {
                        "Id": "1",
                        "Name": "Checking",
                        "AccountType": "Bank",
                        "AccountSubType": "Checking",
                        "Classification": "Asset",
                        "CurrentBalance": 1500.25,
                        "Active": True,
                        "FullyQualifiedName": "Checking",
                    }
                ]
            }
        },
    )
    df = _connector().read_table("accounts")
    assert df.height == 1
    row = df.to_dicts()[0]
    assert row["id"] == "1"
    assert row["name"] == "Checking"
    assert row["current_balance"] == 1500.25
    assert row["active"] is True


@patch("app.connectors.quickbooks_connector.requests.get")
def test_read_accounts_respects_column_projection(mock_get):
    mock_get.return_value = MagicMock(
        status_code=200,
        json=lambda: {"QueryResponse": {"Account": [{"Id": "1", "Name": "Checking", "CurrentBalance": 5.0}]}},
    )
    df = _connector().read_table("accounts", columns=["id", "name"])
    assert set(df.columns) == {"id", "name"}


@patch("app.connectors.quickbooks_connector.requests.get")
def test_read_journal_entries_flattens_one_row_per_line(mock_get):
    mock_get.return_value = MagicMock(
        status_code=200,
        json=lambda: {
            "QueryResponse": {
                "JournalEntry": [
                    {
                        "Id": "101",
                        "TxnDate": "2026-09-01",
                        "DocNumber": "JE-1",
                        "PrivateNote": "Month-end accrual",
                        "Line": [
                            {
                                "Id": "1",
                                "Amount": 500.0,
                                "Description": "Accrue expense",
                                "JournalEntryLineDetail": {
                                    "PostingType": "Debit",
                                    "AccountRef": {"value": "60", "name": "Office Expense"},
                                },
                            },
                            {
                                "Id": "2",
                                "Amount": 500.0,
                                "Description": "Accrue expense",
                                "JournalEntryLineDetail": {
                                    "PostingType": "Credit",
                                    "AccountRef": {"value": "20", "name": "Accrued Liabilities"},
                                },
                            },
                        ],
                    }
                ]
            }
        },
    )
    df = _connector().read_table("journal_entries")
    assert df.height == 2
    rows = df.to_dicts()
    assert {r["posting_type"] for r in rows} == {"Debit", "Credit"}
    assert all(r["journal_entry_id"] == "101" for r in rows)
    assert all(r["doc_number"] == "JE-1" for r in rows)


@patch("app.connectors.quickbooks_connector.requests.get")
def test_read_gl_balances_uses_trial_balance_report(mock_get):
    mock_get.return_value = MagicMock(status_code=200, json=lambda: TRIAL_BALANCE_FIXTURE)
    df = _connector().read_table("gl_balances")
    assert df.height == 2
    assert set(df.columns) == {"account_id", "account", "debit", "credit"}


@patch("app.connectors.quickbooks_connector.requests.get")
def test_read_gl_balances_respects_limit(mock_get):
    mock_get.return_value = MagicMock(status_code=200, json=lambda: TRIAL_BALANCE_FIXTURE)
    df = _connector().read_table("gl_balances", limit=1)
    assert df.height == 1


@patch("app.connectors.quickbooks_connector.requests.get")
def test_api_error_includes_fault_message(mock_get):
    mock_get.return_value = MagicMock(
        status_code=400,
        json=lambda: {"Fault": {"Error": [{"Message": "Invalid Query", "Detail": "bad SQL"}]}},
    )
    with pytest.raises(QuickBooksApiError, match="Invalid Query"):
        _connector().read_table("accounts")


# ---------------------------------------------------------------------------
# Token refresh + persistence (real DB, mocked Intuit)
# ---------------------------------------------------------------------------


def test_expired_token_triggers_refresh_and_persists(db_session, make_org_owner):
    owner = make_org_owner()
    original_secret = json.dumps(
        {
            "access_token": "stale-token",
            "refresh_token": "original-refresh-token",
            "access_token_expires_at": (datetime.utcnow() - timedelta(hours=1)).isoformat(),
        }
    )
    from app.core.crypto import encrypt

    src = models.DataSource(
        org_id=owner.org_id,
        name="QBO",
        kind="quickbooks",
        config_json={"realm_id": "999", "environment": "sandbox"},
        secret_ciphertext=encrypt(original_secret),
        status="connected",
    )
    db_session.add(src)
    db_session.commit()
    db_session.refresh(src)

    conn = _connector(
        data_source_id=src.id,
        refresh_token="original-refresh-token",
        access_token="stale-token",
        access_token_expires_at=datetime.utcnow() - timedelta(hours=1),
    )

    with patch("app.connectors.quickbooks_connector.requests.post") as mock_post, patch(
        "app.connectors.quickbooks_connector.requests.get"
    ) as mock_get:
        mock_post.return_value = MagicMock(
            status_code=200,
            json=lambda: {"access_token": "fresh-token", "refresh_token": "rotated-refresh-token", "expires_in": 3600},
        )
        mock_get.return_value = MagicMock(
            status_code=200, json=lambda: {"CompanyInfo": {"CompanyName": "Acme"}}
        )
        result = conn.test_connection()

    assert result.ok is True
    # the API call must have used the freshly-refreshed token, not the stale one
    _, call_kwargs = mock_get.call_args
    assert call_kwargs["headers"]["Authorization"] == "Bearer fresh-token"

    db_session.refresh(src)
    stored = json.loads(decrypt(src.secret_ciphertext))
    assert stored["access_token"] == "fresh-token"
    assert stored["refresh_token"] == "rotated-refresh-token"  # rotation persisted, not the original


def test_refresh_without_refresh_token_raises_clear_error():
    conn = _connector(refresh_token=None, access_token_expires_at=datetime.utcnow() - timedelta(hours=1))
    with pytest.raises(QuickBooksApiError, match="reconnected via OAuth"):
        conn._ensure_fresh_token()


def test_test_connection_reports_missing_refresh_token_as_a_failure_not_a_crash():
    # test_connection() catches exceptions and reports ok=False rather than
    # letting them propagate -- same contract as every other connector.
    conn = _connector(refresh_token=None, access_token_expires_at=datetime.utcnow() - timedelta(hours=1))
    result = conn.test_connection()
    assert result.ok is False
    assert "reconnected via OAuth" in result.message

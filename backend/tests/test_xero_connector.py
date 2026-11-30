"""Xero on the ledger contract, against recorded-shape responses (no network)."""
from datetime import date, datetime, timedelta, timezone
from urllib.parse import parse_qs, urlparse

import pytest

from app.connectors import xero_connector as X

ACCOUNTS = {"Accounts": [
    {"AccountID": "a-bank", "Code": "090", "Name": "Business Bank Account", "Type": "BANK", "Status": "ACTIVE"},
    {"AccountID": "a-ar", "Code": "610", "Name": "Accounts Receivable", "Type": "CURRENT", "SystemAccount": "DEBTORS"},
    {"AccountID": "a-ap", "Code": "800", "Name": "Accounts Payable", "Type": "CURRLIAB", "SystemAccount": "CREDITORS"},
    {"AccountID": "a-eq", "Code": "970", "Name": "Owner A Funds Introduced", "Type": "EQUITY"},
    {"AccountID": "a-sales", "Code": "200", "Name": "Sales", "Type": "REVENUE"},
    {"AccountID": "a-rent", "Code": "469", "Name": "Rent", "Type": "OVERHEADS"},
    {"AccountID": "a-old", "Code": "999", "Name": "Old", "Type": "EXPENSE", "Status": "DELETED"},
]}


def _row(xid, name, dr, cr, ytd_dr, ytd_cr):
    return {"RowType": "Row", "Cells": [{"Value": name, "Attributes": [{"Id": "account", "Value": xid}]},
                                        {"Value": dr}, {"Value": cr}, {"Value": ytd_dr}, {"Value": ytd_cr}]}


TB = {"Reports": [{"ReportID": "TrialBalance", "Rows": [
    {"RowType": "Header", "Cells": [{"Value": "Account"}, {"Value": "Debit"}, {"Value": "Credit"},
                                    {"Value": "YTD Debit"}, {"Value": "YTD Credit"}]},
    {"RowType": "Section", "Title": "Revenue", "Rows": [_row("a-sales", "Sales (200)", "", "5000.00", "", "48000.00")]},
    {"RowType": "Section", "Title": "Expenses", "Rows": [_row("a-rent", "Rent (469)", "1000.00", "", "10000.00", "")]},
    {"RowType": "Section", "Title": "Assets", "Rows": [_row("a-bank", "Business Bank Account (090)", "", "", "40000.00", ""),
                                                        _row("a-ar", "Accounts Receivable (610)", "", "", "13000.00", "")]},
    {"RowType": "Section", "Title": "Liabilities", "Rows": [_row("a-ap", "Accounts Payable (800)", "", "", "", "3000.00")]},
    {"RowType": "Section", "Title": "Equity", "Rows": [_row("a-eq", "Owner A Funds Introduced (970)", "", "", "", "12000.00")]},
    {"RowType": "Section", "Rows": [{"RowType": "SummaryRow", "Cells": [{"Value": "Total"}]}]},
]}]}


def _journal(n, when, lines, ref=None):
    ms = int(datetime(*when, tzinfo=timezone.utc).timestamp() * 1000)
    return {"JournalNumber": n, "JournalDate": f"/Date({ms}+0000)/", "SourceType": "ACCREC", "Reference": ref,
            "JournalLines": [{"AccountID": a, "AccountCode": None, "NetAmount": amt, "Description": d}
                             for a, amt, d in lines]}


JOURNALS = [
    _journal(1, (2026, 9, 28), [("a-ar", 700.0, "Sept"), ("a-sales", -700.0, "Sept")]),
    _journal(2, (2026, 10, 6), [("a-ar", 5000.0, "INV-1"), ("a-sales", -5000.0, "INV-1")], "INV-1"),
    _journal(3, (2026, 10, 30), [("a-rent", 1000.0, "Oct rent"), ("a-bank", -1000.0, "Oct rent")]),
]


class FakeHttp:
    def __init__(self):
        self.calls = []

    def __call__(self, method, url, params=None, headers=None, timeout=None):
        self.calls.append((url, params, headers))
        path = urlparse(url).path.split("/api.xro/2.0/")[1]
        body = {"Accounts": ACCOUNTS, "Reports/TrialBalance": TB,
                "Organisation": {"Organisations": [{"Name": "Acme NZ", "BaseCurrency": "NZD"}]}}.get(path)
        if path == "Journals":
            off = int((params or {}).get("offset", 0))
            body = {"Journals": [j for j in JOURNALS if j["JournalNumber"] > off]}
        return type("R", (), {"status_code": 200, "json": lambda self: body, "headers": {}, "text": ""})()


@pytest.fixture
def xero():
    http = FakeHttp()
    c = X.XeroConnector(None, "tenant-1", "tok", "refresh", datetime.utcnow() + timedelta(hours=1), http=http)
    return c, http


def test_accounts_are_typed_onto_the_ledger_contract(xero):
    c, http = xero
    accts = {a["id"]: a for a in c.accounts()}
    assert "999" not in accts
    assert accts["090"]["account_type"] == "Bank" and accts["610"]["account_type"] == "Accounts Receivable"
    assert accts["800"]["account_type"] == "Accounts Payable" and accts["200"]["account_type"] == "Income"
    assert accts["469"]["account_type"] == "Expense"
    assert http.calls[0][2]["xero-tenant-id"] == "tenant-1"


def test_trial_balance_uses_ytd_columns_and_balances(xero):
    c, _ = xero
    tb = {r["account_id"]: r["balance"] for r in c.ledger_trial_balance(date(2026, 10, 1), date(2026, 10, 31))}
    assert tb == {"090": 40000.0, "610": 13000.0, "800": -3000.0, "970": -12000.0, "200": -48000.0, "469": 10000.0}
    assert round(sum(tb.values()), 2) == 0


def test_journals_are_read_as_posting_lines_in_the_period(xero):
    c, http = xero
    lines = c.ledger_gl_detail(date(2026, 10, 1), date(2026, 10, 31))
    assert {(l["account_id"], l["txn_date"]) for l in lines} == {
        ("610", "2026-10-06"), ("200", "2026-10-06"), ("469", "2026-10-30"), ("090", "2026-10-30")}
    inv = next(l for l in lines if l["account_id"] == "610")
    assert inv["doc_number"] == "INV-1" and inv["amount"] == 5000.0
    assert any(p and p.get("offset") == 0 for _, p, _ in http.calls)


def test_test_connection_reads_the_organisation(xero):
    c, _ = xero
    r = c.test_connection()
    assert r.ok and "Acme NZ" in r.message and c.currency == "NZD"


def test_xero_dates_and_authorize_url(monkeypatch):
    ms = int(datetime(2026, 10, 30, tzinfo=timezone.utc).timestamp() * 1000)
    assert X.xero_date(f"/Date({ms}+0000)/") == "2026-10-30"
    assert X.xero_date("2026-10-31T00:00:00") == "2026-10-31"
    monkeypatch.setattr(X.settings, "XERO_CLIENT_ID", "cid")
    q = parse_qs(urlparse(X.build_authorize_url("st", "https://app/cb")).query)
    assert q["client_id"] == ["cid"] and "offline_access" in q["scope"][0] and q["state"] == ["st"]


def test_expired_token_is_refreshed_and_rotated(monkeypatch):
    http = FakeHttp()
    c = X.XeroConnector(None, "tenant-1", None, "old-refresh", None, http=http)
    monkeypatch.setattr(X, "_token_request", lambda data: {"access_token": "new", "refresh_token": "rotated",
                                                           "expires_in": 1800} if data["refresh_token"] == "old-refresh" else None)
    c.accounts()
    assert c._access_token == "new" and c._refresh_token == "rotated"
    assert http.calls[0][2]["Authorization"] == "Bearer new"

"""Tests for the standard ledger tables served by the QuickBooks connector
(app/connectors/ledger.py + the report parsers in quickbooks_connector.py).
HTTP to Intuit is mocked; fixtures follow the QBO report JSON shape."""
from datetime import date, datetime, timedelta
from unittest.mock import MagicMock, patch

import pytest

from app.connectors.ledger import LEDGER_SCHEMAS, LEDGER_TABLES, default_period, month_bounds
from app.connectors.quickbooks_connector import (
    QuickBooksConnector,
    flatten_general_ledger,
    flatten_pnl_by_month,
    trial_balance_rows,
)

HEADER = {"Currency": "USD"}

PNL_FIXTURE = {
    "Header": {**HEADER, "SummarizeColumnsBy": "Month"},
    "Columns": {
        "Column": [
            {"ColTitle": "", "ColType": "Account", "MetaData": [{"Name": "ColKey", "Value": "account"}]},
            {"ColTitle": "Sep 2026", "ColType": "Money", "MetaData": [
                {"Name": "StartDate", "Value": "2026-09-01"}, {"Name": "EndDate", "Value": "2026-09-30"},
                {"Name": "ColKey", "Value": "Sep 2026"}]},
            {"ColTitle": "Oct 2026", "ColType": "Money", "MetaData": [
                {"Name": "StartDate", "Value": "2026-10-01"}, {"Name": "EndDate", "Value": "2026-10-31"},
                {"Name": "ColKey", "Value": "Oct 2026"}]},
            {"ColTitle": "Total", "ColType": "Money", "MetaData": [{"Name": "ColKey", "Value": "total"}]},
        ]
    },
    "Rows": {"Row": [
        {"type": "Section", "group": "Income",
         "Header": {"ColData": [{"value": "Income"}, {"value": ""}, {"value": ""}, {"value": ""}]},
         "Rows": {"Row": [
             {"type": "Data", "ColData": [{"value": "Design income", "id": "82"}, {"value": "1200.00"}, {"value": "1500.00"}, {"value": "2700.00"}]},
             {"type": "Section",
              "Header": {"ColData": [{"value": "Landscaping Services", "id": "45"}, {"value": "100.00"}, {"value": ""}, {"value": "100.00"}]},
              "Rows": {"Row": [
                  {"type": "Data", "ColData": [{"value": "Job Materials", "id": "46"}, {"value": ""}, {"value": "300.00"}, {"value": "300.00"}]},
              ]},
              "Summary": {"ColData": [{"value": "Total Landscaping Services"}, {"value": "100.00"}, {"value": "300.00"}, {"value": "400.00"}]}},
         ]},
         "Summary": {"ColData": [{"value": "Total Income"}, {"value": "1300.00"}, {"value": "1800.00"}, {"value": "3100.00"}]}},
        {"type": "Section", "group": "GrossProfit",
         "Summary": {"ColData": [{"value": "Gross Profit"}, {"value": "1300.00"}, {"value": "1800.00"}, {"value": "3100.00"}]}},
        {"type": "Section", "group": "Expenses",
         "Header": {"ColData": [{"value": "Expenses"}, {"value": ""}, {"value": ""}, {"value": ""}]},
         "Rows": {"Row": [
             {"type": "Data", "ColData": [{"value": "Advertising", "id": "7"}, {"value": "74.86"}, {"value": ""}, {"value": "74.86"}]},
         ]},
         "Summary": {"ColData": [{"value": "Total Expenses"}, {"value": "74.86"}, {"value": ""}, {"value": "74.86"}]}},
        {"type": "Section", "group": "NetIncome",
         "Summary": {"ColData": [{"value": "Net Income"}, {"value": "1225.14"}, {"value": "1800.00"}, {"value": "3025.14"}]}},
    ]},
}

GL_FIXTURE = {
    "Header": HEADER,
    "Columns": {"Column": [
        {"ColTitle": "Date", "ColType": "Date", "MetaData": [{"Name": "ColKey", "Value": "tx_date"}]},
        {"ColTitle": "Transaction Type", "ColType": "String", "MetaData": [{"Name": "ColKey", "Value": "txn_type"}]},
        {"ColTitle": "Num", "ColType": "String", "MetaData": [{"Name": "ColKey", "Value": "doc_num"}]},
        {"ColTitle": "Name", "ColType": "String", "MetaData": [{"Name": "ColKey", "Value": "name"}]},
        {"ColTitle": "Memo/Description", "ColType": "String", "MetaData": [{"Name": "ColKey", "Value": "memo"}]},
        {"ColTitle": "Split", "ColType": "String", "MetaData": [{"Name": "ColKey", "Value": "split_acc"}]},
        {"ColTitle": "Amount", "ColType": "Money", "MetaData": [{"Name": "ColKey", "Value": "subt_nat_amount"}]},
        {"ColTitle": "Balance", "ColType": "Money", "MetaData": [{"Name": "ColKey", "Value": "rbal_nat_amount"}]},
    ]},
    "Rows": {"Row": [
        {"type": "Section",
         "Header": {"ColData": [{"value": "Checking", "id": "35"}, {"value": ""}, {"value": ""}, {"value": ""}, {"value": ""}, {"value": ""}, {"value": ""}, {"value": "1000.00"}]},
         "Rows": {"Row": [
             {"type": "Data", "ColData": [{"value": "Beginning Balance"}, {"value": ""}, {"value": ""}, {"value": ""}, {"value": ""}, {"value": ""}, {"value": ""}, {"value": "1000.00"}]},
             {"type": "Data", "ColData": [{"value": "2026-10-03"}, {"value": "Deposit", "id": "143"}, {"value": ""}, {"value": "Amy's Bird Sanctuary", "id": "1"}, {"value": "October retainer"}, {"value": "Design income", "id": "82"}, {"value": "1500.00"}, {"value": "2500.00"}]},
             {"type": "Data", "ColData": [{"value": "2026-10-09"}, {"value": "Expense", "id": "150"}, {"value": "1001"}, {"value": "Lee Advertising", "id": "9"}, {"value": ""}, {"value": "Advertising", "id": "7"}, {"value": "-74.86"}, {"value": "2425.14"}]},
         ]},
         "Summary": {"ColData": [{"value": "Total for Checking"}, {"value": ""}, {"value": ""}, {"value": ""}, {"value": ""}, {"value": ""}, {"value": "1425.14"}, {"value": ""}]}},
        {"type": "Section", "Header": {"ColData": [{"value": "Not Specified"}]}, "Rows": {"Row": []}},
    ]},
}

TB_FIXTURE = {
    "Header": HEADER,
    "Columns": {"Column": [{"ColTitle": "", "ColType": "Account"}, {"ColTitle": "Debit", "ColType": "Money"}, {"ColTitle": "Credit", "ColType": "Money"}]},
    "Rows": {"Row": [
        {"type": "Data", "ColData": [{"value": "Checking", "id": "35"}, {"value": "1425.14"}, {"value": ""}]},
        {"type": "Data", "ColData": [{"value": "Design income", "id": "82"}, {"value": ""}, {"value": "1425.14"}]},
        {"type": "Section", "group": "GrandTotal", "Summary": {"ColData": [{"value": "TOTAL"}, {"value": "1425.14"}, {"value": "1425.14"}]}},
    ]},
}


def _cols(table):
    return [name for name, _ in LEDGER_SCHEMAS[table]]


# --- ledger helpers ---------------------------------------------------------

def test_default_period_is_last_full_month_and_trailing_year():
    today = date(2026, 11, 18)
    assert default_period("trial_balance", today) == (date(2026, 10, 1), date(2026, 10, 31))
    assert default_period("gl_detail", today) == (date(2026, 10, 1), date(2026, 10, 31))
    assert default_period("pnl_by_month", today) == (date(2025, 11, 1), date(2026, 10, 31))


def test_default_period_crosses_year_boundary():
    assert default_period("trial_balance", date(2026, 1, 5)) == (date(2025, 12, 1), date(2025, 12, 31))


def test_month_bounds():
    assert month_bounds(date(2026, 2, 14)) == (date(2026, 2, 1), date(2026, 2, 28))
    assert month_bounds(date(2026, 12, 31)) == (date(2026, 12, 1), date(2026, 12, 31))


# --- trial balance ------------------------------------------------------------

def test_trial_balance_rows_standard_shape_and_balance():
    rows = trial_balance_rows(TB_FIXTURE, "Craig's Design", date(2026, 10, 1), date(2026, 10, 31))
    assert [r["account_id"] for r in rows] == ["35", "82"]
    assert all(list(r.keys()) == _cols("trial_balance") for r in rows)
    checking, income = rows
    assert checking["balance"] == 1425.14 and checking["credit"] == 0.0
    assert income["balance"] == -1425.14
    assert checking["entity"] == "Craig's Design" and checking["currency"] == "USD"
    assert checking["period_start"] == "2026-10-01" and checking["period_end"] == "2026-10-31"
    assert round(sum(r["balance"] for r in rows), 2) == 0.0


# --- P&L by month ---------------------------------------------------------------

def test_pnl_by_month_one_row_per_account_per_month_without_totals():
    rows = flatten_pnl_by_month(PNL_FIXTURE, "Co")
    got = {(r["account_id"], r["month"]): r["amount"] for r in rows}
    assert got == {
        ("82", "2026-09"): 1200.0,
        ("82", "2026-10"): 1500.0,
        ("45", "2026-09"): 100.0,   # parent account's own postings, from its Section header
        ("46", "2026-10"): 300.0,
        ("7", "2026-09"): 74.86,
    }
    assert all(list(r.keys()) == _cols("pnl_by_month") for r in rows)


def test_pnl_by_month_sections_and_month_bounds():
    rows = {(r["account_id"], r["month"]): r for r in flatten_pnl_by_month(PNL_FIXTURE, "Co")}
    assert rows[("82", "2026-10")]["section"] == "Income"
    assert rows[("46", "2026-10")]["section"] == "Income"
    assert rows[("7", "2026-09")]["section"] == "Expenses"
    assert rows[("82", "2026-10")]["month_start"] == "2026-10-01"
    assert rows[("82", "2026-10")]["month_end"] == "2026-10-31"


def test_pnl_by_month_ties_to_report_totals():
    rows = flatten_pnl_by_month(PNL_FIXTURE, "Co")
    oct_income = sum(r["amount"] for r in rows if r["month"] == "2026-10" and r["section"] == "Income")
    assert oct_income == 1800.0  # "Total Income" for Oct in the fixture


# --- general ledger ---------------------------------------------------------------

def test_general_ledger_postings_only():
    rows = flatten_general_ledger(GL_FIXTURE, "Co")
    assert len(rows) == 2  # Beginning Balance and Total rows dropped
    assert all(list(r.keys()) == _cols("gl_detail") for r in rows)
    deposit, expense = rows
    assert deposit == {
        "entity": "Co", "account_id": "35", "account_name": "Checking",
        "txn_date": "2026-10-03", "txn_type": "Deposit", "txn_id": "143", "doc_number": None,
        "counterparty": "Amy's Bird Sanctuary", "memo": "October retainer",
        "split_account": "Design income", "amount": 1500.0, "currency": "USD",
    }
    assert expense["amount"] == -74.86 and expense["doc_number"] == "1001"


def test_general_ledger_falls_back_to_column_titles():
    fixture = {**GL_FIXTURE, "Columns": {"Column": [
        {k: v for k, v in c.items() if k != "MetaData"} for c in GL_FIXTURE["Columns"]["Column"]
    ]}}
    rows = flatten_general_ledger(fixture, "Co")
    assert [r["amount"] for r in rows] == [1500.0, -74.86]


def test_parsers_handle_empty_reports():
    assert flatten_pnl_by_month({}, "Co") == []
    assert flatten_general_ledger({}, "Co") == []
    assert trial_balance_rows({}, "Co", date(2026, 10, 1), date(2026, 10, 31)) == []


# --- connector wiring ---------------------------------------------------------------

def _connector():
    return QuickBooksConnector(
        data_source_id=1, org_id=1, realm_id="123145", environment="sandbox",
        access_token="valid-token", refresh_token="refresh-token",
        access_token_expires_at=datetime.utcnow() + timedelta(hours=1),
    )


def _resp(payload):
    r = MagicMock()
    r.status_code = 200
    r.json.return_value = payload
    return r


def _router(reports):
    """requests.get side effect answering by URL: company info or a named report."""
    def get(url, params=None, **kwargs):
        if "/companyinfo/" in url:
            return _resp({"CompanyInfo": {"CompanyName": "Craig's Design"}})
        return _resp(reports[url.rsplit("/", 1)[-1]])
    return get


def _report_calls(mock_get):
    return [c for c in mock_get.call_args_list if "/reports/" in c.args[0]]


@patch("app.connectors.quickbooks_connector.requests.get")
def test_ledger_methods_send_date_range_and_report_names(mock_get):
    mock_get.side_effect = _router({"ProfitAndLoss": PNL_FIXTURE, "GeneralLedger": GL_FIXTURE})
    conn = _connector()
    rows = conn.ledger_pnl_by_month(date(2026, 9, 1), date(2026, 10, 31))
    (report_call,) = _report_calls(mock_get)
    assert report_call.args[0].endswith("/v3/company/123145/reports/ProfitAndLoss")
    assert report_call.kwargs["params"] == {
        "start_date": "2026-09-01", "end_date": "2026-10-31", "summarize_column_by": "Month",
    }
    assert rows[0]["entity"] == "Craig's Design"

    # Company name is cached: a second ledger read makes only the report call.
    conn.ledger_gl_detail(date(2026, 10, 1), date(2026, 10, 31))
    assert sum("/companyinfo/" in c.args[0] for c in mock_get.call_args_list) == 1
    assert _report_calls(mock_get)[-1].args[0].endswith("/reports/GeneralLedger")


def test_ledger_rejects_inverted_range():
    with pytest.raises(ValueError):
        _connector().ledger_trial_balance(date(2026, 10, 31), date(2026, 10, 1))


@patch("app.connectors.quickbooks_connector.requests.get")
def test_read_table_serves_ledger_tables_with_default_period(mock_get):
    mock_get.side_effect = _router({"TrialBalance": TB_FIXTURE})
    df = _connector().read_table("trial_balance")
    assert set(LEDGER_TABLES) <= {t.name for t in _connector().list_tables()}
    assert df.columns == _cols("trial_balance")
    assert df.height == 2
    start, end = default_period("trial_balance")
    params = _report_calls(mock_get)[0].kwargs["params"]
    assert (params["start_date"], params["end_date"]) == (start.isoformat(), end.isoformat())

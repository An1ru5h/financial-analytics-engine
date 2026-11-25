"""The NetSuite verification script (scripts/verify_netsuite.py), run against
the simulated NetSuite the connector tests use."""
import pytest

from app.connectors import netsuite_connector as NS
from scripts import verify_netsuite as V
from test_close_ledgers import FakeNetSuite, _Resp

OCTOBER = [{"id": "10", "periodname": "Oct 2026", "startdate": "2026-10-01", "enddate": "2026-10-31", "closed": "T"}]
FOUR_FOUR_FIVE = [{"id": "10", "periodname": "P10 FY26", "startdate": "2026-09-27", "enddate": "2026-10-31", "closed": "T"}]

NS_TB = b"Sidwell Test Co\nTrial Balance\nEnd of Oct 2026\n\nAccount,Debit,Credit\n" \
        b"1000 - Checking,\"$9,700.00\",\n3000 - Equity,,\"$6,200.00\"\n4000 - Sales,,\"$5,000.00\"\n" \
        b"6000 - Advertising,\"$1,500.00\",\nTotal,\"$11,200.00\",\"$11,200.00\"\n"


def ns_is(sales="5,000.00"):
    return (f"Sidwell Test Co\nIncome Statement\nOct 2026\n\nFinancial Row,Amount\nIncome,\n4000 - Sales,\"{sales}\"\n"
            "Total - Income,\"5,000.00\"\nExpense,\n6000 - Advertising,\"1,500.00\"\nTotal - Expense,\"1,500.00\"\n"
            "Net Income,\"3,500.00\"\n").encode()


class FakeWithPeriods(FakeNetSuite):
    def __init__(self, periods):
        super().__init__()
        self.periods = periods

    def __call__(self, url, params=None, json=None, headers=None, timeout=None):
        if "FROM accountingperiod" in json["q"]:
            return _Resp(200, {"items": [dict(p) for p in self.periods], "hasMore": False})
        return super().__call__(url, params=params, json=json, headers=headers, timeout=timeout)


def _conn():
    return NS.NetSuiteConnector("1234567_SB1", "consumer-key-x", "consumer-secret", "token-id-xyz", "token-secret")


def _status(report):
    return {c["check"]: c["status"] for c in report.checks}


def test_a_matching_account_passes_every_check(monkeypatch, tmp_path):
    monkeypatch.setattr(NS.requests, "post", FakeWithPeriods(OCTOBER))
    (tmp_path / "tb.csv").write_bytes(NS_TB)
    (tmp_path / "is.csv").write_bytes(ns_is())
    report = V.run_checks(_conn(), "2026-10", str(tmp_path / "tb.csv"), str(tmp_path / "is.csv"))
    assert not report.failed, report.checks
    assert _status(report) == {
        "Connect": "PASS", "Posting period": "PASS", "Account types": "PASS", "Posting lines": "PASS",
        "Trial balance balances": "PASS", "Roll-forward": "PASS", "Matches NetSuite's trial balance": "PASS",
        "Matches NetSuite's income statement": "PASS", "Time": "PASS"}
    lines = next(c for c in report.checks if c["check"] == "Posting lines")
    assert lines["lines"] == 4  # the 31 Oct cheque posted to November is left out, as the close does


def test_a_four_four_five_calendar_fails_with_the_reason(monkeypatch):
    monkeypatch.setattr(NS.requests, "post", FakeWithPeriods(FOUR_FOUR_FIVE))
    report = V.run_checks(_conn(), "2026-10")
    period = next(c for c in report.checks if c["check"] == "Posting period")
    assert period["status"] == "FAIL" and "4-4-5" in period["detail"] and "P10 FY26" in period["detail"]


def test_a_difference_from_netsuites_own_report_fails(monkeypatch, tmp_path):
    monkeypatch.setattr(NS.requests, "post", FakeWithPeriods(OCTOBER))
    (tmp_path / "is.csv").write_bytes(ns_is(sales="5,010.00"))
    report = V.run_checks(_conn(), "2026-10", compare_pnl=str(tmp_path / "is.csv"))
    check = next(c for c in report.checks if c["check"] == "Matches NetSuite's income statement")
    assert check["status"] == "FAIL" and check["differ"] == [{"number": "4000", "sidwell": 5000.0, "netsuite": 5010.0}]


def test_bad_credentials_and_missing_settings_stop_early(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(NS.requests, "post", lambda *a, **k: _Resp(401, {}))
    report = V.run_checks(_conn(), "2026-10")
    assert [c["check"] for c in report.checks] == ["Connect"] and report.failed

    for k in V.ENV.values():
        monkeypatch.delenv(k, raising=False)
    assert V.main(["--month", "2026-10"]) == 2
    assert "NETSUITE_ACCOUNT_ID" in capsys.readouterr().err

    env = tmp_path / "netsuite.env"
    env.write_text("NETSUITE_ACCOUNT_ID=1234567_SB1\nNETSUITE_CONSUMER_KEY=consumer-key-x\n"
                   "NETSUITE_CONSUMER_SECRET=consumer-secret\nNETSUITE_TOKEN_ID=token-id-xyz\n"
                   "NETSUITE_TOKEN_SECRET=token-secret\n")
    monkeypatch.setattr(NS.requests, "post", FakeWithPeriods(OCTOBER))
    out = tmp_path / "report.json"
    assert V.main(["--month", "2026-10", "--env-file", str(env), "--out", str(out)]) == 0
    text = out.read_text()
    assert "1234567_SB1" in text and "consumer-secret" not in text and "token-secret" not in text

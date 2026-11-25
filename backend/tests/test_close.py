"""Tests for the month-end close PoC (app/close/, app/api/close.py).

A fake ledger source stands in for QuickBooks and a fake LLM for the model,
so these run offline. The fake ledger is internally consistent (TB balances,
P&L = GL, bank roll-forward ties) so failures point at the close code."""
import json
from datetime import date

import polars as pl
import pytest

from app.close import checks as C
from app.close import engine
from app.close import explain as X
from app.close.inputs import generate_demo_bank_statement, generate_demo_budget, pick_bank_account
from app.connectors.ledger import LedgerSource
from app.db import models

E = "Test Co"


def _gl(account_id, name, d, amount, txn_id, txn_type="Expense", cp=None):
    return {"entity": E, "account_id": account_id, "account_name": name, "txn_date": d, "txn_type": txn_type,
            "txn_id": txn_id, "doc_number": None, "counterparty": cp, "memo": None, "split_account": None,
            "amount": amount, "currency": "USD"}


def _pnl(account_id, name, section, month, amount):
    return {"entity": E, "month": month, "month_start": f"{month}-01", "month_end": f"{month}-28",
            "section": section, "account_id": account_id, "account_name": name, "amount": amount, "currency": "USD"}


# October: revenue 5000 from Acme (deposited), advertising 1800 (paid by cheque),
# rent 1000 (paid). Checking opens at 10,000.
GL_OCT = [
    _gl("1", "Sales", "2026-10-05", 5000.0, "101", "Invoice", "Acme"),
    _gl("2", "Advertising", "2026-10-10", 1500.0, "102", "Expense", "AdCo"),
    _gl("2", "Advertising", "2026-10-20", 300.0, "103", "Expense", "Billboards Ltd"),
    _gl("3", "Rent", "2026-10-01", 1000.0, "104", "Expense", "Landlord"),
    _gl("9", "Checking", "2026-10-06", 5000.0, "201", "Deposit", "Acme"),
    _gl("9", "Checking", "2026-10-12", -1500.0, "202", "Expense", "AdCo"),
    _gl("9", "Checking", "2026-10-25", -300.0, "203", "Check", "Billboards Ltd"),
    _gl("9", "Checking", "2026-10-02", -1000.0, "204", "Expense", "Landlord"),
]
GL_SEP = [
    _gl("1", "Sales", "2026-09-05", 4800.0, "91", "Invoice", "Acme"),
    _gl("2", "Advertising", "2026-09-10", 400.0, "92", "Expense", "AdCo"),
    _gl("3", "Rent", "2026-09-01", 1000.0, "93", "Expense", "Landlord"),
]
PNL = (
    [_pnl("1", "Sales", "Income", m, a) for m, a in (("2026-07", 4700.0), ("2026-08", 4900.0), ("2026-09", 4800.0), ("2026-10", 5000.0))]
    + [_pnl("2", "Advertising", "Expenses", m, a) for m, a in (("2026-07", 400.0), ("2026-08", 420.0), ("2026-09", 400.0), ("2026-10", 1800.0))]
    + [_pnl("3", "Rent", "Expenses", m, 1000.0) for m in ("2026-07", "2026-08", "2026-09", "2026-10")]
)
NET_INCOME = {"2026-07": 3300.0, "2026-08": 3480.0, "2026-09": 3400.0, "2026-10": 2200.0}


def _tb(checking, retained):
    return [
        {"entity": E, "period_start": "", "period_end": "", "account_id": "9", "account_name": "Checking",
         "debit": checking, "credit": 0.0, "balance": checking, "currency": "USD"},
        {"entity": E, "period_start": "", "period_end": "", "account_id": "50", "account_name": "Equity",
         "debit": 0.0, "credit": retained, "balance": -retained, "currency": "USD"},
    ]


ACCOUNTS = [
    {"id": "1", "name": "Sales", "account_type": "Income"},
    {"id": "2", "name": "Advertising", "account_type": "Expense"},
    {"id": "3", "name": "Rent", "account_type": "Expense"},
    {"id": "9", "name": "Checking", "account_type": "Bank"},
    {"id": "50", "name": "Equity", "account_type": "Equity"},
]


class FakeLedger(LedgerSource):
    def __init__(self, gl_oct=None):
        self.gl_oct = gl_oct or GL_OCT

    def read_table(self, table, columns=None, limit=None):
        assert table == "accounts"
        return pl.DataFrame(ACCOUNTS)

    def ledger_trial_balance(self, start, end):
        return _tb(12200.0, 12200.0) if start.month == 10 else _tb(10000.0, 10000.0)

    def ledger_pnl_by_month(self, start, end):
        self._reported_net_income = NET_INCOME
        return PNL

    def ledger_gl_detail(self, start, end):
        return self.gl_oct if start.month == 10 else GL_SEP


def good_llm(messages):
    facts = json.loads(messages[1]["content"].split("Facts:\n", 1)[1])
    top = facts["drivers"][0]
    return json.dumps({
        "explanation": f"{top['counterparty']} spend of ${abs(top['this_month']):,.2f} drove the variance.",
        "nature": "one-off", "cited_txn_ids": top["txn_ids"][:1] or [facts["postings"][0]["txn_id"]],
    })


# --- inputs -------------------------------------------------------------------------

def test_demo_budget_is_deterministic_and_labelled():
    a, b = generate_demo_budget(PNL, "2026-10"), generate_demo_budget(PNL, "2026-10")
    assert a == b and a["generated"] and "Demo budget" in a["label"]
    by = {l["account_id"]: l["amount"] for l in a["lines"]}
    assert set(by) == {"1", "2", "3"}
    assert 0.8 * 4800 - 10 <= by["1"] <= 1.2 * 4800 + 10  # around the Jul–Sep average


def test_demo_bank_statement_plants_items_and_balances():
    postings = [p for p in GL_OCT if p["account_id"] == "9"]
    st = generate_demo_bank_statement(postings, "9", "Checking", date(2026, 10, 1), date(2026, 10, 31), 12200.0)
    descs = [l["description"] for l in st["lines"]]
    assert "MONTHLY SERVICE FEE" in descs and any("UNIDENTIFIED" in d for d in descs)
    assert not any(l["amount"] == -300.0 for l in st["lines"])  # the cheque is held back
    assert st["opening_balance"] == 10000.0
    assert C.same(st["closing_balance"], st["opening_balance"] + sum(l["amount"] for l in st["lines"]))


def test_pick_bank_account():
    assert pick_bank_account(ACCOUNTS, GL_OCT)["id"] == "9"
    assert pick_bank_account([a for a in ACCOUNTS if a["id"] != "9"], GL_OCT) is None


# --- checks -------------------------------------------------------------------------

def test_tie_outs_pass_on_consistent_books():
    mapping = C.auto_mapping(ACCOUNTS, PNL)
    checks = C.tie_out_checks("2026-10", _tb(12200.0, 12200.0), _tb(10000.0, 10000.0), PNL, NET_INCOME, GL_OCT, mapping, "9")
    assert {c["id"]: c["status"] for c in checks} == {
        "tb_balances": "pass", "pnl_vs_gl": "pass", "net_income": "pass", "mapping_complete": "pass", "bank_rollforward": "pass"}


def test_tie_outs_catch_breaks():
    mapping = C.auto_mapping(ACCOUNTS, PNL)
    gl = [p for p in GL_OCT if p["txn_id"] != "103"]  # an advertising posting missing from the GL
    checks = {c["id"]: c for c in C.tie_out_checks(
        "2026-10", _tb(12200.0, 12000.0), _tb(10000.0, 10000.0), PNL, {"2026-10": 2000.0}, gl, mapping, "9")}
    assert checks["tb_balances"]["status"] == "fail" and checks["tb_balances"]["difference"] == -200.0
    assert checks["pnl_vs_gl"]["breaks"][0]["account_id"] == "2"
    assert checks["net_income"]["status"] == "fail"
    assert checks["bank_rollforward"]["status"] == "pass"


def test_unmapped_account_is_reported():
    mapping = C.auto_mapping([a for a in ACCOUNTS if a["id"] != "3"], [r for r in PNL if r["account_id"] != "3"])
    checks = {c["id"]: c for c in C.tie_out_checks("2026-10", _tb(1, 1), _tb(1, 1), PNL, {}, GL_OCT, mapping, None)}
    assert checks["mapping_complete"]["status"] == "fail"
    assert checks["mapping_complete"]["breaks"] == [{"account_id": "3", "account_name": "Rent"}]


def test_bank_reconciliation_matches_and_explains_the_difference():
    postings = [p for p in GL_OCT if p["account_id"] == "9"]
    st = generate_demo_bank_statement(postings, "9", "Checking", date(2026, 10, 1), date(2026, 10, 31), 12200.0)
    rec = C.reconcile_bank(postings, st, 12200.0)
    assert len(rec["matched"]) == 3
    assert [p["txn_id"] for p in rec["unmatched_ledger"]] == ["203"]
    assert sorted(b["amount"] for b in rec["unmatched_bank"]) == [-15.0, 620.0]
    assert rec["reconciled"] and rec["unexplained_difference"] == 0.0


def test_bank_reconciliation_flags_an_unexplained_difference():
    postings = [p for p in GL_OCT if p["account_id"] == "9"]
    st = generate_demo_bank_statement(postings, "9", "Checking", date(2026, 10, 1), date(2026, 10, 31), 12200.0)
    st = {**st, "closing_balance": st["closing_balance"] + 50}
    rec = C.reconcile_bank(postings, st, 12200.0)
    assert not rec["reconciled"] and rec["unexplained_difference"] == 50.0


def test_variances_materiality_and_direction():
    budget = {"lines": [
        {"account_id": "1", "account_name": "Sales", "section": "Income", "amount": 5500.0},
        {"account_id": "2", "account_name": "Advertising", "section": "Expenses", "amount": 400.0},
        {"account_id": "3", "account_name": "Rent", "section": "Expenses", "amount": 1000.0},
    ]}
    mapping = C.auto_mapping(ACCOUNTS, PNL)
    v = {x["account_id"]: x for x in C.compute_variances(PNL, "2026-10", "2026-09", budget, mapping, 500.0, 0.10)}
    assert v["2"]["variance"] == 1400.0 and v["2"]["material"] and not v["2"]["favourable"]
    # Sales is $500 under a $5,500 budget: threshold max($500, 10% x $5,500) = $550, so not material.
    assert v["1"]["variance"] == -500.0 and not v["1"]["material"] and not v["1"]["favourable"]
    assert v["1"]["threshold"] == 550.0
    assert not v["3"]["material"]
    assert v["2"]["prior"] == 400.0 and v["2"]["reporting_line"] == "Operating expenses"


# --- explanations ---------------------------------------------------------------------

def _facts():
    line = {"account_id": "2", "account_name": "Advertising", "section": "Expenses", "actual": 1800.0,
            "budget": 400.0, "prior": 400.0, "variance": 1400.0, "variance_pct": 3.5}
    return X.driver_facts(line, GL_OCT, GL_SEP)


def test_driver_facts_rank_changes_by_counterparty():
    f = _facts()
    assert f["drivers"][0]["counterparty"] == "AdCo" and f["drivers"][0]["change"] == 1100.0
    assert f["drivers"][1]["counterparty"] == "Billboards Ltd" and f["drivers"][1]["txn_ids"] == ["103"]


def test_validate_accepts_grounded_answers():
    ok = {"explanation": "AdCo spend rose to $1,500.00 from $400.00, 350.0% over budget overall.",
          "nature": "one-off", "cited_txn_ids": ["102"]}
    assert X.validate(ok, _facts()) is None


@pytest.mark.parametrize("answer,reason", [
    ({"explanation": "AdCo spent $9,999.00.", "nature": "one-off", "cited_txn_ids": ["102"]}, "isn't in the facts"),
    ({"explanation": "AdCo spend rose.", "nature": "one-off", "cited_txn_ids": ["999"]}, "wasn't given"),
    ({"explanation": "AdCo spend rose.", "nature": "one-off", "cited_txn_ids": []}, "cited no"),
    ({"explanation": "AdCo spend rose.", "nature": "seasonal", "cited_txn_ids": ["102"]}, "unknown nature"),
    ({"explanation": "Up 80%.", "nature": "one-off", "cited_txn_ids": ["102"]}, "isn't in the facts"),
])
def test_validate_rejects_ungrounded_answers(answer, reason):
    assert reason in X.validate(answer, _facts())


def test_ai_explanation_falls_back_to_code_when_model_fails_or_invents():
    def broken(messages):
        raise RuntimeError("401 API key expired")

    def inventive(messages):
        return json.dumps({"explanation": "A $7,777.00 campaign.", "nature": "one-off", "cited_txn_ids": ["102"]})

    for llm, reason in ((broken, "AI unavailable"), (inventive, "isn't in the facts")):
        out = X.ai_explanation(_facts(), llm)
        assert out["explained_by"] == "code" and reason in out["rejected_reason"]
        assert "AdCo" in out["explanation"] and out["cited_txn_ids"]

    good = X.ai_explanation(_facts(), good_llm)
    assert good["explained_by"] == "ai" and good["cited_txn_ids"] == ["102"]


# --- engine + API -------------------------------------------------------------------

@pytest.fixture
def close_client(db_session, make_org_owner, authed_client, monkeypatch):
    user = make_org_owner()
    src = models.DataSource(org_id=user.org_id, name="QuickBooks Online", kind="quickbooks", status="connected",
                            config_json={"realm_id": "1"})
    db_session.add(src)
    db_session.commit()
    monkeypatch.setattr(engine, "_ledger_connector", lambda s: FakeLedger())
    monkeypatch.setattr(X, "default_llm", good_llm)
    return authed_client(user), src


def act_as(user):
    """Switch who the test client is signed in as (the override is app-wide)."""
    from app.core.auth import get_current_user
    from app.main import app

    app.dependency_overrides[get_current_user] = lambda: user


@pytest.fixture
def reviewer(close_client, db_session):
    """A second person in the same organisation, who didn't run the close."""
    import uuid

    _, src = close_client
    u = models.User(firebase_uid=f"rev-{uuid.uuid4().hex}", email=f"rev-{uuid.uuid4().hex[:6]}@example.com",
                    name="Rae Reviewer", org_id=src.org_id, role="member")
    db_session.add(u)
    db_session.commit()
    db_session.refresh(u)
    return u


def test_close_end_to_end_via_api(close_client, reviewer, db_session):
    api, src = close_client
    preparer = db_session.query(models.User).filter_by(org_id=src.org_id, role="owner").first()
    assert [s["id"] for s in api.get("/api/close/sources").json()] == [src.id]

    state = api.post("/api/close/periods", json={"data_source_id": src.id, "month": "2026-10"}).json()
    pid = state["period"]["id"]
    assert state["run"] is None and state["blockers"] == ["Run the close first."]

    state = api.post(f"/api/close/periods/{pid}/run").json()
    assert state["run"]["status"] == "succeeded" and state["run"]["snapshot_hash"]
    assert [s["id"] for s in state["steps"]] == ["collect", "match", "prove", "explain", "approve"]
    assert all(c["status"] == "pass" for c in state["tie_outs"])
    assert state["bank"]["reconciled"]
    kinds = sorted(e["kind"] for e in state["exceptions"])
    assert kinds == ["not_in_books", "not_in_books", "outstanding"]
    material = [v for v in state["variances"] if v["material"]]
    assert {v["account_name"] for v in material} >= {"Advertising"}
    adv = next(v for v in material if v["account_name"] == "Advertising")
    assert adv["explained_by"] == "ai" and adv["evidence"]["cited_txn_ids"]

    # Can't approve with an open material exception and unapproved lines.
    assert api.post(f"/api/close/periods/{pid}/approve").status_code == 409

    ach = next(e for e in state["exceptions"] if "UNIDENTIFIED" in e["title"])
    assert ach["material"]
    assert api.patch(f"/api/close/exceptions/{ach['id']}", json={"status": "resolved"}).status_code == 400  # needs a note
    r = api.patch(f"/api/close/exceptions/{ach['id']}", json={"status": "resolved", "note": "Customer prepayment, posted 3 Nov."})
    assert r.json()["status"] == "resolved" and r.json()["decided_by"]

    act_as(reviewer)  # the person who ran the close can't approve it
    for v in material:
        assert api.patch(f"/api/close/variances/{v['id']}", json={"status": "approved"}).json()["status"] == "approved"
    api.patch(f"/api/close/variances/{adv['id']}", json={"owner_comment": "Campaign pulled forward."})

    # Re-running keeps decisions: same numbers, so approvals and notes survive.
    act_as(preparer)
    state = api.post(f"/api/close/periods/{pid}/run").json()
    act_as(reviewer)
    assert next(e for e in state["exceptions"] if "UNIDENTIFIED" in e["title"])["status"] == "resolved"
    adv2 = next(v for v in state["variances"] if v["account_name"] == "Advertising")
    assert adv2["status"] == "approved" and adv2["owner_comment"] == "Campaign pulled forward."
    assert state["blockers"][0].startswith("You ran this close")  # as seen by the preparer...
    assert api.get(f"/api/close/periods/{pid}").json()["blockers"] == []  # ...but not by the reviewer

    state = api.post(f"/api/close/periods/{pid}/approve").json()
    assert state["period"]["status"] == "approved"
    assert api.post(f"/api/close/periods/{pid}/run").status_code == 409  # approved periods are locked
    assert api.patch(f"/api/close/variances/{adv2['id']}", json={"owner_comment": "x"}).status_code == 409

    pack = api.get(f"/api/close/periods/{pid}/evidence")
    assert pack.status_code == 200 and pack.content[:2] == b"PK"  # an xlsx (zip) file
    assert any(a["type"] == "close.approved" for a in state["activity"])

    assert api.post(f"/api/close/periods/{pid}/reopen").json()["period"]["status"] == "open"


def test_changed_numbers_withdraw_an_approval(close_client, reviewer, monkeypatch):
    api, src = close_client
    pid = api.post("/api/close/periods", json={"data_source_id": src.id, "month": "2026-10"}).json()["period"]["id"]
    state = api.post(f"/api/close/periods/{pid}/run").json()
    adv = next(v for v in state["variances"] if v["account_name"] == "Advertising")
    act_as(reviewer)
    assert api.patch(f"/api/close/variances/{adv['id']}", json={"status": "approved"}).status_code == 200

    changed = [dict(r) for r in PNL]
    for r in changed:
        if r["account_id"] == "2" and r["month"] == "2026-10":
            r["amount"] = 1900.0

    class Changed(FakeLedger):
        def ledger_pnl_by_month(self, start, end):
            self._reported_net_income = {**NET_INCOME, "2026-10": 2100.0}
            return changed

    monkeypatch.setattr(engine, "_ledger_connector", lambda s: Changed())
    state = api.post(f"/api/close/periods/{pid}/run").json()
    adv = next(v for v in state["variances"] if v["account_name"] == "Advertising")
    assert adv["status"] == "draft" and adv["evidence"]["changed_since_approval"]


def test_token_refresh_during_collect_does_not_lock_the_database(close_client, monkeypatch):
    """A QuickBooks read can refresh its OAuth token and save it in its own DB
    session (QuickBooksConnector._persist_tokens). On SQLite that save used to
    time out behind the close run's open write transaction."""
    from app.db.session import SessionLocal

    api, src = close_client
    src_id = src.id

    class Refreshing(FakeLedger):
        def ledger_gl_detail(self, start, end):
            s = SessionLocal()
            try:
                row = s.get(models.DataSource, src_id)
                row.secret_ciphertext = f"refreshed-{start.isoformat()}"
                s.commit()
            finally:
                s.close()
            return super().ledger_gl_detail(start, end)

    monkeypatch.setattr(engine, "_ledger_connector", lambda s: Refreshing())
    pid = api.post("/api/close/periods", json={"data_source_id": src.id, "month": "2026-10"}).json()["period"]["id"]
    api.post(f"/api/close/periods/{pid}/run")  # first run: creates the period's rows
    state = api.post(f"/api/close/periods/{pid}/run").json()
    assert state["run"]["status"] == "succeeded", state["run"]["error"]


def test_failed_run_is_recorded_not_raised(close_client, monkeypatch):
    api, src = close_client

    class Broken(FakeLedger):
        def ledger_gl_detail(self, start, end):
            raise RuntimeError("QuickBooks API error (401): token expired")

    monkeypatch.setattr(engine, "_ledger_connector", lambda s: Broken())
    pid = api.post("/api/close/periods", json={"data_source_id": src.id, "month": "2026-10"}).json()["period"]["id"]
    state = api.post(f"/api/close/periods/{pid}/run").json()
    assert state["run"]["status"] == "failed" and "token expired" in state["run"]["error"]
    assert state["steps"] == []


def test_periods_are_org_scoped(close_client, make_org_owner, authed_client):
    api, src = close_client
    pid = api.post("/api/close/periods", json={"data_source_id": src.id, "month": "2026-10"}).json()["period"]["id"]
    other = authed_client(make_org_owner())
    assert other.get(f"/api/close/periods/{pid}").status_code == 404
    assert other.post("/api/close/periods", json={"data_source_id": src.id, "month": "2026-10"}).status_code == 404


def test_rejects_bad_month_and_non_ledger_source(close_client, db_session):
    api, src = close_client
    assert api.post("/api/close/periods", json={"data_source_id": src.id, "month": "Oct 2026"}).status_code == 422
    src.kind = "postgres"
    db_session.commit()
    assert api.post("/api/close/periods", json={"data_source_id": src.id, "month": "2026-10"}).status_code == 400


# --- the customer's own bank statement and budget ----------------------------------------

from app.close import uploads as U  # noqa: E402

# A bank export as banks write them: preamble lines, money out / money in
# columns, newest first, a running balance, and one line from next month.
BANK_CSV = (
    "Statement for Checking ...1234\n"
    "Period: October 2026\n"
    "\n"
    "Date,Description,Withdrawals,Deposits,Balance\n"
    "11/02/2026,CHECK 203 BILLBOARDS,300.00,,\"12,185.00\"\n"
    "10/31/2026,MONTHLY SERVICE FEE,15.00,,\"12,485.00\"\n"
    "10/13/2026,ADCO PAYMENT,\"1,500.00\",,\"12,500.00\"\n"
    "10/07/2026,DEPOSIT ACME,,\"5,000.00\",\"14,000.00\"\n"
    "10/03/2026,LANDLORD RENT,\"1,000.00\",,\"9,000.00\"\n"
    "Closing balance,,,,\"12,185.00\"\n"
).encode()
OCT = (date(2026, 10, 1), date(2026, 10, 31))


@pytest.mark.parametrize("raw, value", [
    ("1,234.56", 1234.56), ("(1,234.56)", -1234.56), ("-$1,234.56", -1234.56), ("1,234.56-", -1234.56),
    ("1.234,56", 1234.56), ("250.00 CR", 250.0), ("250.00 DR", -250.0), ("£12", 12.0), ("", None), ("n/a", None),
])
def test_parse_money(raw, value):
    assert U.parse_money(raw) == value


def test_ambiguous_dates_pick_the_reading_that_fits_the_month():
    dates, note = U.parse_dates(["03/10/2026", "05/10/2026"], *OCT)  # 3 and 5 October, day-first
    assert dates == [date(2026, 10, 3), date(2026, 10, 5)] and "day-first" in note
    dates, note = U.parse_dates(["10/03/2026", "10/31/2026"], *OCT)  # only month-first fits 10/31
    assert dates[1] == date(2026, 10, 31) and note is None


def test_bank_statement_reads_a_real_export():
    out = U.parse_bank_statement(BANK_CSV, "chase.csv", *OCT)
    assert out["header_row"] == 4  # a file row number, as the user sees it in Excel
    assert out["mapping"]["debit"] == "Withdrawals" and out["mapping"]["credit"] == "Deposits"
    st = out["statement"]
    assert [l["amount"] for l in st["lines"]] == [-1000.0, 5000.0, -1500.0, -15.0]  # sorted by date
    assert st["closing_balance"] == 12485.0 and st["opening_balance"] == 10000.0  # newest-first balance column
    assert any("outside October 2026" in i["message"] for i in out["issues"])
    assert not any(i["level"] == "error" for i in out["issues"])


def test_bank_statement_without_balances_asks_for_the_closing_balance():
    csv_bytes = b"Posted Date,Payee,Amount\n2026-10-03,LANDLORD,-1000\n2026-10-07,ACME,5000\n"
    out = U.parse_bank_statement(csv_bytes, "bank.csv", *OCT)
    assert out["needs"] == ["closing_balance"] and out["statement"] is None
    out = U.parse_bank_statement(csv_bytes, "bank.csv", *OCT, closing_balance=14000.0)
    assert out["statement"]["opening_balance"] == 10000.0 and out["needs"] == []


def test_bank_statement_reports_missing_columns_and_wrong_month():
    out = U.parse_bank_statement(b"Foo,Bar\n1,2\n", "x.csv", *OCT)
    assert out["statement"] is None and any(i["level"] == "error" for i in out["issues"])
    out = U.parse_bank_statement(b"Date,Amount\n2026-08-01,5\n", "x.csv", *OCT, closing_balance=5.0)
    assert any("None of the 1 transactions are in October 2026" in i["message"] for i in out["issues"])
    with pytest.raises(U.UploadError):
        U.parse_bank_statement(b"%PDF-1.4", "statement.pdf", *OCT)


def _xlsx(rows, columns):
    import io
    import pandas as pd
    buf = io.BytesIO()
    pd.DataFrame(rows, columns=columns).to_excel(buf, index=False)
    return buf.getvalue()


def _budget_xlsx():
    return _xlsx([
        ["4000 · Sales", 4800, 5100, 5200],
        ["Advertising", -400, -500, -500],
        ["Rent", -1000, -1000, -1000],
        ["Total expenses", -1400, -1500, -1500],
        ["Travel", 0, -200, -200],
    ], ["Account", "Sep 2026", "Oct 2026", "Nov 2026"])


def test_budget_reads_a_wide_sheet_and_matches_ledger_accounts():
    out = U.parse_budget(_budget_xlsx(), "plan.xlsx", "2026-10", ACCOUNTS, PNL)
    assert out["mapping"]["amount"] == "Oct 2026" and out["months"] == ["2026-09", "2026-10", "2026-11"]
    by = {l["account_name"]: l["amount"] for l in out["budget"]["lines"]}
    assert by == {"Sales": 5100.0, "Advertising": 500.0, "Rent": 1000.0}  # expense signs flipped to the ledger's
    assert [u["account"] for u in out["unmatched"]] == ["Travel"]
    assert any("flipped" in i["message"] for i in out["issues"])
    assert out["summary"]["skipped_total_rows"] == 1


def test_budget_tells_apart_accounts_that_share_a_name():
    """QuickBooks sub-accounts often share a short name (Plants and Soil under
    income and under cost of goods sold). Headings above the rows or the full
    name settle it; with neither, the row is left out, never guessed."""
    accounts = [
        {"id": "10", "name": "Plants and Soil", "account_type": "Income", "fully_qualified_name": "Job Materials:Plants and Soil"},
        {"id": "11", "name": "Plants and Soil", "account_type": "Cost of Goods Sold", "fully_qualified_name": "Cost of Goods Sold:Plants and Soil"},
        {"id": "12", "name": "Equipment Rental", "account_type": "Expense", "fully_qualified_name": "Equipment Rental"},
        {"id": "13", "name": "Equipment Rental", "account_type": "Expense", "fully_qualified_name": "Job Expenses:Equipment Rental"},
    ]

    def parse(rows):
        csv_bytes = ("Account,Oct 2026\n" + "\n".join(",".join(r) for r in rows)).encode()
        out = U.parse_budget(csv_bytes, "b.csv", "2026-10", accounts, [])
        return {l["account_id"]: l["amount"] for l in (out["budget"] or {}).get("lines", [])}, out["unmatched"]

    got, unmatched = parse([["Plants and Soil", "100"], ["Equipment Rental", "50"]])
    assert got == {} and {u["reason"] for u in unmatched} == {"ambiguous"}
    assert "Job Expenses:Equipment Rental" in unmatched[1]["candidates"]

    got, _ = parse([["Income", ""], ["Plants and Soil", "100"], ["Total Income", ""],
                    ["Cost of Goods Sold", ""], ["Plants and Soil", "40"], ["Total Cost of Goods Sold", ""],
                    ["Expenses", ""], ["Equipment Rental", "50"], ["Job Expenses", ""], ["Equipment Rental", "20"]])
    assert got == {"10": 100.0, "11": 40.0, "12": 50.0, "13": 20.0}

    got, unmatched = parse([["Job Materials:Plants and Soil", "100"], ["Equipment Rental", "50"],
                            ["Job Expenses:Equipment Rental", "20"]])
    assert got == {"10": 100.0, "12": 50.0, "13": 20.0} and unmatched == []


def test_budget_without_the_period_month_says_so():
    out = U.parse_budget(_xlsx([["Sales", 1]], ["Account", "Jan 2026"]), "plan.xlsx", "2026-10", ACCOUNTS, PNL)
    assert out["budget"] is None and "none for October 2026" in out["issues"][0]["message"]


def test_uploaded_inputs_replace_the_demo_ones_via_api(close_client):
    api, src = close_client
    pid = api.post("/api/close/periods", json={"data_source_id": src.id, "month": "2026-10"}).json()["period"]["id"]

    # Preview first: nothing is saved.
    r = api.post(f"/api/close/periods/{pid}/inputs/bank", files={"file": ("chase.csv", BANK_CSV, "text/csv")})
    assert r.status_code == 200, r.text
    preview = r.json()["preview"]
    assert preview["ok"] and preview["account_id"] == "9" and preview["book_balance"] == 12200.0
    assert preview["summary"]["closing_balance"] == 12485.0
    assert api.get(f"/api/close/periods/{pid}").json()["inputs"]["bank"] is None

    r = api.post(f"/api/close/periods/{pid}/inputs/bank", data={"save": "true"},
                 files={"file": ("chase.csv", BANK_CSV, "text/csv")})
    assert r.json()["saved"] and r.json()["state"]["inputs"]["bank"]["generated"] is False
    r = api.post(f"/api/close/periods/{pid}/inputs/budget", data={"save": "true"},
                 files={"file": ("plan.xlsx", _budget_xlsx(), "application/octet-stream")})
    assert r.status_code == 200, r.text
    assert r.json()["state"]["inputs"]["budget"]["unmatched"][0]["account"] == "Travel"

    state = api.post(f"/api/close/periods/{pid}/run").json()
    assert state["run"]["status"] == "succeeded", state["run"]["error"]
    assert state["bank"]["reconciled"] and state["bank"]["bank_balance"] == 12485.0
    assert sorted(e["kind"] for e in state["exceptions"]) == ["not_in_books", "outstanding"]
    adv = next(v for v in state["variances"] if v["account_name"] == "Advertising")
    assert adv["budget"] == 500.0 and adv["variance"] == 1300.0
    assert any(a["type"] == "close.input" for a in state["activity"])

    # Back to the demo budget on the next run.
    api.delete(f"/api/close/periods/{pid}/inputs/budget")
    state = api.post(f"/api/close/periods/{pid}/run").json()
    assert state["inputs"]["budget"]["generated"] is True
    assert state["inputs"]["bank"]["generated"] is False  # the uploaded statement stays


def test_budget_template_round_trips(close_client):
    api, src = close_client
    pid = api.post("/api/close/periods", json={"data_source_id": src.id, "month": "2026-10"}).json()["period"]["id"]
    r = api.get(f"/api/close/periods/{pid}/inputs/budget/template")
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/csv")
    rows = r.text.strip().splitlines()
    assert rows[0] == "Account ID,Account,Section,Budget Oct 2026,Actual Sep 2026 (reference)"
    filled = "\n".join([rows[0]] + [row.replace(",,", ",1000,", 1) for row in rows[1:]]).encode()
    preview = api.post(f"/api/close/periods/{pid}/inputs/budget",
                       files={"file": ("template.csv", filled, "text/csv")}).json()["preview"]
    assert preview["ok"] and preview["mapping"]["amount"] == "Budget Oct 2026"
    assert preview["summary"]["matched_accounts"] == 3 and preview["unmatched"] == []


def test_uploads_are_refused_on_an_approved_period(close_client, db_session):
    api, src = close_client
    pid = api.post("/api/close/periods", json={"data_source_id": src.id, "month": "2026-10"}).json()["period"]["id"]
    p = db_session.get(models.ClosePeriod, pid)
    p.status = "approved"
    db_session.commit()
    r = api.post(f"/api/close/periods/{pid}/inputs/bank", files={"file": ("chase.csv", BANK_CSV, "text/csv")})
    assert r.status_code == 409

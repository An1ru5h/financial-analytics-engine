"""Closing on ledgers without a ready-made connector: the customer's own
trial balance and GL exports, and NetSuite over SuiteQL. Plus the side-by-side
comparison with a team's signed-off close, and separation of duties."""
import base64
import hashlib
import hmac
import json
import re
import uuid
from urllib.parse import quote

import pytest

from app.close import explain as X
from app.close import ledger_files as LF
from app.connectors import netsuite_connector as NS
from app.connectors.posting_ledger import natural_amount, normalise_type
from app.core import config
from app.db import models


def good_llm(messages):
    facts = json.loads(messages[1]["content"].split("Facts:\n", 1)[1])
    top = facts["drivers"][0]
    return json.dumps({"explanation": f"{top['counterparty']} spend drove the variance.", "nature": "one-off",
                       "cited_txn_ids": top["txn_ids"][:1] or [facts["postings"][0]["txn_id"]]})


def act_as(user):
    from app.core.auth import get_current_user
    from app.main import app

    app.dependency_overrides[get_current_user] = lambda: user


# --- the books used throughout ---------------------------------------------------------
# End of September: Checking 10,000; equity 6,200; Sales 4,800 and Rent 1,000 for the
# month. October: an Acme invoice of 5,000 paid on the 6th, AdCo advertising of 1,500
# paid by card on the 10th, a 300 Billboards bill paid by cheque on the 25th, rent 1,000.

TB_SEP = (
    "Trial Balance\nSidwell Test Co\nAs of September 30, 2026\n\n"
    "Account number,Account name,Account type,Debit,Credit\n"
    "1000,Checking,Bank,\"10,000.00\",\n"
    "3000,Owner equity,Equity,,\"6,200.00\"\n"
    "4000,Sales,Income,,\"4,800.00\"\n"
    "6100,Rent,Expense,\"1,000.00\",\n"
    "Total,,,\"11,000.00\",\"11,000.00\"\n"
).encode()

TB_OCT = (
    "Account,Type,Debit,Credit\n"  # NetSuite style: number and name in one column
    "1000 - Checking,Bank,\"12,200.00\",\n"
    "1200 - Accounts receivable,Accounts Receivable,0,\n"
    "2000 - Accounts payable,Accounts Payable,,0\n"
    "3000 - Owner equity,Equity,,\"6,200.00\"\n"
    "4000 - Sales,Income,,\"9,800.00\"\n"
    "6000 - Advertising,Expense,\"1,800.00\",\n"
    "6100 - Rent,Expense,\"2,000.00\",\n"
).encode()

GL_OCT = (
    "Date,Account,Type,Num,Name,Memo,Debit,Credit\n"
    "10/01/2026,6100 Rent,Bill Payment,RENT10,Landlord,October rent,1000,\n"
    "10/01/2026,1000 Checking,Bill Payment,RENT10,Landlord,October rent,,1000\n"
    "10/05/2026,1200 Accounts receivable,Invoice,INV-101,Acme,,5000,\n"
    "10/05/2026,4000 Sales,Invoice,INV-101,Acme,,,5000\n"
    "10/06/2026,1000 Checking,Payment,PMT-7,Acme,,5000,\n"
    "10/06/2026,1200 Accounts receivable,Payment,PMT-7,Acme,,,5000\n"
    "10/10/2026,6000 Advertising,Expense,EXP-55,AdCo,Search ads,1500,\n"
    "10/10/2026,1000 Checking,Expense,EXP-55,AdCo,Search ads,,1500\n"
    "10/20/2026,6000 Advertising,Bill,BILL-9,Billboards Ltd,,300,\n"
    "10/20/2026,2000 Accounts payable,Bill,BILL-9,Billboards Ltd,,,300\n"
    "10/25/2026,2000 Accounts payable,Check,203,Billboards Ltd,,300,\n"
    "10/25/2026,1000 Checking,Check,203,Billboards Ltd,,,300\n"
).encode()

# QuickBooks/Sage style: the account is a heading, its lines sit under it.
GL_SEP_GROUPED = (
    "General Ledger\n\n"
    "Date,Transaction Type,Num,Name,Memo,Debit,Credit\n"
    "Checking,,,,,,\n"
    "09/04/2026,Deposit,DEP-1,Acme,,4800,\n"
    "09/01/2026,Check,198,Landlord,September rent,,1000\n"
    "Total for Checking,,,,,4800,1000\n"
    "Sales,,,,,,\n"
    "09/04/2026,Deposit,DEP-1,Acme,,,4800\n"
    "Total for Sales,,,,,,4800\n"
    "Rent,,,,,,\n"
    "09/01/2026,Check,198,Landlord,September rent,1000,\n"
    "Total for Rent,,,,,1000,\n"
).encode()


# --- reading the files ------------------------------------------------------------------

def test_trial_balance_reads_numbers_names_types_and_skips_totals():
    out = LF.parse_trial_balance(TB_OCT, "tb.csv")
    by = {a["id"]: a for a in out["accounts"]}
    assert by["1000"]["name"] == "Checking" and by["1000"]["account_type"] == "Bank"
    assert by["4000"]["balance"] == -9800.0 and by["6000"]["balance"] == 1800.0
    assert out["summary"]["difference"] == 0.0 and out["summary"]["bank_accounts"] == ["Checking"]
    sep = LF.parse_trial_balance(TB_SEP, "tb-sep.csv")
    assert sep["header_row"] == 5 and len(sep["accounts"]) == 4 and sep["summary"]["skipped_total_rows"] == 1


def test_trial_balance_without_a_type_column_guesses_and_says_so():
    out = LF.parse_trial_balance(b"Account,Balance\n1000 Operating cash,500\n4000 Revenue,-500\n", "tb.csv")
    types = {a["id"]: (a["account_type"], a["type_source"]) for a in out["accounts"]}
    assert types == {"1000": ("Bank", "guessed"), "4000": ("Income", "guessed")}
    assert any("guessed from their names and numbers" in i["message"] and "chart of accounts" in i["message"]
               for i in out["issues"])


def test_gl_detail_reads_flat_and_grouped_exports():
    accounts = LF.parse_trial_balance(TB_OCT, "tb.csv")["accounts"]
    flat = LF.parse_gl_detail(GL_OCT, "gl.csv", accounts)
    assert flat["summary"]["lines"] == 12 and flat["summary"]["debits"] == flat["summary"]["credits"] == 13100.0
    assert flat["months"] == ["2026-10"] and flat["new_accounts"] == []
    rent = next(l for l in flat["lines"] if l["account_id"] == "6100")
    assert rent["counterparty"] == "Landlord" and rent["doc_number"] == "RENT10" and rent["debit"] == 1000.0

    grouped = LF.parse_gl_detail(GL_SEP_GROUPED, "gl-sep.csv", accounts)
    assert {l["account_id"] for l in grouped["lines"]} == {"1000", "4000", "6100"}
    assert grouped["summary"]["lines"] == 4 and not any(i["level"] == "error" for i in grouped["issues"])


def test_gl_lines_for_unknown_accounts_are_kept_and_reported():
    out = LF.parse_gl_detail(b"Date,Account,Debit,Credit\n2026-10-02,7777 Mystery,10,\n2026-10-02,1000 Checking,,10\n",
                             "gl.csv", LF.parse_trial_balance(TB_OCT, "tb.csv")["accounts"])
    assert [a["id"] for a in out["new_accounts"]] == ["7777"]
    assert any("aren't on the trial balance" in i["message"] for i in out["issues"])


def test_account_types_and_natural_signs():
    assert normalise_type("OthCurrLiab") == "Other Current Liability" and normalise_type("COGS") == "Cost of Goods Sold"
    assert normalise_type("NonPosting") is None and normalise_type("Revenue") == "Income"
    assert natural_amount("Income", 0, 500) == 500 and natural_amount("Expense", 200, 0) == 200
    assert natural_amount("Bank", 0, 300) == -300


# --- closing on uploaded files ----------------------------------------------------------------

@pytest.fixture
def files_api(db_session, make_org_owner, authed_client, monkeypatch):
    monkeypatch.setattr(X, "default_llm", good_llm)
    user = make_org_owner()
    api = authed_client(user)
    ledger = api.post("/api/close/ledgers/file", json={"name": "Acme exports"}).json()
    return api, ledger["id"], user


def _upload(api, lid, kind, name, data, month=None, save=True):
    form = {"save": "true" if save else "false"}
    if month:
        form["month"] = month
    return api.post(f"/api/close/ledgers/{lid}/files/{kind}", data=form, files={"file": (name, data, "text/csv")})


def test_close_runs_on_uploaded_trial_balance_and_gl(files_api):
    api, lid, _ = files_api
    preview = _upload(api, lid, "trial_balance", "tb.csv", TB_OCT, month="2026-10", save=False).json()["preview"]
    assert preview["ok"] and preview["summary"]["accounts"] == 7
    assert _upload(api, lid, "trial_balance", "tb.csv", TB_OCT, month="2026-10").status_code == 200
    assert _upload(api, lid, "trial_balance", "tb-sep.csv", TB_SEP, month="2026-09").status_code == 200
    assert _upload(api, lid, "gl_detail", "gl.csv", GL_OCT).status_code == 200
    ledger = _upload(api, lid, "gl_detail", "gl-sep.csv", GL_SEP_GROUPED).json()["ledger"]
    assert ledger["trial_balance_months"] == ["2026-09", "2026-10"] and ledger["gl_months"] == ["2026-09", "2026-10"]

    assert lid in [s["id"] for s in api.get("/api/close/sources").json()]
    pid = api.post("/api/close/periods", json={"data_source_id": lid, "month": "2026-10"}).json()["period"]["id"]
    state = api.post(f"/api/close/periods/{pid}/run").json()
    assert state["run"]["status"] == "succeeded", state["run"]["error"]
    checks = {c["id"]: c for c in state["tie_outs"]}
    assert checks["tb_balances"]["status"] == "pass"
    assert checks["bank_rollforward"]["status"] == "pass"  # both trial balances uploaded: a real check
    assert checks["pnl_vs_gl"]["status"] == "info" and "same GL detail" in checks["pnl_vs_gl"]["note"]
    assert "not independent" in next(s for s in state["steps"] if s["id"] == "prove")["detail"]
    adv = next(v for v in state["variances"] if v["account_name"] == "Advertising")
    assert adv["actual"] == 1800.0 and adv["prior"] == 0.0
    sales = next(v for v in state["variances"] if v["account_name"] == "Sales")
    assert sales["actual"] == 5000.0 and sales["prior"] == 4800.0
    assert state["bank"]["account_name"] == "Checking" and state["bank"]["book_balance"] == 12200.0


def test_a_missing_trial_balance_is_worked_out_and_flagged(files_api):
    api, lid, _ = files_api
    _upload(api, lid, "trial_balance", "tb.csv", TB_OCT, month="2026-10")
    _upload(api, lid, "gl_detail", "gl.csv", GL_OCT)
    pid = api.post("/api/close/periods", json={"data_source_id": lid, "month": "2026-10"}).json()["period"]["id"]
    state = api.post(f"/api/close/periods/{pid}/run").json()
    roll = next(c for c in state["tie_outs"] if c["id"] == "bank_rollforward")
    assert roll["status"] == "info" and "September 2026" in roll["note"]


def test_the_close_says_which_file_is_missing(files_api):
    api, lid, _ = files_api
    _upload(api, lid, "trial_balance", "tb.csv", TB_OCT, month="2026-10")
    pid = api.post("/api/close/periods", json={"data_source_id": lid, "month": "2026-10"}).json()["period"]["id"]
    r = api.post(f"/api/close/periods/{pid}/run")
    assert r.status_code == 409 and "Upload the GL detail for October 2026" in r.json()["detail"]
    _upload(api, lid, "gl_detail", "gl.csv", GL_OCT)
    nov = api.post("/api/close/periods", json={"data_source_id": lid, "month": "2026-11"}).json()["period"]["id"]
    assert "GL detail for November 2026" in api.post(f"/api/close/periods/{nov}/run").json()["detail"]


def test_ledger_files_are_org_scoped_and_templates_download(files_api, make_org_owner, authed_client):
    api, lid, _ = files_api
    assert api.get("/api/close/ledgers/templates/trial_balance").text.startswith("Account number,Account name")
    other = authed_client(make_org_owner())
    assert other.get(f"/api/close/ledgers/{lid}/files").status_code == 404
    assert _upload(other, lid, "gl_detail", "gl.csv", GL_OCT).status_code == 404


# --- NetSuite ----------------------------------------------------------------------------------------

def test_oauth_header_is_a_valid_tba_signature():
    url = "https://1234567-sb1.suitetalk.api.netsuite.com/services/rest/query/v1/suiteql"
    h = NS.oauth_header("POST", url, {"limit": "10", "offset": "0"}, "1234567_sb1", "ck", "cs", "tk", "ts",
                        nonce="abc", timestamp="1700000000")
    assert h.startswith('OAuth realm="1234567_SB1"')
    params = {"limit": "10", "offset": "0", "oauth_consumer_key": "ck", "oauth_token": "tk",
              "oauth_signature_method": "HMAC-SHA256", "oauth_timestamp": "1700000000", "oauth_nonce": "abc",
              "oauth_version": "1.0"}
    q = lambda s: quote(s, safe="~-._")
    norm = "&".join(f"{q(k)}={q(v)}" for k, v in sorted(params.items()))
    base = f"POST&{q(url)}&{q(norm)}"
    expected = base64.b64encode(hmac.new(b"cs&ts", base.encode(), hashlib.sha256).digest()).decode()
    assert f'oauth_signature="{q(expected)}"' in h
    assert NS.account_host("1234567_SB1") == "1234567-sb1.suitetalk.api.netsuite.com"


class FakeNetSuite:
    """Answers the three SuiteQL queries the connector sends, with the books above."""

    ACCOUNTS = [{"id": "1", "acctnumber": "1000", "name": "Checking", "fullname": "Checking", "accttype": "Bank"},
                {"id": "2", "acctnumber": "4000", "name": "Sales", "fullname": "Sales", "accttype": "Income"},
                {"id": "3", "acctnumber": "6000", "name": "Advertising", "fullname": "Advertising", "accttype": "Expense"},
                {"id": "4", "acctnumber": "3000", "name": "Equity", "fullname": "Equity", "accttype": "Equity"}]
    LINES = [  # (date, period, txn, type, entity, account, debit, credit)
        ("2026-09-30", "2026-09", "90", "Journal", None, "1", 6200, 0), ("2026-09-30", "2026-09", "90", "Journal", None, "4", 0, 6200),
        ("2026-10-05", "2026-10", "101", "CashSale", "Acme", "1", 5000, 0), ("2026-10-05", "2026-10", "101", "CashSale", "Acme", "2", 0, 5000),
        ("2026-10-10", "2026-10", "102", "Check", "AdCo", "3", 1500, 0), ("2026-10-10", "2026-10", "102", "Check", "AdCo", "1", 0, 1500),
        ("2026-10-31", "2026-11", "103", "Check", "AdCo", "3", 99, 0), ("2026-10-31", "2026-11", "103", "Check", "AdCo", "1", 0, 99),
    ]

    def __init__(self):
        self.calls = []

    def __call__(self, url, params=None, json=None, headers=None, timeout=None):
        self.calls.append({"url": url, "params": params, "q": json["q"], "auth": headers["Authorization"]})
        sql = json["q"]
        if "FROM account" in sql:
            items = [dict(a) for a in self.ACCOUNTS]
        elif "GROUP BY tal.account" in sql:
            end = re.search(r"ap\.enddate <= TO_DATE\('(\d{4}-\d{2})", sql).group(1)
            sums = {}
            for d, period, *_rest, acct, dr, cr in self.LINES:
                if period <= end:
                    s = sums.setdefault(acct, [0, 0])
                    s[0] += dr
                    s[1] += cr
            items = [{"account_id": a, "debit": str(v[0]), "credit": str(v[1])} for a, v in sums.items()]
        else:
            lo, hi = re.findall(r"TO_DATE\('(\d{4}-\d{2})", sql)[:2]
            items = [{"txn_id": t, "doc_number": None, "txn_type": typ, "txn_date": d, "period": period,
                      "counterparty": ent, "memo": None, "account_id": acct, "debit": dr or None, "credit": cr or None,
                      "links": []}
                     for d, period, t, typ, ent, acct, dr, cr in self.LINES if lo <= period <= hi]
        offset, limit = int(params["offset"]), int(params["limit"])
        page = items[offset: offset + min(limit, 3)]  # small pages, to exercise paging
        return _Resp(200, {"items": page, "hasMore": offset + len(page) < len(items)})


class _Resp:
    def __init__(self, status, body):
        self.status_code, self._body, self.text, self.reason = status, body, json.dumps(body), "OK"

    def json(self):
        return self._body


def _ns(**kw):
    return NS.NetSuiteConnector("1234567_SB1", "consumer-key-x", "consumer-secret", "token-id-xyz", "token-secret", **kw)


def test_netsuite_serves_the_ledger_contract_by_posting_period(monkeypatch):
    from datetime import date

    fake = FakeNetSuite()
    monkeypatch.setattr(NS.requests, "post", fake)
    ns = _ns()
    accounts = ns.read_table("accounts").to_dicts()
    assert {a["id"]: a["account_type"] for a in accounts}["1"] == "Bank"
    pnl = ns.ledger_pnl_by_month(date(2026, 10, 1), date(2026, 10, 31))
    assert {r["account_name"]: r["amount"] for r in pnl} == {"Sales": 5000.0, "Advertising": 1500.0}  # the 31 Oct check posts to November
    gl = ns.ledger_gl_detail(date(2026, 10, 1), date(2026, 10, 31))
    assert sorted(r["amount"] for r in gl if r["account_id"] == "1") == [-1500.0, 5000.0]
    tb = {r["account_id"]: r for r in ns.ledger_trial_balance(date(2026, 10, 1), date(2026, 10, 31))}
    assert tb["1"]["balance"] == 9700.0 and tb["1"]["debit"] == 9700.0 and tb["2"]["credit"] == 5000.0
    assert all(c["auth"].startswith('OAuth realm="1234567_SB1"') for c in fake.calls)
    assert any(int(c["params"]["offset"]) > 0 for c in fake.calls)  # it paged


def test_netsuite_filters_by_subsidiary_and_book(monkeypatch):
    from datetime import date

    fake = FakeNetSuite()
    monkeypatch.setattr(NS.requests, "post", fake)
    _ns(subsidiary_id="3", accounting_book_id="1").ledger_gl_detail(date(2026, 10, 1), date(2026, 10, 31))
    sql = fake.calls[-1]["q"]
    assert "tal.accountingbook = 1" in sql and "tl.subsidiary = 3" in sql


def test_netsuite_errors_are_plain(monkeypatch):
    monkeypatch.setattr(NS.requests, "post", lambda *a, **k: _Resp(401, {}))
    result = _ns().test_connection()
    assert not result.ok and "rejected the credentials" in result.message


def test_connect_netsuite_tests_before_saving_and_hides_secrets(db_session, make_org_owner, authed_client, monkeypatch):
    monkeypatch.setattr(NS.requests, "post", FakeNetSuite())
    api = authed_client(make_org_owner())
    body = {"name": "NetSuite (sandbox)", "account_id": "1234567_SB1", "consumer_key": "consumer-key-x",
            "consumer_secret": "consumer-secret", "token_id": "token-id-xyz", "token_secret": "token-secret"}
    r = api.post("/api/close/ledgers/netsuite", json=body)
    assert r.status_code == 200, r.text
    assert "secret" not in json.dumps(r.json()).lower().replace("hides", "")
    src = db_session.get(models.DataSource, r.json()["id"])
    assert src.kind == "netsuite" and "token-secret" not in (src.secret_ciphertext or "")
    assert r.json()["id"] in [s["id"] for s in api.get("/api/close/sources").json()]

    monkeypatch.setattr(NS.requests, "post", lambda *a, **k: _Resp(401, {}))
    bad = api.post("/api/close/ledgers/netsuite", json={**body, "name": "bad"})
    assert bad.status_code == 400 and "rejected the credentials" in bad.json()["detail"]


def test_private_installs_must_allow_netsuite_by_name(monkeypatch):
    from app.core import egress

    monkeypatch.setattr(config.settings, "DEPLOYMENT_MODE", "private")
    monkeypatch.setattr(config.settings, "EGRESS_ALLOWLIST", [])
    monkeypatch.setattr(NS.requests, "post", FakeNetSuite())
    assert not _ns().test_connection().ok
    monkeypatch.setattr(config.settings, "EGRESS_ALLOWLIST", [".suitetalk.api.netsuite.com"])
    assert _ns().test_connection().ok


# --- side by side with the team's signed-off close -------------------------------------------------

def test_side_by_side_compares_signed_off_numbers(files_api):
    api, lid, _ = files_api
    _upload(api, lid, "trial_balance", "tb.csv", TB_OCT, month="2026-10")
    _upload(api, lid, "gl_detail", "gl.csv", GL_OCT)
    pid = api.post("/api/close/periods", json={"data_source_id": lid, "month": "2026-10"}).json()["period"]["id"]
    api.post(f"/api/close/periods/{pid}/run")
    signoff = (b"Account,Final actual,Commentary\n4000 Sales,5000,Acme invoice landed\n"
               b"Advertising,1700,Search campaign\nRent,1000,\n")
    preview = api.post(f"/api/close/periods/{pid}/inputs/signoff",
                       files={"file": ("signed-off.csv", signoff, "text/csv")}).json()["preview"]
    assert preview["ok"] and preview["mapping"]["amount"] == "Final actual" and preview["mapping"]["comment"] == "Commentary"
    state = api.post(f"/api/close/periods/{pid}/inputs/signoff", data={"save": "true"},
                     files={"file": ("signed-off.csv", signoff, "text/csv")}).json()["state"]
    rows = {r["account_name"]: r for r in state["comparison"]["rows"]}
    assert rows["Sales"]["status"] == "agrees" and rows["Sales"]["team_comment"] == "Acme invoice landed"
    assert rows["Advertising"]["status"] == "differs" and rows["Advertising"]["difference"] == 100.0
    assert state["comparison"]["summary"]["agree"] == 2 and state["comparison"]["summary"]["differ"] == 1
    assert api.get(f"/api/close/periods/{pid}/evidence").status_code == 200
    state = api.delete(f"/api/close/periods/{pid}/inputs/signoff").json()
    assert state["comparison"] is None


# --- separation of duties --------------------------------------------------------------------------------

def test_the_preparer_cannot_approve_their_own_close(files_api, db_session):
    api, lid, owner = files_api
    member = models.User(firebase_uid=f"m-{uuid.uuid4().hex}", email=f"m-{uuid.uuid4().hex[:6]}@example.com",
                         name="Mo Member", org_id=owner.org_id, role="member")
    db_session.add(member)
    db_session.commit()
    _upload(api, lid, "trial_balance", "tb.csv", TB_OCT, month="2026-10")
    _upload(api, lid, "gl_detail", "gl.csv", GL_OCT)
    pid = api.post("/api/close/periods", json={"data_source_id": lid, "month": "2026-10"}).json()["period"]["id"]
    api.patch(f"/api/close/periods/{pid}", json={"materiality_abs": 1, "materiality_pct": 0})  # every line material
    state = api.post(f"/api/close/periods/{pid}/run").json()
    assert state["viewer"]["prepared_this_close"] and state["viewer"]["approval_blocked"]
    line = next(v for v in state["variances"] if v["material"])
    r = api.patch(f"/api/close/variances/{line['id']}", json={"status": "approved"})
    assert r.status_code == 403 and "someone else" in r.json()["detail"]
    for e in state["exceptions"]:
        api.patch(f"/api/close/exceptions/{e['id']}", json={"status": "known_item", "note": "Timing item, clears next month."})
    act_as(member)
    assert api.patch("/api/close/policy", json={"require_separate_approver": False, "reason": "We are small"}).status_code == 403
    assert api.patch(f"/api/close/variances/{line['id']}", json={"status": "approved"}).status_code == 200

    # An owner of a one-person team can turn it off, with a reason that is kept.
    act_as(owner)
    assert api.patch("/api/close/policy", json={"require_separate_approver": False}).status_code == 400
    pol = api.patch("/api/close/policy", json={"require_separate_approver": False,
                                               "reason": "One-person finance team until the controller starts in January."}).json()
    assert pol["require_separate_approver"] is False and pol["updated_by"]
    state = api.get(f"/api/close/periods/{pid}").json()
    assert state["viewer"]["approval_blocked"] is None and state["policy"]["reason"].startswith("One-person")
    for v in state["variances"]:
        if v["material"] and v["status"] != "approved":
            assert api.patch(f"/api/close/variances/{v['id']}", json={"status": "approved"}).status_code == 200
    assert api.post(f"/api/close/periods/{pid}/approve").json()["period"]["status"] == "approved"

"""Sage Intacct, Business Central, SAP Business One and SAP S/4HANA ledger
connectors, each against a fake of its API serving the same small books.

Books (account: type): 1000 Checking (Bank), 3000 Retained earnings (Equity),
4000 Sales (Income), 6000 Advertising (Expense).
  2025-12-15  Checking 800 / Sales 800        prior fiscal year
  2026-09-30  Checking 6200 / Retained 6200
  2026-10-05  Checking 5000 / Sales 5000
  2026-10-10  Advertising 1500 / Checking 1500
  2026-11-02  Advertising 99 / Checking 99    after the October close
October: P&L Sales 5000, Advertising 1500. Trial balance at 31 Oct with last
year's sales in retained earnings: Checking 10500, Retained -7000, Sales -5000,
Advertising 1500.
"""
import json
import re
import xml.etree.ElementTree as ET
from datetime import date
from urllib.parse import parse_qs, urlparse

import pytest

from app.connectors import business_central_connector as BC
from app.connectors import erp_common
from app.connectors import sage_intacct_connector as SI
from app.connectors import sap_business_one_connector as B1
from app.connectors import sap_s4hana_connector as S4
from app.db import models

ACCOUNTS = [("1000", "Checking", "Cash"), ("3000", "Retained earnings", "Retained Earnings"),
            ("4000", "Sales", "Revenue"), ("6000", "Advertising", "Expenses")]
ENTRIES = [  # (date, entry, [(account, debit, credit)])
    ("2025-12-15", "J1", [("1000", 800, 0), ("4000", 0, 800)]),
    ("2026-09-30", "J2", [("1000", 6200, 0), ("3000", 0, 6200)]),
    ("2026-10-05", "J3", [("1000", 5000, 0), ("4000", 0, 5000)]),
    ("2026-10-10", "J4", [("6000", 1500, 0), ("1000", 0, 1500)]),
    ("2026-11-02", "J5", [("6000", 99, 0), ("1000", 0, 99)]),
]
LINES = [(d, e, a, dr, cr) for d, e, ls in ENTRIES for a, dr, cr in ls]
OCT = (date(2026, 10, 1), date(2026, 10, 31))
TB_OCT = {"1000": 10500.0, "3000": -7000.0, "4000": -5000.0, "6000": 1500.0}


def _check_october(conn, tb_expected=TB_OCT):
    pnl = {r["account_name"]: r["amount"] for r in conn.ledger_pnl_by_month(*OCT)}
    assert pnl == {"Sales": 5000.0, "Advertising": 1500.0}
    gl = conn.ledger_gl_detail(*OCT)
    assert sorted(r["amount"] for r in gl if r["account_name"] == "Checking") == [-1500.0, 5000.0]
    tb = {r["account_id"]: r["balance"] for r in conn.ledger_trial_balance(*OCT)}
    assert {k: v for k, v in tb.items() if v} == tb_expected
    assert round(sum(tb.values()), 2) == 0


class _Resp:
    def __init__(self, status, body=None, content=None):
        self.status_code, self._body, self.reason = status, body, "OK"
        self.content = content if content is not None else json.dumps(body or {}).encode()
        self.text = self.content.decode()

    def json(self):
        return self._body


@pytest.fixture
def public_dns(monkeypatch):
    monkeypatch.setattr(erp_common.socket, "getaddrinfo", lambda host, port: [(2, 1, 6, "", ("93.184.216.34", port))])


# --- Sage Intacct ------------------------------------------------------------------------------

def _us_to_iso(s):
    m, d, y = s.split("/")
    return f"{y}-{m}-{d}"


class FakeIntacct:
    def __init__(self, password="user-pass"):
        self.password, self.pages, self.calls = password, {}, []

    def __call__(self, url, data=None, headers=None, timeout=None):
        req = ET.fromstring(data)
        self.calls.append(data.decode())
        if req.findtext(".//login/password") != self.password:
            return _Resp(200, content=b"<response><control><status>success</status></control><operation>"
                                      b"<authentication><status>failure</status></authentication><errormessage><error>"
                                      b"<description2>Invalid Web Services Authorization</description2></error>"
                                      b"</errormessage></operation></response>")
        fn = req.find(".//function")[0]
        if fn.tag == "readMore":
            recs, tag = self.pages.pop(fn.findtext("resultId"))
        else:
            obj, query = fn.findtext("object"), fn.findtext("query") or ""
            if obj == "GLACCOUNT":
                tag = "glaccount"
                recs = [{"ACCOUNTNO": n, "TITLE": t, "CATEGORY": c,
                         "ACCOUNTTYPE": "incomestatement" if n >= "4000" else "balancesheet"} for n, t, c in ACCOUNTS]
            else:
                tag = "gldetail"
                bounds = [_us_to_iso(x) for x in re.findall(r"(\d\d/\d\d/\d{4})", query)]
                lo, hi = (bounds if ">=" in query else ["0000", bounds[0]])
                recs = [{"RECORDNO": str(i), "BATCHNO": e, "ENTRY_DATE": f"{d[5:7]}/{d[8:]}/{d[:4]}", "ACCOUNTNO": a,
                         "TR_TYPE": "1" if dr else "-1", "AMOUNT": str(dr or cr), "DESCRIPTION": e}
                        for i, (d, e, a, dr, cr) in enumerate(LINES) if lo <= d <= hi]
        page, rest = recs[:3], recs[3:]
        rid = ""
        if rest:
            rid = f"r{len(self.pages) + len(self.calls)}"
            self.pages[rid] = (rest, tag)
        body = "".join(f"<{tag}>" + "".join(f"<{k}>{v}</{k}>" for k, v in r.items()) + f"</{tag}>" for r in page)
        xml = (f"<response><control><status>success</status></control><operation><authentication><status>success"
               f"</status></authentication><result><status>success</status><data numremaining=\"{len(rest)}\" "
               f"resultId=\"{rid}\">{body}</data></result></operation></response>")
        return _Resp(200, content=xml.encode())


def _intacct(**kw):
    return SI.SageIntacctConnector("sender", "sender-pass", "ACME", "sidwell_ws", kw.pop("pw", "user-pass"), **kw)


def test_sage_intacct_serves_the_ledger_contract(monkeypatch):
    fake = FakeIntacct()
    monkeypatch.setattr(SI.requests, "post", fake)
    _check_october(_intacct())
    assert any("<readMore>" in c for c in fake.calls)  # it paged


def test_sage_intacct_scopes_to_an_entity_and_explains_a_bad_login(monkeypatch):
    fake = FakeIntacct()
    monkeypatch.setattr(SI.requests, "post", fake)
    assert _intacct(entity_id="US01").test_connection().ok
    assert "<locationid>US01</locationid>" in fake.calls[-1]
    bad = _intacct(pw="wrong").test_connection()
    assert not bad.ok and "rejected the login" in bad.message and "Invalid Web Services" in bad.message


# --- Business Central ---------------------------------------------------------------------------

class FakeBC:
    def __init__(self):
        self.gets = []

    def token(self, url, data=None, timeout=None):
        if data["client_secret"] != "client-secret-x":
            return _Resp(401, {"error_description": "AADSTS7000215: Invalid client secret provided.\r\nTrace"})
        return _Resp(200, {"access_token": "tok", "expires_in": 3600})

    def get(self, url, params=None, timeout=None, headers=None):
        assert headers["Authorization"] == "Bearer tok"
        self.gets.append((url, params))
        if url.endswith("/accounts"):
            cats = {"1000": ("Assets", "Cash"), "3000": ("Equity", "Retained Earnings"),
                    "4000": ("Income", ""), "6000": ("Expense", "")}
            return _Resp(200, {"value": [{"number": n, "displayName": t, "category": cats[n][0],
                                          "subCategory": cats[n][1], "accountType": "Posting"} for n, t, _ in ACCOUNTS]})
        flt = params["$filter"]
        lo = (re.search(r"ge (\S+)", flt) or [None, "0000"])[1]
        hi = re.search(r"le (\S+)", flt)[1]
        return _Resp(200, {"value": [{"entryNumber": i, "postingDate": d, "documentNumber": e, "documentType": "",
                                      "accountNumber": a, "description": e, "debitAmount": dr, "creditAmount": cr}
                                     for i, (d, e, a, dr, cr) in enumerate(LINES) if lo <= d <= hi]})


def _bc(secret="client-secret-x"):
    return BC.BusinessCentralConnector("contoso.onmicrosoft.com", "11111111-2222-3333-4444-555555555555", secret,
                                       "Production", "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee")


def test_business_central_serves_the_ledger_contract(monkeypatch):
    fake = FakeBC()
    monkeypatch.setattr(BC.requests, "post", fake.token)
    monkeypatch.setattr(BC.requests, "get", fake.get)
    _check_october(_bc())
    assert all(u.startswith("https://api.businesscentral.dynamics.com/v2.0/contoso.onmicrosoft.com/Production/")
               for u, _ in fake.gets)


def test_business_central_explains_bad_credentials_and_refuses_foreign_next_links(monkeypatch):
    fake = FakeBC()
    monkeypatch.setattr(BC.requests, "post", fake.token)
    bad = _bc("wrong-secret-1").test_connection()
    assert not bad.ok and "Invalid client secret" in bad.message
    monkeypatch.setattr(BC.requests, "get", lambda *a, **k: _Resp(200, {"value": [], "@odata.nextLink": "https://evil.example/x"}))
    with pytest.raises(erp_common.ErpError, match="different server"):
        _bc().get_all("accounts")


# --- SAP Business One --------------------------------------------------------------------------

class FakeB1Session:
    def __init__(self):
        self.logged_in = False

    def post(self, url, json=None, timeout=None):
        self.logged_in = json["Password"] == "b1-pass" and url.endswith("/b1s/v1/Login")
        return _Resp(200 if self.logged_in else 401, {})

    def get(self, url, params=None, timeout=None, headers=None):
        assert self.logged_in
        if "ChartOfAccounts" in url:
            bal = {}
            for _, _, a, dr, cr in LINES:
                bal[a] = bal.get(a, 0) + dr - cr
            types = {"4000": "at_Revenues", "6000": "at_Expenses"}
            return _Resp(200, {"value": [{"Code": f"_SYS{n}", "FormatCode": n, "Name": t,
                                          "AccountType": types.get(n, "at_Other"), "Balance": bal[n]}
                                         for n, t, _ in ACCOUNTS]})
        if params:  # first page; the next link carries the rest
            flt = params["$filter"]
            lo = re.search(r"ge '([\d-]+)'", flt)[1]
            m = re.search(r"le '([\d-]+)'", flt)
            hi = m[1] if m else "9999"
            jes = [{"JdtNum": i, "ReferenceDate": f"{d}T00:00:00Z", "Memo": e, "TransactionCode": "",
                    "JournalEntryLines": [{"AccountCode": f"_SYS{a}", "ShortName": f"_SYS{a}", "Debit": dr, "Credit": cr}
                                          for a, dr, cr in ls]}
                   for i, (d, e, ls) in enumerate(ENTRIES) if lo <= d <= hi]
            self.rest = jes[1:]
            return _Resp(200, {"value": jes[:1], "odata.nextLink": "JournalEntries?$skip=1"} if len(jes) > 1
                         else {"value": jes})
        return _Resp(200, {"value": self.rest})


def test_sap_business_one_serves_the_ledger_contract(monkeypatch, public_dns):
    monkeypatch.setattr(B1.requests, "Session", FakeB1Session)
    conn = B1.SapBusinessOneConnector("https://b1.example.com:50000/b1s/v1", "SBODEMOUS", "manager", "b1-pass")
    # B1 posts its own year-end closing entries, so last year's sales are not moved here.
    _check_october(conn, {"_SYS1000": 10500.0, "_SYS3000": -6200.0, "_SYS4000": -5800.0, "_SYS6000": 1500.0})


# --- SAP S/4HANA --------------------------------------------------------------------------------

# S/4HANA's 2026 balance carryforward (period 000): last year's cash, and last
# year's sales landing in retained earnings.
S4_LINES = [(d, e, a, dr, cr, d[:4], "010") for d, e, a, dr, cr in LINES] + [
    ("2026-01-01", "CF", "1000", 800, 0, "2026", "000"), ("2026-01-01", "CF", "3000", 0, 800, "2026", "000")]


def _ms(iso):
    from datetime import datetime, timezone
    return f"/Date({int(datetime.fromisoformat(iso).replace(tzinfo=timezone.utc).timestamp() * 1000)})/"


class FakeS4:
    def __call__(self, url, params=None, auth=None, timeout=None, headers=None):
        assert auth == ("SIDWELL_COMM", "s4-pass") and params["$format"] == "json"
        if int(params["$skip"]):
            return _Resp(200, {"d": {"results": []}})
        if url.endswith("A_GLAccountInChartOfAccounts"):
            res = [{"GLAccount": f"000000{n}", "IsBalanceSheetAccount": n < "4000"} for n, _, _ in ACCOUNTS]
        elif url.endswith("A_GLAccountText"):
            res = [{"GLAccount": f"000000{n}", "GLAccountName": t} for n, t, _ in ACCOUNTS]
        else:
            flt = params["$filter"]
            assert "CompanyCode eq '1010'" in flt and "Ledger eq '0L'" in flt
            dates = re.findall(r"datetime'([\d-]+)T", flt)
            fy = re.search(r"FiscalYear eq '(\d{4})'", flt)
            res = []
            for d, e, a, dr, cr, y, per in S4_LINES:
                if fy:
                    keep = y == fy[1] and (d <= dates[0] or per == "000")
                else:
                    keep = dates[0] <= d <= dates[1] and per != "000"
                if keep:
                    res.append({"GLAccount": f"000000{a}", "PostingDate": _ms(d), "AccountingDocument": e,
                                "FiscalYear": y, "DebitCreditCode": "S" if dr else "H",
                                "AmountInCompanyCodeCurrency": str(dr or -cr), "AccountingDocumentType": "SA"})
        return _Resp(200, {"d": {"results": res}})


def test_sap_s4hana_serves_the_ledger_contract(monkeypatch, public_dns):
    monkeypatch.setattr(S4.requests, "get", FakeS4())
    conn = S4.SapS4HanaConnector("https://my000000-api.s4hana.cloud.sap", "SIDWELL_COMM", "s4-pass", "1010")
    _check_october(conn, {f"000000{k}": v for k, v in TB_OCT.items()})


def test_sap_s4hana_rejects_unsafe_codes(public_dns):
    with pytest.raises(erp_common.ErpError, match="company code"):
        S4.SapS4HanaConnector("https://my000000-api.s4hana.cloud.sap", "u", "p", "10' or '1'='1")


# --- customer-hosted servers ----------------------------------------------------------------------

def test_customer_servers_must_be_https_and_public_on_the_hosted_service(monkeypatch):
    with pytest.raises(erp_common.ErpError, match="https"):
        erp_common.customer_server_url("http://b1.example.com/b1s/v1", "Service Layer")
    monkeypatch.setattr(erp_common.socket, "getaddrinfo", lambda h, p: [(2, 1, 6, "", ("169.254.169.254", p))])
    with pytest.raises(erp_common.ErpError, match="public internet"):
        erp_common.customer_server_url("https://metadata.internal/b1s/v1", "Service Layer")
    monkeypatch.setattr(erp_common.settings, "DEPLOYMENT_MODE", "private")
    assert erp_common.customer_server_url("https://b1.corp.local/b1s/v1/", "Service Layer") == "https://b1.corp.local/b1s/v1"


# --- connect endpoints ------------------------------------------------------------------------------

def test_connect_sage_intacct_tests_first_and_keeps_passwords_secret(db_session, make_org_owner, authed_client, monkeypatch):
    monkeypatch.setattr(SI.requests, "post", FakeIntacct())
    api = authed_client(make_org_owner())
    body = {"sender_id": "sender", "sender_password": "sender-pass", "company_id": "ACME",
            "user_id": "sidwell_ws", "user_password": "user-pass", "entity_id": "US01"}
    r = api.post("/api/close/ledgers/sage-intacct", json=body)
    assert r.status_code == 200, r.text
    assert "pass" not in json.dumps(r.json())
    src = db_session.get(models.DataSource, r.json()["id"])
    assert src.kind == "sage_intacct" and src.config_json["company_id"] == "ACME"
    assert "user-pass" not in json.dumps(src.config_json) and "user-pass" not in (src.secret_ciphertext or "")
    assert any(s["id"] == src.id for s in api.get("/api/close/sources").json())

    r = api.post("/api/close/ledgers/sage-intacct", json={**body, "user_password": "wrong"})
    assert r.status_code == 400 and "rejected the login" in r.json()["detail"]


def test_connect_business_central_validates_ids(make_org_owner, authed_client):
    api = authed_client(make_org_owner())
    r = api.post("/api/close/ledgers/business-central", json={
        "tenant_id": "contoso.onmicrosoft.com", "client_id": "not-a-guid", "client_secret": "client-secret-x",
        "company_id": "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"})
    assert r.status_code == 422


def test_the_catalog_lists_the_new_erps_as_ledger_connectors(make_org_owner, authed_client):
    from app.connectors.catalog import CATALOG

    specs = {s.id: s for s in CATALOG}
    for sid in ("sage_intacct", "business_central"):
        assert specs[sid].auth_type == "ledger" and specs[sid].status == "available"
    for sid in ("sap_business_one", "sap_s4hana"):  # masked until verified
        assert specs[sid].status == "planned"

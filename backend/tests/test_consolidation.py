"""Group consolidation, step 1: entity hierarchy, group chart, account mapping
with approval."""
import pytest

from app.consolidation import mapping as M
from app.db import models

GROUP_CHART = [
    {"code": "1000", "name": "Cash at bank", "account_type": "Bank"},
    {"code": "1200", "name": "Trade receivables", "account_type": "Accounts Receivable"},
    {"code": "1500", "name": "Intercompany receivable", "account_type": "Other Current Asset", "is_intercompany": True},
    {"code": "2000", "name": "Trade payables", "account_type": "Accounts Payable"},
    {"code": "3000", "name": "Share capital", "account_type": "Equity"},
    {"code": "4000", "name": "Sales", "account_type": "Income"},
    {"code": "6100", "name": "Rent", "account_type": "Expense"},
    {"code": "6200", "name": "Salaries", "account_type": "Expense"},
]

# An Indian subsidiary's trial balance in Tally-ish naming.
TB_IN = (
    "Account number,Account name,Account type,Debit,Credit\n"
    "1000,Cash at bank,Bank,\"50,000.00\",\n"
    "1210,Sundry Debtors,Accounts Receivable,\"20,000.00\",\n"
    "1510,Inter-company receivable AU01,Other Current Asset,\"5,000.00\",\n"
    "3000,Share capital,Equity,,\"40,000.00\"\n"
    "4100,Revenue from operations,Income,,\"60,000.00\"\n"
    "6250,Wages and salaries,Expense,\"25,000.00\",\n"
    "9999,Suspense,Other Current Asset,,0\n"
).encode()


# --- the suggester on its own ---------------------------------------------------------

def _g():
    return [{"id": i, **a} for i, a in enumerate(GROUP_CHART, 1)]


def test_suggestions_match_by_number_then_name_and_never_cross_classes():
    src = [
        {"id": "1000", "number": "1000", "name": "Cash at bank", "account_type": "Bank"},
        {"id": "1210", "number": "1210", "name": "Sundry Debtors", "account_type": "Accounts Receivable"},
        {"id": "4100", "number": "4100", "name": "Revenue from operations", "account_type": "Income"},
        {"id": "6250", "number": "6250", "name": "Wages and salaries", "account_type": "Expense"},
        # Named like an expense but typed as income: must not go to Rent.
        {"id": "4900", "number": "4900", "name": "Rent", "account_type": "Other Income"},
    ]
    out = {r["source_account_id"]: r for r in M.suggest(src, _g())}
    code = {g["id"]: g["code"] for g in _g()}
    assert code[out["1000"]["group_account_id"]] == "1000" and out["1000"]["confidence"] >= 0.95
    assert code[out["4100"]["group_account_id"]] == "4000"
    assert code[out["6250"]["group_account_id"]] == "6200"
    assert out["4900"]["group_account_id"] is None or code[out["4900"]["group_account_id"]] == "4000"
    assert all(r["reason"] for r in out.values())


def test_ai_suggestions_fill_gaps_but_cannot_cross_classes():
    src = [{"id": "9999", "number": "9999", "name": "Suspense", "account_type": "Other Current Asset"},
           {"id": "8888", "number": "8888", "name": "Misc", "account_type": "Expense"}]

    def ai(unplaced, group):
        return {"9999": {"group_account_id": 6, "confidence": 0.8, "reason": "x"},   # Sales: wrong class
                "8888": {"group_account_id": 7, "confidence": 0.7, "reason": "Small office costs"}}

    out = {r["source_account_id"]: r for r in M.suggest(src, _g(), ai=ai)}
    assert out["9999"]["group_account_id"] is None
    assert out["8888"]["group_account_id"] == 7 and out["8888"]["suggested_by"] == "ai"


def test_default_fx_methods():
    assert M.default_fx_method("Bank") == "closing" and M.default_fx_method("Expense") == "average"
    assert M.default_fx_method("Equity") == "historical"


# --- through the API -------------------------------------------------------------------------

@pytest.fixture
def group_api(make_org_owner, authed_client):
    user = make_org_owner()
    api = authed_client(user)
    g = api.post("/api/consolidation/groups", json={"name": "Acme Group", "presentation_currency": "AUD"}).json()
    r = api.post(f"/api/consolidation/groups/{g['id']}/accounts", json={"accounts": GROUP_CHART})
    assert r.status_code == 200, r.text
    ledger = api.post("/api/close/ledgers/file", json={"name": "Acme India exports"}).json()
    r = api.post(f"/api/close/ledgers/{ledger['id']}/files/trial_balance", data={"save": "true", "month": "2026-10"},
                 files={"file": ("tb.csv", TB_IN, "text/csv")})
    assert r.status_code == 200, r.text
    au = api.post(f"/api/consolidation/groups/{g['id']}/entities",
                  json={"code": "AU01", "name": "Acme Pty Ltd", "functional_currency": "AUD", "country": "AU"}).json()
    ind = api.post(f"/api/consolidation/groups/{g['id']}/entities",
                   json={"code": "IN01", "name": "Acme India Pvt Ltd", "functional_currency": "INR", "country": "IN",
                         "parent_entity_id": au["id"], "ownership_pct": 100, "data_source_id": ledger["id"]}).json()
    return api, user, g, au, ind


def test_hierarchy_rules(group_api, make_org_owner, authed_client):
    api, user, g, au, ind = group_api
    gid = g["id"]
    r = api.post(f"/api/consolidation/groups/{gid}/entities",
                 json={"code": "NZ01", "name": "Acme NZ", "functional_currency": "NZD"})
    assert r.status_code == 400 and "top parent" in r.json()["detail"]
    r = api.post(f"/api/consolidation/groups/{gid}/entities",
                 json={"code": "IN01", "name": "dupe", "functional_currency": "INR", "parent_entity_id": au["id"]})
    assert r.status_code == 409
    r = api.patch(f"/api/consolidation/entities/{au['id']}", json={"parent_entity_id": ind["id"]})
    assert r.status_code == 400 and "loop" in r.json()["detail"]
    assert api.delete(f"/api/consolidation/entities/{au['id']}").status_code == 400

    detail = api.get(f"/api/consolidation/groups/{gid}").json()
    assert [e["code"] for e in detail["entities"]] == ["AU01", "IN01"]
    ic = next(a for a in detail["accounts"] if a["code"] == "1500")
    assert ic["is_intercompany"] and ic["fx_method"] == "closing" and ic["fx_method_is_default"]

    other = authed_client(make_org_owner())
    assert other.get(f"/api/consolidation/groups/{gid}").status_code == 404
    assert other.get(f"/api/consolidation/entities/{ind['id']}/mappings").status_code == 404
    authed_client(user)


def test_suggest_review_and_approve_mappings(group_api, make_org_owner, authed_client, db_session):
    api, user, g, au, ind = group_api
    r = api.post(f"/api/consolidation/entities/{ind['id']}/mappings/suggest")
    assert r.status_code == 200, r.text
    assert r.json()["created"] == 7 and not r.json()["coverage"]["complete"]

    maps = {m["source_account_id"]: m for m in api.get(f"/api/consolidation/entities/{ind['id']}/mappings").json()["mappings"]}
    accounts = {a["code"]: a["id"] for a in api.get(f"/api/consolidation/groups/{g['id']}").json()["accounts"]}
    assert maps["1000"]["group_account_id"] == accounts["1000"]
    assert maps["1210"]["group_account_id"] == accounts["1200"]
    assert maps["1510"]["group_account_id"] == accounts["1500"]
    assert maps["4100"]["group_account_id"] == accounts["4000"]
    assert maps["6250"]["group_account_id"] == accounts["6200"]
    assert all(m["status"] == "suggested" for m in maps.values())

    bulk = api.post(f"/api/consolidation/entities/{ind['id']}/mappings/approve", json={"min_confidence": 0.95}).json()
    assert bulk["approved"] >= 2  # 1000 and 3000 match on number and name

    # Wrong class is refused; picking by hand needs someone else to approve.
    sus = maps["9999"]
    assert api.patch(f"/api/consolidation/mappings/{sus['id']}",
                     json={"group_account_id": accounts["4000"]}).status_code == 400
    r = api.patch(f"/api/consolidation/mappings/{sus['id']}", json={"group_account_id": accounts["1500"]})
    assert r.json()["suggested_by"] == "user" and r.json()["status"] == "suggested"
    assert api.patch(f"/api/consolidation/mappings/{sus['id']}", json={"status": "approved"}).status_code == 403

    reviewer = make_org_owner()
    reviewer.org_id = user.org_id
    db_session.merge(reviewer)
    db_session.commit()
    rev_api = authed_client(reviewer)
    assert rev_api.patch(f"/api/consolidation/mappings/{sus['id']}", json={"status": "approved"}).json()["status"] == "approved"

    # Re-suggesting keeps people's decisions.
    api = authed_client(user)
    again = api.post(f"/api/consolidation/entities/{ind['id']}/mappings/suggest").json()
    assert again["kept"] >= bulk["approved"] + 1 and again["created"] == 0

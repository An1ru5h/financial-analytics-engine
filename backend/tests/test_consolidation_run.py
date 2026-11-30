"""Consolidation end to end on the demo group: translation + CTA, intercompany
breaks with reasons, eliminations with maker-checker, consolidated TB,
hash-chained audit, evidence pack, drill to GL."""
import io

import pytest
from openpyxl import load_workbook

from app.consolidation import audit
from app.consolidation import engine as E
from app.db import models


@pytest.fixture
def demo(make_org_owner, authed_client, db_session):
    preparer = make_org_owner()
    reviewer = make_org_owner()
    reviewer.org_id = preparer.org_id
    db_session.merge(reviewer)
    db_session.commit()
    api = authed_client(preparer)
    g = api.post("/api/consolidation/demo")
    assert g.status_code == 200, g.text
    return api, preparer, reviewer, g.json()["id"]


def test_demo_mappings_and_counterparties_are_right(demo):
    api, _, _, gid = demo
    group = api.get(f"/api/consolidation/groups/{gid}").json()
    assert all(e["mapping"]["complete"] for e in group["entities"]), group["entities"]
    codes = {a["id"]: a["code"] for a in group["accounts"]}
    ents = {e["code"]: e["id"] for e in group["entities"]}
    india = {m["source_account_id"]: m for m in
             api.get(f"/api/consolidation/entities/{ents['IN01']}/mappings").json()["mappings"]}
    assert codes[india["2510"]["group_account_id"]] == "2500" and india["2510"]["counterparty_entity_id"] == ents["AU01"]
    assert codes[india["6510"]["group_account_id"]] == "6500"
    assert codes[india["1210"]["group_account_id"]] == "1200" and codes[india["4100"]["group_account_id"]] == "4000"
    au = {m["source_account_id"]: m for m in
          api.get(f"/api/consolidation/entities/{ents['AU01']}/mappings").json()["mappings"]}
    assert au["1520"]["counterparty_entity_id"] == ents["NZ01"] and codes[au["4530"]["group_account_id"]] == "4500"


def test_consolidate_explain_eliminate_approve(demo, authed_client, db_session):
    api, preparer, reviewer, gid = demo
    run = api.post(f"/api/consolidation/groups/{gid}/runs", json={"month": "2026-10"})
    assert run.status_code == 200, run.text
    run = run.json()
    assert run["status"] == "draft", run["blockers"]

    # Translation: India's rate and CTA.
    india = next(t for t in run["translations"] if t["code"] == "IN01")
    cash = next(l for l in india["lines"] if l["code"] == "1000")
    assert cash["translated"] == 60000.0 and cash["fx_method"] == "closing"
    fees = next(l for l in india["lines"] if l["code"] == "6500")
    assert fees["fx_method"] == "average" and fees["translated"] == 18525.0
    assert india["cta"] != 0 and next(t for t in run["translations"] if t["code"] == "AU01")["cta"] == 0

    # Intercompany: two breaks, each with the right cause.
    ic = {(m["entity_a"], m["entity_b"], m["kind"]): m for m in run["intercompany"]}
    pair = lambda a, b, k: ic.get((a, b, k)) or ic[(b, a, k)]
    inb = pair("AU01", "IN01", "balance")
    assert inb["status"] == "break" and inb["cause"] == "in_transit" and abs(inb["difference"]) == 5000.0
    assert "INV-AU-1031" in inb["reason"] and inb["evidence"][0]["txn_date"] == "2026-10-30"
    nz = pair("AU01", "NZ01", "balance")
    assert nz["status"] == "break" and nz["cause"] == "fx" and abs(nz["difference"]) == 200.0
    assert pair("AU01", "AE01", "balance")["status"] == "matched"
    assert all(m["status"] == "matched" for m in run["intercompany"] if m["kind"] == "pnl")
    assert run["summary"]["ic_breaks"] == 2

    # Aggregate balances; eliminations proposed, IC accounts net to zero only after them.
    tb = run["consolidated_tb"]
    assert tb["out_of_balance"] == 0 and tb["pro_forma_out_of_balance"] == 0
    rows = {r["code"]: r for r in tb["rows"]}
    assert rows["1500"]["pro_forma"] == 0 and rows["2500"]["pro_forma"] == 0 and rows["4500"]["pro_forma"] == 0
    assert rows["ICDIFF"]["pro_forma"] == 5200.0
    assert any("elimination" in b for b in run["blockers"])

    # Maker-checker: the preparer can't approve entries or the run.
    first = run["eliminations"][0]["id"]
    assert api.patch(f"/api/consolidation/eliminations/{first}", json={"status": "approved"}).status_code == 403
    rev = authed_client(reviewer)
    for e in run["eliminations"]:
        r = rev.patch(f"/api/consolidation/eliminations/{e['id']}", json={"status": "approved", "note": "ok"})
        assert r.status_code == 200, r.text
    state = r.json()
    assert not state["blockers"], state["blockers"]
    assert {r["code"]: r for r in state["consolidated_tb"]["rows"]}["1500"]["consolidated"] == 0

    api = authed_client(preparer)
    assert api.post(f"/api/consolidation/runs/{run['id']}/approve").status_code == 403
    rev = authed_client(reviewer)
    approved = rev.post(f"/api/consolidation/runs/{run['id']}/approve")
    assert approved.status_code == 200 and approved.json()["status"] == "approved"
    assert rev.post(f"/api/consolidation/groups/{gid}/runs", json={"month": "2026-10"}).status_code == 409

    # Drill to GL, evidence pack, audit chain.
    lines = rev.get(f"/api/consolidation/runs/{run['id']}/drill/1500").json()["lines"]
    assert [l["doc_number"] for l in lines] == ["INV-AU-1003", "INV-AU-1031"]

    pack = rev.get(f"/api/consolidation/runs/{run['id']}/evidence")
    wb = load_workbook(io.BytesIO(pack.content))
    assert {"Summary", "Consolidated TB", "FX rates", "Translation", "Mappings", "Intercompany",
            "Eliminations", "Audit chain"} <= set(wb.sheetnames)
    summary = {r[0]: r[1] for r in wb["Summary"].iter_rows(min_row=2, values_only=True)}
    assert str(summary["Audit chain"]).startswith("Verified")

    v = rev.get("/api/consolidation/audit/verify").json()
    assert v["ok"] and v["entries"] >= len(run["eliminations"]) + 3


def test_investments_eliminated_with_goodwill_and_nci_split_out(demo):
    api, _, _, gid = demo
    run = api.post(f"/api/consolidation/groups/{gid}/runs", json={"month": "2026-10"}).json()
    inv = {e["description"].split("investment in ")[1][:4]: e for e in run["eliminations"] if e["kind"] == "investment"}
    assert set(inv) == {"IN01", "NZ01", "AE01"}
    goodwill = lambda e: sum(l["debit"] for l in e["lines"] if l["code"] == "GOODWILL")
    assert goodwill(inv["IN01"]) == 7500.0 and goodwill(inv["NZ01"]) == 2800.0 and goodwill(inv["AE01"]) == 5000.0
    for e in run["eliminations"]:
        assert round(sum(l["debit"] - l["credit"] for l in e["lines"]), 2) == 0, e["description"]

    nci = [e for e in run["eliminations"] if e["kind"] == "nci"]
    assert len(nci) == 1 and "NZ01" in nci[0]["description"] and "20%" in nci[0]["description"]
    nz = next(t for t in run["translations"] if t["code"] == "NZ01")
    nz_equity = sum(l["translated"] for l in nz["lines"] if l["code"] in ("3000", "3100")) + nz["cta"]
    nz_profit = sum(l["translated"] for l in nz["lines"] if l["code"][0] in "456")
    expected_nci = round(0.2 * (nz_equity + nz_profit), 2)

    rows = {r["code"]: r for r in run["consolidated_tb"]["rows"]}
    assert rows["1600"]["pro_forma"] == 0                  # investment gone
    assert rows["3000"]["pro_forma"] == -600000.0          # only the parent's share capital left
    assert rows["GOODWILL"]["pro_forma"] == 15300.0
    assert abs(rows["NCI"]["pro_forma"] - expected_nci) <= 0.02
    assert run["consolidated_tb"]["pro_forma_out_of_balance"] == 0
    assert not any("non-controlling" in w for w in run["warnings"])


def test_tampering_with_the_audit_chain_is_detected(demo, db_session):
    api, preparer, _, gid = demo
    api.post(f"/api/consolidation/groups/{gid}/runs", json={"month": "2026-10"})
    assert audit.verify(db_session, preparer.org_id)["ok"]
    first = (db_session.query(models.AuditChainEntry).filter_by(org_id=preparer.org_id)
             .order_by(models.AuditChainEntry.seq).first())
    first.payload_json = {**first.payload_json, "month": "2026-09"}
    db_session.commit()
    v = audit.verify(db_session, preparer.org_id)
    assert not v["ok"] and v["broken_at"] == first.seq and "changed" in v["reason"]


def test_missing_rates_and_unmapped_accounts_block(demo, db_session):
    api, preparer, _, gid = demo
    db_session.query(models.FxRate).filter_by(group_id=gid, currency="NZD").delete()
    db_session.commit()
    rates = api.get(f"/api/consolidation/groups/{gid}/rates/2026-10").json()
    assert rates["missing"] == ["NZD"]
    run = api.post(f"/api/consolidation/groups/{gid}/runs", json={"month": "2026-10"}).json()
    assert run["status"] == "blocked" and any("NZD" in b for b in run["blockers"])
    put = api.put(f"/api/consolidation/groups/{gid}/rates/2026-10",
                  json={"rates": [{"currency": "NZD", "closing_rate": 0.9, "average_rate": 0.91, "historical_rate": 0.92}]})
    assert put.json()["missing"] == []
    assert api.post(f"/api/consolidation/groups/{gid}/runs", json={"month": "2026-10"}).json()["status"] == "draft"


def test_eval_set_has_50_questions_and_scores_answers(demo):
    from app.consolidation import evals
    api, _, _, gid = demo
    run = api.post(f"/api/consolidation/groups/{gid}/runs", json={"month": "2026-10"}).json()
    qs = evals.build_questions(run)
    assert len(qs) == 50 and len({q["id"] for q in qs}) == 50
    assert evals.score(qs, evals.reference_answerer(qs))["passed"] == 50
    wrong = evals.score(qs, lambda q: "I'm not sure, maybe 42.")
    assert wrong["passed"] <= 2
    nz = next(q for q in qs if q["kind"] == "cause" and "NZ01" in q["question"] and "balance sheet" in q["question"])
    assert evals.score_one(nz, "NZ booked it at a different exchange rate") and not evals.score_one(nz, "It's in transit")


def test_compute_flags_not_booked_and_missing_counterparty():
    ga = [{"id": 1, "code": "1500", "name": "IC rec", "account_type": "Other Current Asset", "fx_method": None,
           "is_intercompany": True},
          {"id": 2, "code": "3000", "name": "Equity", "account_type": "Equity", "fx_method": None, "is_intercompany": False}]
    ents = [
        {"id": 1, "code": "P", "name": "P", "functional_currency": "AUD", "method": "full", "ownership_pct": 100,
         "tb": [{"account_id": "a", "account_name": "IC rec - S", "balance": 100},
                {"account_id": "b", "account_name": "Equity", "balance": -100}], "gl": [], "error": None,
         "mappings": {"a": {"group_account_id": 1, "status": "approved", "counterparty_entity_id": 2},
                      "b": {"group_account_id": 2, "status": "approved", "counterparty_entity_id": None}}},
        {"id": 2, "code": "S", "name": "S", "functional_currency": "AUD", "method": "full", "ownership_pct": 80,
         "tb": [], "gl": [], "error": None, "mappings": {}},
    ]
    res = E.compute({"name": "G", "presentation_currency": "AUD"}, ents, ga, {}, "2026-10")
    m = res["intercompany"][0]
    assert m["cause"] == "not_booked" and "S has nothing booked" in m["reason"]

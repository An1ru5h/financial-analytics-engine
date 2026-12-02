"""AI mapping suggestions, Ask over consolidation results, entity-scoped access."""
import json
import uuid

import pytest

from app.consolidation import ask
from app.consolidation import mapping as M
from app.db import models


def _chat(api, message):
    return api.post("/api/chat/message", json={"message": message, "session_id": f"t-{uuid.uuid4()}"})


GROUP = [{"id": 1, "code": "6100", "name": "Rent", "account_type": "Expense"},
         {"id": 2, "code": "6900", "name": "Other operating expenses", "account_type": "Expense"},
         {"id": 3, "code": "4000", "name": "Sales", "account_type": "Income"},
         {"id": 4, "code": "1500", "name": "IC receivable", "account_type": "Other Current Asset", "is_intercompany": True}]


def test_llm_suggester_sends_names_only_and_is_capped_and_class_checked():
    seen = {}

    def call(system, user):
        seen["payload"] = json.loads(user)
        return json.dumps({"mappings": [
            {"source_id": "7010", "group_account_id": 2, "confidence": 0.99, "reason": "Courier costs are opex"},
            {"source_id": "7020", "group_account_id": 3, "confidence": 0.9, "reason": "wrong class on purpose"},
            {"source_id": "7030", "group_account_id": None}]})

    src = [{"id": "7010", "name": "Couriers", "account_type": "Expense", "balance": 999},
           {"id": "7020", "name": "Bank fees", "account_type": "Expense"},
           {"id": "7030", "name": "Zzz", "account_type": "Expense"}]
    out = {r["source_account_id"]: r for r in M.suggest(src, GROUP, ai=M.llm_suggester(call))}
    assert "balance" not in json.dumps(seen["payload"]) and "999" not in json.dumps(seen["payload"])
    assert out["7010"]["group_account_id"] == 2 and out["7010"]["suggested_by"] == "ai"
    assert out["7010"]["confidence"] == 0.85 and out["7010"]["reason"].startswith("AI:")
    assert out["7020"]["suggested_by"] == "rule"  # income for an expense was refused
    assert out["7030"]["group_account_id"] is None


def test_a_failing_model_leaves_rule_suggestions():
    def boom(*_):
        raise RuntimeError("timeout")
    out = M.suggest([{"id": "1", "name": "Zzz", "account_type": "Expense"}], GROUP, ai=M.llm_suggester(boom))
    assert out[0]["group_account_id"] is None and out[0]["suggested_by"] == "rule"


@pytest.fixture
def group(make_org_owner, authed_client, db_session):
    cfo = make_org_owner()
    api = authed_client(cfo)
    gid = api.post("/api/consolidation/demo").json()["id"]
    run = api.post(f"/api/consolidation/groups/{gid}/runs", json={"month": "2026-10"}).json()
    india = make_org_owner()
    india.org_id, india.role = cfo.org_id, "member"
    db_session.merge(india)
    db_session.commit()
    return api, cfo, india, gid, run


def test_ask_answers_consolidation_questions_from_the_run(group, monkeypatch):
    api, _, _, _, run = group
    captured = {}

    def fake_llm(system, user):
        captured["user"] = user
        return "IN01's cash at bank is 60,000.00 AUD [x]."
    monkeypatch.setattr(ask, "default_llm_call", fake_llm)
    monkeypatch.setattr("app.core.llm.is_configured", lambda: True)
    r = _chat(api, "What is IN01's cash at bank in AUD?")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["text"].startswith("IN01's cash") and body["audit_metadata"]["used_ai"]
    assert "Consolidated TB" in captured["user"] and "INV-AU-1031" in captured["user"]
    assert "txn_date" not in captured["user"]  # aggregates only, no GL rows


def test_ask_falls_back_to_matching_facts_when_the_model_is_off(group):
    api, *_ = group
    body = _chat(api, "Why doesn't the intercompany balance with NZ01 agree?").json()
    assert "AI model isn't available" in body["text"] and "NZ01" in body["text"]
    assert body["audit_metadata"]["used_ai"] is False


def test_non_consolidation_questions_still_go_to_the_dataset_engine(group, monkeypatch):
    api, *_ = group
    called = {}
    monkeypatch.setattr("app.api.chat.Orchestrator.execute_and_explain",
                        lambda self, q, dataset_ctx=None, history=None: called.setdefault("q", q) and {"text": "dataset answer"})
    body = _chat(api, "Show revenue by region").json()
    assert called["q"] == "Show revenue by region" and body["text"] == "dataset answer"


def test_entity_scoped_user_sees_only_their_entities(group, authed_client):
    api, cfo, india, gid, run = group
    assert api.put(f"/api/consolidation/access/{india.id}", json={"entity_codes": ["in01"]}).json()["entity_codes"] == ["IN01"]
    assert api.put(f"/api/consolidation/access/{cfo.id}", json={"entity_codes": ["AU01"]}).status_code == 400
    au_id = next(e["id"] for e in api.get(f"/api/consolidation/groups/{gid}").json()["entities"] if e["code"] == "AU01")

    ind = authed_client(india)  # every client now acts as the India controller
    g = ind.get(f"/api/consolidation/groups/{gid}").json()
    assert [e["code"] for e in g["entities"]] == ["IN01"]
    in_id = g["entities"][0]["id"]
    assert ind.get(f"/api/consolidation/entities/{au_id}/mappings").status_code == 404
    assert ind.get(f"/api/consolidation/entities/{in_id}/mappings").status_code == 200

    v = ind.get(f"/api/consolidation/runs/{run['id']}").json()
    assert [t["code"] for t in v["translations"]] == ["IN01"]
    assert all("IN01" in (m["entity_a"], m["entity_b"]) for m in v["intercompany"])
    assert v["consolidated_tb"]["out_of_balance"] is None
    assert all(r["consolidated"] is None and set(r["by_entity"]) == {"IN01"} for r in v["consolidated_tb"]["rows"])

    for call in (lambda: ind.post(f"/api/consolidation/groups/{gid}/runs", json={"month": "2026-10"}),
                 lambda: ind.post(f"/api/consolidation/runs/{run['id']}/approve"),
                 lambda: ind.get(f"/api/consolidation/runs/{run['id']}/evidence"),
                 lambda: ind.get("/api/consolidation/access")):
        assert call().status_code == 403

    body = _chat(ind, "What is AU01's cash at bank?").json()
    assert "AU01 2026-10" not in body["text"]  # no AU01 entity facts for an IN01-only user

    api = authed_client(cfo)
    assert api.put(f"/api/consolidation/access/{india.id}", json={"entity_codes": []}).json()["scope"] == "group"

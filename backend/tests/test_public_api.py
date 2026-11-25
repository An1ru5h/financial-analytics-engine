"""The public API (/v1) and the API keys behind it."""
from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from app.close import explain as X
from app.core import api_keys as K
from app.core.config import settings
from app.db import models
from app.main import app
from test_ledger_export_layouts import A, OCT_PNL, _llm, path, qbo_chart, qbo_gl, qbo_tb

XLSX_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
ALL_SCOPES = ["close:read", "close:run", "files:write"]


@pytest.fixture
def owner_app(make_org_owner, authed_client):
    owner = make_org_owner()
    return owner, authed_client(owner)


def make_key(api, scopes=ALL_SCOPES, **kw):
    r = api.post("/api/api-keys", json={"name": "ERP sync", "scopes": scopes, **kw})
    assert r.status_code == 201, r.text
    return r.json()


def v1(secret=None):
    c = TestClient(app)
    if secret:
        c.headers["Authorization"] = f"Bearer {secret}"
    return c


# --- keys -------------------------------------------------------------------------------

def test_an_owner_creates_a_key_and_sees_its_secret_once(owner_app, db_session):
    owner, api = owner_app
    key = make_key(api)
    assert key["secret"].startswith("sid_live_") and key["prefix"] == key["secret"][:15]
    assert key["status"] == "active" and key["scopes"] == ALL_SCOPES and key["created_by"] == "Test Owner"
    listed = api.get("/api/api-keys").json()
    assert [k["id"] for k in listed] == [key["id"]] and "secret" not in listed[0]
    row = db_session.get(models.ApiKey, key["id"])
    assert row.secret_hash == K.hash_secret(key["secret"]) and key["secret"] not in row.secret_hash

    me = v1(key["secret"]).get("/v1/key").json()
    assert me == {"object": "api_key", "id": key["id"], "name": "ERP sync", "prefix": key["prefix"],
                  "scopes": ALL_SCOPES, "organization_id": owner.org_id, "acts_for": "Test Owner"}
    assert api.get("/api/api-keys").json()[0]["last_used_at"] is not None


def test_unknown_scopes_and_members_are_refused(owner_app, db_session, authed_client):
    owner, api = owner_app
    r = api.post("/api/api-keys", json={"name": "x", "scopes": ["close:approve"]})
    assert r.status_code == 422 and "close:approve" in r.text
    member = models.User(firebase_uid=f"m-{owner.id}-{datetime.utcnow().timestamp()}", email="m@example.com",
                         name="Member", org_id=owner.org_id, role="member")
    db_session.add(member)
    db_session.commit()
    assert authed_client(member).post("/api/api-keys", json={"name": "x", "scopes": ["close:read"]}).status_code == 403


def test_bad_revoked_and_expired_keys_are_turned_away_in_one_error_shape(owner_app, db_session):
    _, api = owner_app
    r = v1().get("/v1/ledgers")
    assert r.status_code == 401 and r.json()["error"]["type"] == "authentication_error"
    assert r.json()["error"]["request_id"] == r.headers["X-Request-ID"]
    assert v1("sid_live_" + "x" * 43).get("/v1/key").json()["error"]["message"] == "This API key isn't valid."
    assert "isn't a Sidwell API key" in v1("sk-something").get("/v1/key").json()["error"]["message"]

    key = make_key(api)
    revoked = api.delete(f"/api/api-keys/{key['id']}").json()
    assert revoked["status"] == "revoked"
    assert v1(key["secret"]).get("/v1/key").json()["error"]["message"] == "This API key was revoked."

    old = make_key(api, expires_in_days=1)
    row = db_session.get(models.ApiKey, old["id"])
    row.expires_at = datetime.utcnow() - timedelta(minutes=1)
    db_session.commit()
    assert v1(old["secret"]).get("/v1/key").json()["error"]["message"] == "This API key has expired."


def test_a_key_stops_when_its_creator_leaves(owner_app, make_org_owner, db_session):
    owner, api = owner_app
    key = make_key(api)
    elsewhere = make_org_owner()
    row = db_session.get(models.User, owner.id)
    row.org_id = elsewhere.org_id
    db_session.commit()
    try:
        assert "no longer in the organisation" in v1(key["secret"]).get("/v1/key").json()["error"]["message"]
    finally:
        row.org_id = owner.org_id
        db_session.commit()


def test_scopes_limit_what_a_key_can_do(owner_app):
    _, api = owner_app
    reader = v1(make_key(api, scopes=["close:read"])["secret"])
    assert reader.get("/v1/ledgers").status_code == 200
    r = reader.post("/v1/ledgers", json={"name": "Acme"})
    assert r.status_code == 403 and r.json()["error"]["type"] == "permission_error"
    assert "'files:write'" in r.json()["error"]["message"]


def test_keys_only_see_their_own_organisation(owner_app, make_org_owner, authed_client):
    _, api = owner_app
    mine = v1(make_key(api)["secret"])
    lid = mine.post("/v1/ledgers", json={"name": "Mine"}).json()["id"]
    pid = mine.post("/v1/periods", json={"ledger_id": lid, "month": "2026-10"}).json()["id"]
    theirs = v1(make_key(authed_client(make_org_owner()))["secret"])
    assert theirs.get(f"/v1/periods/{pid}").json()["error"]["type"] == "not_found"
    assert theirs.get("/v1/ledgers").json()["data"] == []
    assert theirs.post(f"/v1/ledgers/{lid}/files/trial_balance", data={"month": "2026-10"},
                       files={"file": ("tb.csv", qbo_tb(), "text/csv")}).status_code == 404


def test_rate_limit_and_validation_errors(owner_app, monkeypatch):
    _, api = owner_app
    c = v1(make_key(api)["secret"])
    r = c.post("/v1/periods", json={"ledger_id": 1, "month": "October"})
    assert r.status_code == 422 and r.json()["error"]["type"] == "invalid_request"
    assert r.json()["error"]["details"][0]["field"] == "month"
    monkeypatch.setattr(settings, "API_RATE_LIMIT_PER_MINUTE", 2)
    c2 = v1(make_key(api)["secret"])
    assert [c2.get("/v1/key").status_code for _ in range(3)] == [200, 200, 429]
    r = c2.get("/v1/key")
    assert r.json()["error"]["type"] == "rate_limited" and r.headers["Retry-After"] == "60"


# --- a close, end to end, through the API ---------------------------------------------------

def test_a_close_runs_end_to_end_through_the_api(owner_app, authed_client, db_session, monkeypatch):
    monkeypatch.setattr(X, "default_llm", _llm)
    owner, api = owner_app
    key = make_key(api)
    c = v1(key["secret"])

    ledger = c.post("/v1/ledgers", json={"name": "Sidwell Test Co (QuickBooks exports)", "currency": "USD"})
    assert ledger.status_code == 201 and ledger.json()["kind"] == "ledger_file"
    lid = ledger.json()["id"]

    def upload(kind, name, data, **form):
        return c.post(f"/v1/ledgers/{lid}/files/{kind}", data=form, files={"file": (name, data, "text/csv")})

    dry = upload("trial_balance", "TB.csv", qbo_tb(), month="2026-10", dry_run="true").json()
    assert dry["saved"] is False and dry["ok"] and dry["summary"]["accounts"] == 15
    assert c.get(f"/v1/ledgers").json()["data"][0]["id"] == lid
    for kind, name, data, form in [
        ("trial_balance", "TB Oct.csv", qbo_tb(), {"month": "2026-10"}),
        ("trial_balance", "TB Sep.csv", qbo_tb({n: a[5] for n, a in A.items()}, "September 30, 2026"), {"month": "2026-09"}),
        ("chart_of_accounts", "Account List.csv", qbo_chart(), {}),
        ("gl_detail", "General Ledger.xlsx", qbo_gl(), {}),
    ]:
        r = upload(kind, name, data, **form)
        assert r.status_code == 200 and r.json()["saved"] is True, r.text

    bad = upload("gl_detail", "notes.csv", b"just,some\nwords,here\n")
    assert bad.status_code == 422 and bad.json()["error"]["type"] == "invalid_request"
    assert bad.json()["error"]["details"]  # the issues, for the caller to show

    first = c.post("/v1/periods", json={"ledger_id": lid, "month": "2026-10"})
    assert first.status_code == 201 and first.json()["last_run"] is None
    again = c.post("/v1/periods", json={"ledger_id": lid, "month": "2026-10"})
    assert again.status_code == 200 and again.json()["id"] == first.json()["id"]
    pid = first.json()["id"]
    bad_pct = c.patch(f"/v1/periods/{pid}", json={"materiality": {"percent": 5}})
    assert bad_pct.status_code == 400 and "between 0 and 1" in bad_pct.json()["error"]["message"]
    set_mat = c.patch(f"/v1/periods/{pid}", json={"materiality": {"absolute": 1, "percent": 0}})
    assert set_mat.json()["materiality"] == {"absolute": 1.0, "percent": 0.0}

    run = c.post(f"/v1/periods/{pid}/runs")
    assert run.status_code == 201, run.text
    detail = run.json()
    assert detail["last_run"]["status"] == "succeeded" and detail["last_run"]["snapshot_hash"]
    assert {t["id"]: t["status"] for t in detail["tie_outs"]}["tb_balances"] == "pass"
    actual = {v["account_name"]: v["actual"] for v in detail["variances"]}
    assert all(actual[path(n)] == amount for n, amount in OCT_PNL.items())
    explained = [v for v in detail["variances"] if v["explained_by"] == "ai"]
    assert explained and all(v["citations"] and v["material"] for v in explained)
    assert c.get(f"/v1/periods/{pid}").json() == detail

    material = c.get(f"/v1/periods/{pid}/variances", params={"material": "true"}).json()["data"]
    assert material and all(v["material"] for v in material)
    assert c.get("/v1/periods", params={"month": "2026-10", "ledger_id": lid}).json()["data"][0]["id"] == pid

    pack = c.get(f"/v1/periods/{pid}/evidence-pack")
    assert pack.status_code == 200 and pack.headers["content-type"] == XLSX_TYPE and pack.content[:2] == b"PK"

    # The audit trail says the key did it
    events = (db_session.query(models.ActivityEvent).filter(models.ActivityEvent.org_id == owner.org_id)
              .order_by(models.ActivityEvent.id).all())
    via_key = [e for e in events if e.actor_type == "api_key"]
    assert via_key and all(e.details_json["api_key"]["prefix"] == key["prefix"] for e in via_key)
    assert all(e.actor_user_id == owner.id for e in via_key)
    assert any(key["prefix"] in (e.summary or "") for e in via_key)

    # Sign-off stays human: the key's creator prepared this close, so can't approve it
    r = authed_client(owner).post(f"/api/close/periods/{pid}/approve")
    assert r.status_code == 409 and "someone else has to approve" in r.json()["detail"]
    assert "/periods/{period_id}/approve" not in v1().get("/v1/openapi.json").json()["paths"]

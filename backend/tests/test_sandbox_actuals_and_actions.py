"""Two changes from an accountant's review of the quarter review:

1. Against actuals (this month vs last), only Confirmed drivers count. Inferred
   items are listed separately to check and never called drivers. The Likely
   tag stays for comparisons against budget, where assumptions come in.
2. Where numbers don't match, the reviewer records what they did about each
   flag or mismatched figure, and that goes into the hash-chained audit log.
"""
import pytest
from fastapi.testclient import TestClient

from app.core.auth import AuthenticatedUser, get_optional_current_user
from app.main import app
from app.sandbox import audit, explain, pipeline, sample, store


@pytest.fixture(autouse=True)
def _fresh_store():
    store.clear()
    yield
    store.clear()


def _run(ai=False):
    s = store.create("sample", sample.QUARTER, None)
    pipeline.load_sample(s)
    pipeline.apply_scrub(s, [])
    pipeline.save_context(s, s.context)
    s.ai_enabled = ai
    pipeline.run(s)
    return s


# --- 1. Confirmed drivers only against actuals ------------------------------------------------

def test_comparison_is_budget_only_when_material_against_budget():
    assert explain.comparison({"material_budget": True, "material_prior": True}) == "budget"
    assert explain.comparison({"material_budget": False, "material_prior": True}) == "actuals"
    assert explain.comparison({"material_budget": False, "material_prior": True, "budget": None}) == "actuals"


def test_against_actuals_every_driver_is_confirmed_and_inferred_items_are_to_check():
    s = _run()
    actuals = [v for v in s.results["variances"] if v["comparison"] == "actuals"]
    assert actuals, "the sample company should have variances material only against the prior month"
    for v in actuals:
        assert v["drivers"] and all(d["status"] == "Confirmed" for d in v["drivers"]), v["key"]
        for c in v["to_check"]:
            assert c["status"] == "Needs checking"
            assert "impact" not in c  # not a driver, so no $ impact is claimed
            assert c["reason"].startswith("Needs checking, not counted as a driver")
            assert c["txn_ids"]
    assert any(v["to_check"] for v in actuals)


def test_against_actuals_the_wording_never_says_likely():
    for ai in (False, True):
        s = _run(ai=ai)
        for v in s.results["variances"]:
            if v["comparison"] == "actuals":
                assert "likely" not in v["wording"]["text"].lower(), (ai, v["key"], v["wording"]["text"])


def test_against_actuals_the_ai_is_given_confirmed_drivers_only():
    s = _run()
    payload = pipeline.ai_payload(s)
    by_key = {v["key"]: v for v in s.results["variances"]}
    for v, facts in zip(s.results["variances"], payload["items"]):
        if by_key[v["key"]]["comparison"] == "actuals":
            assert all(d["status"] == "Confirmed" for d in facts["drivers"])


def test_against_budget_likely_drivers_are_kept():
    s = _run()
    budget = [v for v in s.results["variances"] if v["comparison"] == "budget"]
    assert any(d["status"] == "Likely" for v in budget for d in v["drivers"])
    assert all(v["to_check"] == [] for v in budget)


def test_the_run_records_how_many_were_compared_with_actuals():
    s = _run()
    e = [x for x in s.audit if x["action"] == "Found and explained material variances"][-1]
    n_act = sum(v["comparison"] == "actuals" for v in s.results["variances"])
    assert e["data"]["against_actuals_confirmed_only"] == n_act
    assert e["data"]["against_budget"] == len(s.results["variances"]) - n_act


# --- 2. Actions where numbers don't match ----------------------------------------------------

def test_recording_an_action_on_a_flag_goes_into_the_audit_chain():
    s = _run()
    f = s.results["exceptions"][0]
    before = len(s.audit)
    act = pipeline.set_action(s, "flag", f["id"], "investigating", "Asked AP for the bill", by="Controller")
    assert act["label"] == "Investigating" and act["note"] == "Asked AP for the bill"
    assert f["action"] == act
    e = s.audit[-1]
    assert len(s.audit) == before + 1
    assert e["action"] == "Recorded action: Investigating" and e["outcome"] == "Investigating"
    assert e["data"]["flag"] == f["id"] and e["data"]["previous_status"] is None
    assert e["reason"] == "Asked AP for the bill" and e["by"] == "Controller"
    assert audit.verify(s.audit)

    pipeline.set_action(s, "flag", f["id"], "explained", "", by="Controller")
    assert s.audit[-1]["data"]["previous_status"] == "Investigating"
    assert s.audit[-1]["reason"] == "No note"
    assert audit.verify(s.audit)


def test_an_action_survives_a_re_run():
    s = _run()
    f = s.results["exceptions"][0]
    pipeline.set_action(s, "flag", f["id"], "needs_adjustment", "Reverse the duplicate")
    pipeline.run(s, reason="Re-run")
    again = next(x for x in s.results["exceptions"] if x["id"] == f["id"])
    assert again["action"]["label"] == "Needs adjustment"


def test_actions_on_a_figure_that_does_not_match():
    s = _run()
    r = next(x for x in s.results["tieout"] if x["status"] == "mismatch")
    item_id = f"{r['entity']}|{r['month']}|{r['figure']}"
    pipeline.set_action(s, "tieout", item_id, "explained", "Timing, posted in January")
    assert r["action"]["label"] == "Explained"
    assert s.audit[-1]["step"] == "4. Tie-out" and s.audit[-1]["data"]["difference"] == r["difference"]
    matched = next(x for x in s.results["tieout"] if x["status"] == "match")
    with pytest.raises(pipeline.StepError):
        pipeline.set_action(s, "tieout", f"{matched['entity']}|{matched['month']}|{matched['figure']}", "explained")


def test_summary_counts_actions_and_unactioned_items_count_as_open():
    s = _run()
    total = len(s.results["exceptions"]) + sum(x["status"] == "mismatch" for x in s.results["tieout"])
    assert pipeline.summary(s)["actions"]["Open"] == total
    pipeline.set_action(s, "flag", s.results["exceptions"][0]["id"], "explained")
    counts = pipeline.summary(s)["actions"]
    assert counts["Explained"] == 1 and counts["Open"] == total - 1


def test_bad_actions_are_refused():
    s = _run()
    with pytest.raises(pipeline.StepError):
        pipeline.set_action(s, "flag", "no-such-flag", "open")
    with pytest.raises(pipeline.StepError):
        pipeline.set_action(s, "flag", s.results["exceptions"][0]["id"], "ignored")
    long = pipeline.set_action(s, "flag", s.results["exceptions"][0]["id"], "open", "x" * 900)
    assert len(long["note"]) == pipeline.MAX_ACTION_NOTE


def test_actions_endpoint():
    app.dependency_overrides[get_optional_current_user] = lambda: AuthenticatedUser(uid="uid-1", email="a@b.c")
    try:
        client = TestClient(app)
        r = client.post("/api/sandbox/sessions", json={"source": "sample"})
        assert r.status_code == 200, r.text
        sid = r.json()["id"]
        assert client.post(f"/api/sandbox/sessions/{sid}/scrub", json={"sensitive": []}).status_code == 200
        assert client.put(f"/api/sandbox/sessions/{sid}/context", json={"answers": r.json()["context"]}).status_code == 200
        r = client.post(f"/api/sandbox/sessions/{sid}/run")
        assert r.status_code == 200, r.text
        st = r.json()
        fid = st["results"]["exceptions"][0]["id"]
        r = client.post(f"/api/sandbox/sessions/{sid}/actions",
                        json={"kind": "flag", "id": fid, "status": "investigating", "note": "Checking"})
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["results"]["exceptions"][0]["action"]["label"] == "Investigating"
        assert body["summary"]["actions"]["Investigating"] == 1
        assert [x["id"] for x in body["action_statuses"]] == ["open", "investigating", "explained", "needs_adjustment"]
        bad = client.post(f"/api/sandbox/sessions/{sid}/actions", json={"kind": "flag", "id": fid, "status": "nope"})
        assert bad.status_code == 422
    finally:
        app.dependency_overrides.pop(get_optional_current_user, None)

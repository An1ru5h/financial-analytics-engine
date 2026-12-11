"""The quarter review sandbox: the planted errors are always caught, nothing
unscrubbed is processed or sent, and the demo makes no live AI calls."""
import csv
import io
import json

import pytest
from fastapi.testclient import TestClient

from app.core import egress
from app.core.auth import get_optional_current_user
from app.core.config import settings
from app.main import app
from app.sandbox import audit, pipeline, sample, store
from tests.premask import premask_all


@pytest.fixture(autouse=True)
def _fresh_store():
    store.clear()
    yield
    store.clear()


@pytest.fixture
def no_outbound(monkeypatch):
    """Fail loudly on any outbound call or AI call; return the list of attempts."""
    calls = []

    def _blocked(*a, **k):
        calls.append((a, k))
        raise AssertionError(f"outbound call attempted: {a}")

    monkeypatch.setattr(egress, "check", _blocked)
    monkeypatch.setattr(egress, "get", _blocked)
    monkeypatch.setattr(egress, "post", _blocked)
    monkeypatch.setattr(pipeline, "LIVE_LLM", _blocked)
    import app.close.explain as close_explain
    monkeypatch.setattr(close_explain, "default_llm", _blocked)
    return calls


def _sample_session(ai=False):
    s = store.create("sample", sample.QUARTER, None)
    pipeline.load_sample(s)
    pipeline.apply_scrub(s, [])
    pipeline.save_context(s, s.context)
    s.ai_enabled = ai
    pipeline.run(s)
    return s


def _add_masked(s, kind, name, content, fields, append=False):
    return pipeline.add_file(s, kind, name, content, premasked=True, mask_counts=fields["mask_counts"],
                             original_sha256=fields["original_sha256"], append=append)


def _upload_session(files=None, sensitive=()):
    """An upload session fed files masked the way the browser masks them."""
    s = store.create("upload", sample.QUARTER, "uid-1")
    for kind, (name, content, fields) in premask_all(files or sample.build_files(), list(sensitive)).items():
        _add_masked(s, kind, name, content, fields)
    return s


# --- the planted errors ----------------------------------------------------------------

def test_sample_finds_exactly_the_four_planted_errors():
    r = _sample_session().results
    issues = [f for f in r["exceptions"] if f["severity"] == "issue"]
    assert r["exception_counts"]["by_rule"] == {
        "receipt_without_bill": 1, "duplicate_invoice": 1, "cutoff_late_invoice": 1, "bank_ledger_unmatched": 1}
    assert len(issues) == 4

    a = next(f for f in issues if f["rule_id"] == "receipt_without_bill")
    assert a["entity"] == "Logistics" and a["txn_ids"] == ["Logistics|RCPT-L-1003"] and a["amount"] == 6980.00

    b = next(f for f in issues if f["rule_id"] == "duplicate_invoice")
    assert b["entity"] == "Wholesale" and b["amount"] == 8460.00 and len(b["txn_ids"]) == 2
    assert "2026-11-15" in b["detail"] and "2026-11-14" in b["detail"]

    d = next(f for f in issues if f["rule_id"] == "cutoff_late_invoice")
    assert d["entity"] == "Retail" and d["month"] == "2026-12" and d["amount"] == 12750.00

    c = next(f for f in issues if f["rule_id"] == "bank_ledger_unmatched")
    assert c["entity"] == "Retail" and c["amount"] == 1845.00 and len(c["bank_ids"]) == 1

    mism = [t for t in r["tieout"] if t["status"] == "mismatch" and t["entity"] == "Retail"]
    assert {(t["month"], t["figure"]) for t in mism} == {
        ("2026-12", "Revenue"), ("2026-12", "Gross margin"), ("2026-12", "Net profit")}
    for t in mism:
        assert t["difference"] == 12750.00
        assert t["explained_by"]["flag_id"] == d["id"]
    others = [t for t in r["tieout"] if t["status"] == "mismatch" and t["entity"] not in ("Retail", "Group")]
    assert others == []


def test_every_flag_and_driver_cites_transactions_that_exist():
    s = _sample_session()
    r = s.results
    txn_ids = {l["txn_id"] for l in s.data["gl"]["lines"]}
    bank_ids = {b["id"] for b in s.data["bank"]["lines"]}
    for f in r["exceptions"]:
        assert f["txn_ids"] or f["bank_ids"]
        assert set(f["txn_ids"]) <= txn_ids and set(f["bank_ids"]) <= bank_ids
    for v in r["variances"]:
        assert 1 <= len(v["drivers"]) <= 5
        assert any(d["status"] == "Confirmed" for d in v["drivers"])
        for d in v["drivers"]:
            assert d["status"] in ("Confirmed", "Likely")
            assert d["txn_ids"] and set(d["txn_ids"]) <= txn_ids


def test_explanations_use_the_context_profile():
    r = _sample_session().results
    keys = {v["key"]: v for v in r["variances"]}
    assert set(keys) >= {"Wholesale|2026-12|4000", "Retail|2026-12|4100", "Retail|2026-11|6200",
                         "Logistics|2026-11|6500"}
    marketing = keys["Retail|2026-11|6200"]
    assert any(d["status"] == "Likely" and "Black Friday" in d["label"] for d in marketing["drivers"])
    assert "Black Friday" in marketing["wording"]["text"]
    assert "Retail Operations Manager" in marketing["wording"]["text"]
    stores = keys["Retail|2026-12|4100"]
    assert any(d["kind"] == "seasonality" for d in stores["drivers"])


# --- scrubbing ---------------------------------------------------------------------------

def test_scrubbed_data_holds_no_original_names_or_personal_data():
    s = _sample_session()
    assert s.raw == {}
    blob = json.dumps([s.data, s.results, pipeline.state(s)], default=str)
    for secret in ["Eastgate Property Trust", "Ridgeline Outfitters", "Harbourview", "Coral Coast Events",
                   "Sarah Nguyen", "sarah.nguyen@example.com", "0412 555 019", "51 824 753 556", "062-118",
                   "Pallet Republic", "EASTGATE PROPERTY TRUST"]:
        assert secret not in blob, secret
    assert s.scrub_report["counts"]["emails"] >= 6
    assert s.scrub_report["preview"]


def test_marked_sensitive_column_is_masked():
    s = _upload_session(sensitive=["Memo"])
    assert all(l["memo"] in ("", "[masked]") for l in s.data["gl"]["lines"])


def test_nothing_runs_before_scrubbing():
    s = store.create("sample", sample.QUARTER, None)
    pipeline.load_sample(s)
    with pytest.raises(pipeline.StepError):
        pipeline.run(s)
    with pytest.raises(pipeline.StepError):
        pipeline.run(store.create("upload", sample.QUARTER, "uid-1"))


def test_ai_payload_holds_no_unscrubbed_names():
    s = _sample_session(ai=True)
    payload = json.dumps(pipeline.ai_payload(s))
    for name in ["Eastgate", "Ridgeline", "Harbourview", "Coral Coast", "Nguyen", "Brightline", "Southern Petroleum"]:
        assert name not in payload, name
    assert "Supplier" in payload or "Customer" in payload


# --- rules, re-runs, sign-off, audit --------------------------------------------------------

def test_editing_a_rule_changes_the_result_and_is_logged():
    s = _sample_session()
    pipeline.set_rule(s, "receipt_without_bill", {"days": 60})
    assert s.results["exception_counts"]["by_rule"]["receipt_without_bill"] == 0
    change = next(e for e in s.audit if e["action"].startswith("Changed rule A"))
    assert change["rule"]["params"]["days"] == 60 and change["rule"]["previous"]["days"] == 14
    rerun = [e for e in s.audit if e["rule"] and e["rule"]["id"] == "receipt_without_bill"
             and e["action"].startswith("Ran rule")][-1]
    assert rerun["outcome"] == "0 flags (was 1)"
    assert audit.verify(s.audit)


def test_rule_settings_are_validated():
    s = _sample_session()
    with pytest.raises(pipeline.StepError):
        pipeline.set_rule(s, "receipt_without_bill", {"days": 9999})
    with pytest.raises(pipeline.StepError):
        pipeline.set_rule(s, "duplicate_invoice", {"nope": 1})


def test_sign_off_survives_unrelated_rerun_and_resets_when_drivers_change():
    s = _sample_session()
    key = "Retail|2026-11|6200"
    pipeline.sign_off(s, key, "Controller")
    pipeline.set_rule(s, "duplicate_invoice", {"window_days": 5})
    assert s.signoffs[key]["status"] == "signed_off"
    pipeline.set_rule(s, "materiality", {"amount": 50000})
    assert s.signoffs[key]["status"] == "needs_review"
    assert any(e["action"] == "Sign-off reset" for e in s.audit)
    assert pipeline.summary(s)["signed_off"] == 0


def test_summary_counts():
    s = _sample_session()
    for v in s.results["variances"]:
        pipeline.sign_off(s, v["key"], "Controller")
    sm = pipeline.summary(s)
    assert sm["figures_compared"] == 72 and sm["figures_mismatched"] == 6
    assert sm["entity_mismatches"] == sm["mismatches_explained"] == 3
    assert sm["issues_found"] == 4
    assert sm["signed_off"] == sm["explanations"] >= 5
    assert sm["audit_chain_ok"]


# --- privacy guarantees -----------------------------------------------------------------------

def test_upload_run_with_ai_off_makes_no_outbound_calls(no_outbound):
    s = _upload_session()
    assert s.ai_enabled is False
    pipeline.apply_scrub(s, [])
    pipeline.save_context(s, sample.CONTEXT)
    pipeline.run(s)
    pipeline.set_rule(s, "receipt_without_bill", {"days": 30})
    pipeline.sign_off(s, s.results["variances"][0]["key"], "Controller")
    assert no_outbound == []
    assert all(v["wording"]["by"] == "code" for v in s.results["variances"])


def test_demo_makes_no_live_ai_calls_and_every_explanation_is_prepared(no_outbound):
    s = _sample_session(ai=True)
    assert no_outbound == []
    missing = [v["key"] for v in s.results["variances"] if v["wording"]["by"] != "ai"]
    assert missing == [], (f"No prepared AI wording for {missing}. Re-run "
                           "scripts/build_sample_explanations.py after changing the sample or the drivers.")


def test_upload_with_ai_on_uses_the_live_model_and_checks_it(monkeypatch):
    sent = []

    def fake(messages):
        sent.append(messages)
        facts = json.loads(messages[1]["content"].split("\n", 1)[1])
        return json.dumps({"explanation": f"Moved by A${abs(facts['actual']):,.2f}.",
                           "cited_txn_ids": facts["drivers"][0]["txn_ids"][:1]})

    monkeypatch.setattr(pipeline, "LIVE_LLM", fake)
    s = _upload_session()
    pipeline.apply_scrub(s, [])
    pipeline.save_context(s, sample.CONTEXT)
    pipeline.run(s)
    pipeline.set_ai(s, True)
    assert sent and all(v["wording"]["by"] == "ai" for v in s.results["variances"])
    assert "Eastgate" not in json.dumps(sent)


# --- shapes of upload ------------------------------------------------------------------------

def test_upload_without_entity_column_is_one_entity():
    files = sample.build_files()
    name, content = files["gl"]
    rows = list(csv.reader(io.StringIO(content.decode())))
    keep = [i for i, h in enumerate(rows[0]) if h != "Entity"]
    out = io.StringIO()
    csv.writer(out).writerows([[r[i] for i in keep] for r in rows if r[1] == "Retail" or r[1] == "Entity"])
    s = _upload_session({"gl": (name, out.getvalue().encode()), "reported": files["reported"]})
    pipeline.apply_scrub(s, [])
    r = pipeline.run(s)
    assert r["entities"] == ["Company"] and r["multi_entity"] is False
    assert all(t["entity"] != "Group" for t in r["tieout"])


def test_oversized_file_is_refused():
    s = store.create("upload", sample.QUARTER, "uid-1")
    with pytest.raises(pipeline.StepError, match="MB"):
        pipeline.add_file(s, "gl", "big.csv", b"x" * (store.MAX_FILE_BYTES + 1), premasked=True)


def test_session_total_is_capped(monkeypatch):
    monkeypatch.setattr(pipeline, "MAX_SESSION_BYTES", 150_000)
    s = store.create("upload", sample.QUARTER, "uid-1")
    masked = premask_all(sample.build_files())
    _add_masked(s, "gl", *masked["gl"])
    with pytest.raises(pipeline.StepError, match="in total"):
        _add_masked(s, "bank", *masked["bank"])


def test_sample_ledger_is_locked_after_scrubbing():
    s = store.create("sample", sample.QUARTER, None)
    pipeline.load_sample(s)
    pipeline.apply_scrub(s, [])
    with pytest.raises(pipeline.StepError, match="locked"):
        pipeline.add_file(s, "gl", *sample.build_files()["gl"])


# --- API -------------------------------------------------------------------------------------

@pytest.fixture
def client():
    yield TestClient(app)
    app.dependency_overrides.pop(get_optional_current_user, None)


def test_api_sample_flow_without_sign_in(client, monkeypatch):
    monkeypatch.setattr(settings, "AUTH_OPTIONAL", False)
    r = client.post("/api/sandbox/sessions", json={"source": "sample"})
    assert r.status_code == 200, r.text
    sid = r.json()["id"]
    assert client.post(f"/api/sandbox/sessions/{sid}/scrub", json={"sensitive": []}).status_code == 200
    ctx = r.json()["context"]
    assert client.put(f"/api/sandbox/sessions/{sid}/context", json={"answers": ctx}).status_code == 200
    st = client.post(f"/api/sandbox/sessions/{sid}/run").json()
    assert st["summary"]["issues_found"] == 4
    f = st["results"]["exceptions"][0]
    t = client.post(f"/api/sandbox/sessions/{sid}/transactions",
                    json={"txn_ids": f["txn_ids"], "bank_ids": f["bank_ids"]}).json()
    assert t["lines"] or t["bank"]
    up = client.post(f"/api/sandbox/sessions/{sid}/files/gl", files={"file": ("x.csv", b"a,b\n1,2\n")})
    assert up.status_code == 403


def test_api_upload_needs_sign_in(client, monkeypatch):
    monkeypatch.setattr(settings, "AUTH_OPTIONAL", False)
    assert client.post("/api/sandbox/sessions", json={"source": "upload"}).status_code == 401


def test_api_upload_session_belongs_to_its_owner(client, monkeypatch):
    from app.core.auth import AuthenticatedUser
    monkeypatch.setattr(settings, "AUTH_OPTIONAL", False)
    app.dependency_overrides[get_optional_current_user] = lambda: AuthenticatedUser(uid="owner")
    sid = client.post("/api/sandbox/sessions", json={"source": "upload"}).json()["id"]
    app.dependency_overrides[get_optional_current_user] = lambda: AuthenticatedUser(uid="someone-else")
    assert client.get(f"/api/sandbox/sessions/{sid}").status_code == 410


def test_api_unknown_or_ended_session_is_410(client):
    r = client.get("/api/sandbox/sessions/does-not-exist")
    assert r.status_code == 410 and r.json()["detail"]["code"] == "session_expired"
    sid = client.post("/api/sandbox/sessions", json={"source": "sample"}).json()["id"]
    assert client.delete(f"/api/sandbox/sessions/{sid}").status_code == 200
    assert client.get(f"/api/sandbox/sessions/{sid}").status_code == 410


def test_idle_session_expires(monkeypatch):
    s = store.create("sample", sample.QUARTER, None)
    s.last_used -= store.IDLE_SECONDS + 1
    with pytest.raises(store.SessionExpired):
        store.get(s.id)


def test_missing_column_error_lists_the_headings_found():
    from app.close.uploads import UploadError
    from app.sandbox import ingest
    with pytest.raises(UploadError) as e:
        ingest.read_gl(b"Posted,Ledger,Value\n01/10/2026,Sales,100\n", "gl.csv", "2026-Q4")
    assert "Column headings found: Posted, Ledger, Value." in str(e.value)


def test_amounts_with_currency_prefixes_are_read():
    from app.close.uploads import parse_money
    assert parse_money("A$1,234.50") == 1234.5
    assert parse_money("-A$5") == -5.0
    assert parse_money("AUD 7.50") == 7.5
    assert parse_money("cash") is None

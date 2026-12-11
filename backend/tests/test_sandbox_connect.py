"""A quarter's ledger pulled from a connected system (QuickBooks, NetSuite, ...)
gives the same review as the same ledger uploaded as a file, is masked on the
server before anything is stored, and only the owner's organisation can pull it."""
import json

import pytest
from fastapi.testclient import TestClient

from app.core.auth import AuthenticatedUser, get_current_user, get_optional_current_user
from app.db import models
from app.main import app
from app.sandbox import connect, ingest, pipeline, sample, store
from tests.premask import mask_file, premask_all

QB_TYPES = {"income": "Income", "other_income": "Other Income", "cogs": "Cost of Goods Sold",
            "expense": "Expense", "other_expense": "Other Expense", "bank": "Bank", "asset": "Other Current Asset",
            "receivable": "Accounts Receivable", "payable": "Accounts Payable",
            "liability": "Other Current Liability", "equity": "Equity"}


class FakeLedger:
    """The sample company's ledger served through the LedgerSource interface,
    the way QuickBooks' GeneralLedger report and chart of accounts arrive."""

    def __init__(self):
        name, content = sample.build_files()["gl"]
        gl, _, _ = ingest.read_gl(content, name, sample.QUARTER)
        self.lines = gl["lines"]
        self.calls = []

    def ledger_gl_detail(self, start, end):
        self.calls.append((start, end))
        return [{"entity": l["entity"], "account_id": l["account_code"], "account_name": l["account_name"],
                 "txn_date": l["date"], "txn_type": l["txn_type"], "txn_id": l["doc"], "doc_number": l["doc"],
                 "counterparty": l["counterparty"], "memo": l["memo"], "split_account": None,
                 "amount": l["amount"], "currency": "AUD"} for l in self.lines]

    def read_table(self, table):
        assert table == "accounts"
        seen = {}
        for l in self.lines:
            seen[l["account_code"]] = {"id": l["account_code"], "number": l["account_code"],
                                       "name": l["account_name"], "account_type": QB_TYPES[l["account_type"]]}
        return list(seen.values())


@pytest.fixture(autouse=True)
def _fresh_store():
    store.clear()
    yield
    store.clear()


def test_pulled_ledger_maps_to_the_uploaded_shape():
    fake = FakeLedger()
    gl, issues, preview = connect.pull_gl(fake, sample.QUARTER, "QuickBooks (Test)")
    assert fake.calls == [(ingest.quarter_bounds(sample.QUARTER)[0], ingest.quarter_bounds(sample.QUARTER)[1])]
    assert [(l["txn_id"], l["account_type"], l["section"], l["amount"]) for l in gl["lines"]] == \
           [(l["txn_id"], l["account_type"], l["section"], l["amount"]) for l in fake.lines]
    assert preview["pulled_from"] == "QuickBooks (Test)" and issues == []


def test_pulled_review_matches_the_uploaded_review_and_holds_no_names():
    fake = FakeLedger()
    gl, issues, preview = connect.pull_gl(fake, sample.QUARTER, "QuickBooks (Test)")
    s = store.create("connection", sample.QUARTER, "uid-1")
    mapping = pipeline.add_pulled_gl(s, gl, issues, preview, "QuickBooks (Test)")
    assert s.masked_in == "server" and s.raw == {}
    blob = json.dumps([s.data, s.files, s.audit], default=str)
    for real in mapping:
        if len(real) >= 6:
            assert real not in blob, real
    files = sample.build_files()
    for kind in ("bank", "budget", "reported"):
        name, content = files[kind]
        data, fields = mask_file(kind, name, content, mapping)
        pipeline.add_file(s, kind, name.rsplit(".", 1)[0] + ".csv", data, premasked=True,
                          mask_counts=fields["mask_counts"])
    pulled = pipeline.run(s)

    u = store.create("upload", sample.QUARTER, "uid-1")
    for kind, (name, content, fields) in premask_all(files).items():
        pipeline.add_file(u, kind, name, content, premasked=True)
    uploaded = pipeline.run(u)
    key = lambda r: sorted((f["letter"], f["entity"], f["month"], f["amount"]) for f in r["exceptions"])
    assert key(pulled) == key(uploaded)
    assert pulled["tieout_counts"] == uploaded["tieout_counts"]
    entry = next(e for e in s.audit if e["action"].startswith("Pulled general ledger"))
    assert entry["data"]["masked_in"] == "server"


def test_one_entity_ledger_lines_up_with_files_that_have_no_entity_column():
    """A QuickBooks pull names its one entity after the company; reported figures
    without an Entity column must still be compared against it."""
    class OneEntity(FakeLedger):
        def __init__(self):
            super().__init__()
            self.lines = [dict(l, entity="Acme Trading") for l in self.lines if l["entity"] == "Wholesale"]
    gl, issues, preview = connect.pull_gl(OneEntity(), sample.QUARTER, "QuickBooks (Test)")
    s = store.create("connection", sample.QUARTER, "uid-1")
    pipeline.add_pulled_gl(s, gl, issues, preview, "QuickBooks (Test)")
    _, _, months = ingest.quarter_bounds(sample.QUARTER)
    rows = "Month,Revenue,Net profit\n" + "".join(f"{m},1000,100\n" for m in months)
    pipeline.add_file(s, "reported", "reported.csv", rows.encode(), premasked=True)
    res = pipeline.run(s)
    assert res["tieout_counts"]["compared"] > 0
    assert {t["entity"] for t in res["tieout"] if t["status"] != "not_reported"} == {"Acme Trading"}


def test_pull_error_is_reported_plainly():
    class Broken(FakeLedger):
        def ledger_gl_detail(self, start, end):
            raise RuntimeError("token expired")
    with pytest.raises(connect.PullError, match="token expired"):
        connect.pull_gl(Broken(), sample.QUARTER, "QuickBooks (Test)")


def test_quarter_with_no_lines_is_refused():
    with pytest.raises(connect.PullError, match="no ledger lines"):
        connect.pull_gl(FakeLedger(), "2025-Q1", "QuickBooks (Test)")


# --- API ------------------------------------------------------------------------------------

@pytest.fixture
def api(db_session, make_org_owner, monkeypatch):
    owner = make_org_owner()
    other = make_org_owner()
    mine = models.DataSource(org_id=owner.org_id, name="Books", kind="quickbooks", config_json={})
    theirs = models.DataSource(org_id=other.org_id, name="Their books", kind="quickbooks", config_json={})
    db_session.add_all([mine, theirs])
    db_session.commit()
    import app.connectors.factory as factory
    monkeypatch.setattr(factory, "get_connector", lambda ds: FakeLedger())
    app.dependency_overrides[get_current_user] = lambda: owner
    app.dependency_overrides[get_optional_current_user] = lambda: AuthenticatedUser(uid=owner.firebase_uid)
    yield TestClient(app), mine, theirs
    app.dependency_overrides.pop(get_current_user, None)
    app.dependency_overrides.pop(get_optional_current_user, None)


def test_api_lists_and_pulls_the_orgs_own_ledger(api):
    client, mine, theirs = api
    listed = client.get("/api/sandbox/ledgers").json()
    assert [l["id"] for l in listed] == [mine.id] and listed[0]["kind_name"] == "QuickBooks"
    r = client.post("/api/sandbox/sessions/from-ledger", json={"data_source_id": mine.id})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["source"] == "connection" and body["masked_in"] == "server"
    assert body["names"] and all(v.split(" ")[0] in ("Customer", "Supplier", "Party") for v in body["names"].values())
    sid = body["id"]
    again = client.get(f"/api/sandbox/sessions/{sid}").json()
    assert "names" not in again  # sent once, not kept
    assert client.post(f"/api/sandbox/sessions/{sid}/files/gl", files={"file": ("x.csv", b"a,b\n")},
                       data={"premasked": "true"}).status_code == 400


def test_api_refuses_another_orgs_ledger(api):
    client, _, theirs = api
    r = client.post("/api/sandbox/sessions/from-ledger", json={"data_source_id": theirs.id})
    assert r.status_code == 404
    assert store._sessions == {}

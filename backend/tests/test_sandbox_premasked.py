"""Files on the user's own data are masked in the browser before upload. The
server refuses anything that isn't, never falls back to masking names
itself, and never holds unmasked rows."""
import csv
import io
import json

import pytest
from fastapi.testclient import TestClient

from app.core.auth import AuthenticatedUser, get_optional_current_user
from app.main import app
from app.sandbox import pipeline, sample, scrub, store
from tests.premask import mapping_for, premask_all

REAL_NAMES = ["Eastgate Property Trust", "Ridgeline Outfitters", "Pallet Republic", "Sarah Nguyen"]


@pytest.fixture(autouse=True)
def _fresh_store():
    store.clear()
    yield
    store.clear()


@pytest.fixture
def client():
    app.dependency_overrides[get_optional_current_user] = lambda: AuthenticatedUser(uid="uid-1", email="a@b.c")
    yield TestClient(app)
    app.dependency_overrides.pop(get_optional_current_user, None)


def _session(client):
    r = client.post("/api/sandbox/sessions", json={"source": "upload"})
    assert r.status_code == 200, r.text
    return r.json()["id"]


def _post(client, sid, kind, name, content, fields=None, append=False):
    data = {}
    if fields:
        data = {"premasked": "true", "original_sha256": fields["original_sha256"],
                "mask_counts": json.dumps(fields["mask_counts"])}
    if append:
        data["append"] = "true"
    return client.post(f"/api/sandbox/sessions/{sid}/files/{kind}", files={"file": (name, content)}, data=data)


def test_unmasked_upload_is_refused_with_422_and_nothing_kept(client):
    sid = _session(client)
    name, content = sample.build_files()["gl"]
    r = _post(client, sid, "gl", name, content)
    assert r.status_code == 422 and r.json()["detail"]["code"] == "masking_required"
    s = store.get(sid)
    assert s.raw == {} and s.data == {} and s.files == {}


def test_file_claiming_to_be_masked_but_holding_real_names_is_refused(client):
    sid = _session(client)
    name, content = sample.build_files()["gl"]
    r = _post(client, sid, "gl", name, content, fields={"original_sha256": "x", "mask_counts": {}})
    assert r.status_code == 422
    assert "aren't masked" in r.json()["detail"]["message"]
    assert "Eastgate" not in r.text  # the refusal doesn't echo names back
    s = store.get(sid)
    assert s.raw == {} and s.data == {}


def test_masked_upload_holds_no_real_names_and_never_raw(client):
    sid = _session(client)
    for kind, (name, content, fields) in premask_all(sample.build_files()).items():
        r = _post(client, sid, kind, name, content, fields)
        assert r.status_code == 200, r.text
    s = store.get(sid)
    assert s.raw == {}
    assert s.masked_in == "browser"
    blob = json.dumps([s.data, s.files, s.audit, s.scrub_report], default=str)
    for n in REAL_NAMES:
        assert n not in blob, n
    up = [e for e in s.audit if e["action"].startswith("Read masked")]
    assert len(up) == 4 and all(e["data"]["masked_in"] == "browser" for e in up)
    assert all(e["data"]["original_sha256"] for e in up)
    # Runs straight away: there is no server-side name masking step to wait for.
    r = client.post(f"/api/sandbox/sessions/{sid}/run")
    assert r.status_code == 200, r.text
    assert r.json()["results"]["exception_counts"]["issues"] == 4


def test_masked_upload_finds_the_same_errors_as_the_server_masked_sample():
    s = store.create("sample", sample.QUARTER, None)
    pipeline.load_sample(s)
    pipeline.apply_scrub(s, [])
    pipeline.run(s)
    u = store.create("upload", sample.QUARTER, "uid-1")
    for kind, (name, content, fields) in premask_all(sample.build_files()).items():
        pipeline.add_file(u, kind, name, content, premasked=True, mask_counts=fields["mask_counts"])
    pipeline.run(u)
    key = lambda r: sorted((f["letter"], f["entity"], f["month"], f["amount"]) for f in r["exceptions"])
    assert key(s.results) == key(u.results)
    assert s.results["tieout_counts"] == u.results["tieout_counts"]


def test_browser_and_server_give_names_the_same_tokens():
    """The browser's mapping (mirrored by tests/premask.py) numbers names as
    scrub.build_pseudonyms does, so either path labels a supplier the same."""
    name, content = sample.build_files()["gl"]
    browser = mapping_for(name, content)
    s = store.create("sample", sample.QUARTER, None)
    pipeline.load_sample(s)
    assert browser == scrub.build_pseudonyms(s.raw["gl"]["lines"])


def test_masking_rules_are_served_and_compile(client):
    r = client.get("/api/sandbox/masking-rules")
    assert r.status_code == 200
    body = r.json()
    assert body["columns"]["gl"]["columns"]["counterparty"]["patterns"]
    assert {p["label"] for p in body["patterns"]} >= {"emails", "phone numbers", "ABN/TFN"}
    assert "payroll" in body["generic"]


def test_several_ledger_files_combine_with_unique_ids():
    files = sample.build_files()
    name, content = files["gl"]
    rows = list(csv.reader(io.StringIO(content.decode())))
    ent = rows[0].index("Entity")

    def part(e):
        out = io.StringIO()
        csv.writer(out).writerows([rows[0]] + [r for r in rows[1:] if r[ent] == e])
        return out.getvalue().encode()

    masked = premask_all({"gl": (name, content), "reported": files["reported"]})
    mapping = mapping_for(name, content)
    from tests.premask import mask_file
    s = store.create("upload", sample.QUARTER, "uid-1")
    first = True
    for e in ("Wholesale", "Retail", "Logistics"):
        data, fields = mask_file("gl", f"{e}.csv", part(e), mapping)
        pipeline.add_file(s, "gl", f"{e}.csv", data, premasked=True, mask_counts=fields["mask_counts"],
                          append=not first)
        first = False
    pipeline.add_file(s, "reported", *masked["reported"][:2], premasked=True)
    lines = s.data["gl"]["lines"]
    assert len({l["line_id"] for l in lines}) == len(lines)
    assert len(s.files["gl"]["parts"]) == 3
    split = pipeline.run(s)

    one = store.create("upload", sample.QUARTER, "uid-1")
    pipeline.add_file(one, "gl", *masked["gl"][:2], premasked=True)
    pipeline.add_file(one, "reported", *masked["reported"][:2], premasked=True)
    whole = pipeline.run(one)
    assert split["tieout_counts"] == whole["tieout_counts"]
    assert [r["calculated"] for r in split["tieout"]] == [r["calculated"] for r in whole["tieout"]]


def test_same_file_twice_is_refused():
    masked = premask_all(sample.build_files())
    s = store.create("upload", sample.QUARTER, "uid-1")
    pipeline.add_file(s, "gl", *masked["gl"][:2], premasked=True)
    with pytest.raises(pipeline.StepError, match="already"):
        pipeline.add_file(s, "gl", *masked["gl"][:2], premasked=True, append=True)


def test_files_without_entity_column_take_their_file_name_as_entity():
    files = sample.build_files()
    name, content = files["gl"]
    rows = list(csv.reader(io.StringIO(content.decode())))
    ent = rows[0].index("Entity")
    keep = [i for i in range(len(rows[0])) if i != ent]
    mapping = mapping_for(name, content)
    from tests.premask import mask_file
    s = store.create("upload", sample.QUARTER, "uid-1")
    for i, e in enumerate(("Retail", "Logistics")):
        out = io.StringIO()
        csv.writer(out).writerows([[r[k] for k in keep] for r in [rows[0]] + [r for r in rows[1:] if r[ent] == e]])
        data, _ = mask_file("gl", f"{e}.csv", out.getvalue().encode(), mapping)
        pipeline.add_file(s, "gl", f"{e}.csv", data, premasked=True, append=i > 0)
    assert s.data["gl"]["entities"] == ["Logistics", "Retail"]
    assert all(l["txn_id"].startswith(l["entity"] + "|") for l in s.data["gl"]["lines"])

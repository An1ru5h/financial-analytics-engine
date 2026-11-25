"""Workbench: identify files, quality checks, joins that report unmatched
rows and reconcile totals, exports, and recipes that catch input changes."""
import io

import pandas as pd
import pytest

from app.workbench import combine, profile

GL_JULY = """date,account,cost_centre,description,debit,credit
2026-07-03,6100,CC10,Rent July,12000,0
2026-07-05,6200,CC20,Contractor fees,8000,0
2026-07-05,6200,CC20,Contractor fees,8000,0
2026-07-28,6300,CC99,Conference sponsorship,5000,0
2026-07-31,2000,CC10,AP control,0,33000
"""

COA = """account,fs_line
6100,Occupancy
6200,Contractors
6300,Marketing
2000,Accounts payable
9999,Suspense
"""

REGIONS = """cost_centre,region
CC10,North
CC20,South
"""


def _csv(name, text):
    return ("files", (name, io.BytesIO(text.encode()), "text/csv"))


@pytest.fixture
def client_and_user(make_org_owner, authed_client):
    user = make_org_owner()
    return authed_client(user), user


def _upload(client, *files):
    r = client.post("/api/workbench/upload", files=[_csv(n, t) for n, t in files])
    assert r.status_code == 200, r.text
    return {f["filename"]: f for f in r.json()["files"]}


# ------------------------------------------------------------- profile

def test_identifies_gl_and_flags_duplicates_and_imbalance():
    df = pd.read_csv(io.StringIO(GL_JULY))
    p = profile.profile(df)
    assert p["identity"]["kind"] == "GL detail"
    checks = {f["check"]: f for f in p["quality"]}
    assert checks["Duplicate rows"]["status"] == "warn"
    assert checks["Duplicate rows"]["rows"] == [3, 4]  # spreadsheet row numbers
    # 12000 + 8000 + 8000 + 5000 = 33000 debits vs 33000 credits: ties
    tie = checks["Debits equal credits"]
    assert tie["status"] == "ok" and tie["difference"] == 0


def test_debits_not_equal_credits_fails():
    df = pd.read_csv(io.StringIO(GL_JULY.replace(",0,33000", ",0,32000")))
    tie = {f["check"]: f for f in profile.quality(df)}["Debits equal credits"]
    assert tie["status"] == "fail" and tie["difference"] == 1000.0


def test_short_hints_do_not_match_inside_words():
    df = pd.DataFrame({"description": ["a"], "address": ["b"], "amount": [1.0]})
    assert profile._find(df, "cr") is None and profile._find(df, "dr") is None


def test_flags_subtotals_currencies_missing_months_and_text_numbers():
    df = pd.DataFrame({
        "date": pd.to_datetime(["2026-01-15", "2026-03-15", "2026-03-31"]),
        "account": ["4000", "4000", "Total revenue"],
        "currency": ["AUD", "USD", "AUD"],
        "amount_text": ["1,200", "(300)", "900"],
    })
    checks = {f["check"]: f for f in profile.quality(df)}
    assert checks["Subtotal rows"]["rows"] == [4]
    assert checks["Currencies"]["status"] == "warn"
    assert checks["Missing periods"]["missing"] == ["2026-02"]
    assert checks["Numbers stored as text"]["column"] == "amount_text"


def test_mapping_table_identified():
    assert profile.identify(pd.read_csv(io.StringIO(COA)))["kind"] == "Mapping table"


# ------------------------------------------------------------- combine

def _gl():
    return pd.read_csv(io.StringIO(GL_JULY))


def test_left_join_keeps_unmatched_and_reports_both_sides():
    spec = combine.CombineSpec(
        sources=[{"alias": "gl"}, {"alias": "coa"}],
        joins=[{"right": "coa", "left_on": ["account"], "right_on": ["account"]}],
    )
    coa = pd.read_csv(io.StringIO(COA)).iloc[:3]  # 2000 missing from mapping
    res = combine.run(spec, {"gl": _gl(), "coa": coa})
    j = res["joins"][0]
    assert j["unmatched_primary_rows"] == 1  # the AP control line
    assert j["unmatched_primary_keys"] == [{"account": "2000"}]
    assert len(res["frame"]) == 5  # nothing dropped
    assert res["status"] == "warn"
    assert all(r["status"] == "ok" for r in res["reconciliation"])


def test_outer_join_keeps_other_side_rows_with_their_key():
    spec = combine.CombineSpec(
        sources=[{"alias": "gl"}, {"alias": "coa"}],
        joins=[{"right": "coa", "left_on": ["account"], "right_on": ["account"], "how": "outer"}],
    )
    res = combine.run(spec, {"gl": _gl(), "coa": pd.read_csv(io.StringIO(COA))})
    assert res["joins"][0]["unmatched_other_rows"] == 1
    suspense = res["frame"][res["frame"]["fs_line"] == "Suspense"]
    assert str(suspense["account"].iloc[0]) == "9999"


def test_join_fan_out_fails_reconciliation():
    dup_map = pd.DataFrame({"account": [6100, 6100], "fs_line": ["Occupancy", "Rent"]})
    spec = combine.CombineSpec(
        sources=[{"alias": "gl"}, {"alias": "map"}],
        joins=[{"right": "map", "left_on": ["account"], "right_on": ["account"]}],
    )
    res = combine.run(spec, {"gl": _gl(), "map": dup_map})
    debit = next(r for r in res["reconciliation"] if r["column"] == "debit")
    assert debit["status"] == "fail" and debit["difference"] == 12000.0
    assert res["status"] == "fail"
    assert res["joins"][0]["duplicate_keys_on_other_side"] == 1


def test_group_by_keeps_blank_keys_and_ties_to_detail():
    spec = combine.CombineSpec(
        sources=[{"alias": "gl"}, {"alias": "reg"}],
        joins=[{"right": "reg", "left_on": ["cost_centre"], "right_on": ["cost_centre"]}],
        filters=[{"column": "account", "op": "ne", "value": 2000}],
        group_by=["region"],
        aggregates=[{"column": "debit", "agg": "sum", "as_name": "spend"}],
    )
    res = combine.run(spec, {"gl": _gl(), "reg": pd.read_csv(io.StringIO(REGIONS))})
    out = res["frame"]
    assert out["spend"].sum() == 33000
    assert out["region"].isna().sum() == 1  # CC99 has no region: kept as its own line
    assert out.loc[out["region"].isna(), "spend"].iloc[0] == 5000
    assert all(r["status"] == "ok" for r in res["reconciliation"])
    assert any("Filtered account ne" in line for line in res["log"])


def test_suggest_joins_ranks_matching_key_first():
    sug = combine.suggest_joins(_gl(), pd.read_csv(io.StringIO(COA)), ["account", "cost_centre"], ["account"])
    assert sug[0]["left_on"] == "account" and sug[0]["primary_values_matched_pct"] == 100.0


# ------------------------------------------------------------- API

def test_upload_preview_export_and_recipe_rerun(client_and_user):
    client, _ = client_and_user
    up = _upload(client, ("GL July.csv", GL_JULY), ("Regions.csv", REGIONS))
    gl = up["GL July.csv"]
    assert gl["profile"]["identity"]["kind"] == "GL detail"

    spec = {
        "sources": [{"alias": "gl", "dataset_id": gl["dataset_id"], "label": "GL"},
                    {"alias": "reg", "dataset_id": up["Regions.csv"]["dataset_id"], "label": "Regions"}],
        "joins": [{"right": "reg", "left_on": ["cost_centre"], "right_on": ["cost_centre"]}],
        "group_by": ["region"],
        "aggregates": [{"column": "debit", "agg": "sum", "as_name": "spend"}],
    }
    prev = client.post("/api/workbench/preview", json={"spec": spec})
    assert prev.status_code == 200, prev.text
    assert prev.json()["joins"][0]["unmatched_primary_rows"] == 1

    xl = client.post("/api/workbench/export", json={"spec": spec, "format": "xlsx", "filename": "Spend by region"})
    assert xl.status_code == 200
    sheets = pd.read_excel(io.BytesIO(xl.content), sheet_name=None)
    assert list(sheets) == ["Output", "Mapping log", "Reconciliation", "Join report"]

    saved = client.post("/api/workbench/recipes", json={"name": "Spend by region", "spec": spec})
    assert saved.status_code == 200, saved.text
    rid = saved.json()["id"]
    assert [r["id"] for r in client.get("/api/workflows").json()] == [rid]

    # August: same structure -> runs straight away
    aug = _upload(client, ("GL Aug.csv", GL_JULY.replace("2026-07", "2026-08")))
    inputs = {"gl": aug["GL Aug.csv"]["dataset_id"], "reg": up["Regions.csv"]["dataset_id"]}
    run = client.post(f"/api/workbench/recipes/{rid}/run", json={"inputs": inputs, "period_label": "2026-08"})
    assert run.status_code == 200, run.text
    assert run.json()["run_status"] == "succeeded"

    # The July dataset still holds July data (uploads no longer overwrite each other)
    jul = client.get(f"/api/workbench/datasets/{gl['dataset_id']}/profile").json()
    months = next(f for f in jul["profile"]["quality"] if f["check"] == "Missing periods")
    assert months["period_start"] == "2026-07"

    # September: a new column -> needs confirmation first
    sep_df = pd.read_csv(io.StringIO(GL_JULY.replace("2026-07", "2026-09")))
    sep_df["memo"] = "x"
    sep = _upload(client, ("GL Sep.csv", sep_df.to_csv(index=False)))
    inputs["gl"] = sep["GL Sep.csv"]["dataset_id"]
    blocked = client.post(f"/api/workbench/recipes/{rid}/run", json={"inputs": inputs})
    assert blocked.status_code == 409
    detail = blocked.json()["detail"]
    assert any(c["change"] == "column added" and c["column"] == "memo" for c in detail["changes"])
    ok = client.post(f"/api/workbench/recipes/{rid}/run",
                     json={"inputs": inputs, "confirmed_changes": detail["changes_hash"]})
    assert ok.status_code == 200, ok.text

    # October: the join key column is gone -> blocked outright
    oct_text = GL_JULY.replace("cost_centre", "cc_code")
    octo = _upload(client, ("GL Oct.csv", oct_text))
    inputs["gl"] = octo["GL Oct.csv"]["dataset_id"]
    gone = client.post(f"/api/workbench/recipes/{rid}/run", json={"inputs": inputs})
    assert gone.status_code == 422
    assert any(c["severity"] == "blocking" and c["column"] == "cost_centre"
               for c in gone.json()["detail"]["changes"])

    detail = client.get(f"/api/workbench/recipes/{rid}").json()
    assert [r["status"] for r in detail["runs"]] == ["succeeded", "succeeded"]


def test_recipes_and_datasets_are_org_scoped(make_org_owner, authed_client):
    a = make_org_owner()
    client_a = authed_client(a)
    up = _upload(client_a, ("GL.csv", GL_JULY))
    ds = up["GL.csv"]["dataset_id"]
    spec = {"sources": [{"alias": "gl", "dataset_id": ds}]}
    rid = client_a.post("/api/workbench/recipes", json={"name": "A only", "spec": spec}).json()["id"]

    b = make_org_owner()
    client_b = authed_client(b)
    assert client_b.get(f"/api/workbench/datasets/{ds}/profile").status_code == 404
    assert client_b.get(f"/api/workbench/recipes/{rid}").status_code == 404
    assert client_b.post("/api/workbench/preview", json={"spec": spec}).status_code == 404

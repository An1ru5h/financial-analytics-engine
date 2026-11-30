"""Gate 3: a close run reports what it actually did, while it does it.

The rule being enforced here is the one in app/close/engine.py's CloseProgress
docstring, and it is the same rule app/engine/events.py states for chat: a
phase is recorded only once its work has happened, its detail carries only
figures that work produced, and a phase that was never reached is **absent**
rather than pending. A greyed-out "Explain" row on a run that died in Collect
would be inventing progress, which is the failure these tests exist to catch.
"""
import pytest

from app.close import engine, jobs
from app.close import explain as X
from app.db import models

from tests.test_close import ACCOUNTS, FakeLedger, GL_OCT, GL_SEP, PNL, good_llm  # noqa: F401


class RecordingLedger(FakeLedger):
    """A ledger that remembers the order it was read in."""

    def __init__(self):
        super().__init__()
        self.calls = []

    def read_table(self, table, columns=None, limit=None):
        self.calls.append("accounts")
        return super().read_table(table, columns, limit)

    def ledger_trial_balance(self, start, end):
        self.calls.append("tb" if start.month == 10 else "tb_prior")
        return super().ledger_trial_balance(start, end)

    def ledger_pnl_by_month(self, start, end):
        self.calls.append("pnl")
        return super().ledger_pnl_by_month(start, end)

    def ledger_gl_detail(self, start, end):
        self.calls.append("gl" if start.month == 10 else "gl_prior")
        return super().ledger_gl_detail(start, end)

    def reported_net_income(self):
        self.calls.append("reported")
        return super().reported_net_income()


@pytest.fixture
def progress_period(db_session, make_org_owner, monkeypatch):
    """An org with a period ready to run, and the recording ledger behind it."""
    user = make_org_owner()
    src = models.DataSource(org_id=user.org_id, name="QuickBooks Online", kind="quickbooks",
                            status="connected", config_json={"realm_id": "1"})
    db_session.add(src)
    db_session.commit()
    period = models.ClosePeriod(org_id=user.org_id, data_source_id=src.id, month="2026-10",
                                status="open", materiality_abs=500.0, materiality_pct=0.1)
    db_session.add(period)
    db_session.commit()
    db_session.refresh(period)
    ledger = RecordingLedger()
    monkeypatch.setattr(engine, "_ledger_connector", lambda s: ledger)
    monkeypatch.setattr(X, "default_llm", good_llm)
    return db_session, period, user, ledger


def _phases(run):
    return [p["phase"] for p in (run.progress_json or [])]


def _detail(run, phase):
    return next(p for p in run.progress_json if p["phase"] == phase)["detail"]


def _status(run, phase):
    return next(p for p in run.progress_json if p["phase"] == phase)["status"]


# --- the order, and that it is the order the workspace promises --------------

def test_phases_are_reported_in_the_advertised_order(progress_period):
    db, period, user, _ = progress_period
    run = engine.run_close(db, period, user)
    assert run.status == "succeeded", run.error
    assert _phases(run) == ["collect", "match", "prove", "explain", "approve"]
    # The same list the workspace shows before a run, so the promise and the
    # reality cannot drift apart.
    assert list(engine.CLOSE_PHASES) == _phases(run)


def test_every_collect_step_carries_the_row_count_the_ledger_returned(progress_period):
    db, period, user, ledger = progress_period
    run = engine.run_close(db, period, user)

    steps = _detail(run, "collect")["steps"]
    # Reported in the order the reads happened, not a tidied-up order. This
    # ledger has no derived_checks, so there is no call to record for that one;
    # it is still reported, with the nothing it returned.
    assert [s["key"] for s in steps] == ledger.calls + ["derived"]
    assert steps[-1] == {"key": "derived", "label": "Balances this source derives", "rows": 0}
    by_key = {s["key"]: s["rows"] for s in steps}
    assert set(by_key) == {"pnl", "accounts", "tb", "tb_prior", "reported", "gl", "gl_prior", "derived"}

    # Each count is len() of exactly what the fake handed back -- nothing here
    # is estimated, and nothing is a placeholder.
    assert by_key["accounts"] == len(ACCOUNTS)
    assert by_key["pnl"] == len(PNL)
    assert by_key["gl"] == len(GL_OCT)
    assert by_key["gl_prior"] == len(GL_SEP)
    from datetime import date

    from tests.test_close import _tb
    assert by_key["tb"] == len(_tb(12200.0, 12200.0))
    assert by_key["tb_prior"] == len(ledger.ledger_trial_balance(date(2026, 9, 1), date(2026, 9, 30)))
    # Net income is a figure, not a set of rows, so no count is claimed for it.
    assert by_key["reported"] is None


def test_detail_figures_come_from_the_work_that_produced_them(progress_period):
    db, period, user, _ = progress_period
    run = engine.run_close(db, period, user)

    results = run.results_json
    prove = _detail(run, "prove")
    assert prove["checks"] == len(results["tie_outs"])
    assert prove["passed"] == len([c for c in results["tie_outs"] if c["status"] == "pass"])
    assert prove["failed"] == len([c for c in results["tie_outs"] if c["status"] == "fail"])

    match = _detail(run, "match")
    bank = results["bank"]
    assert match["bank_account"] == bank["account_name"]
    assert match["matched"] == len(bank["matched"])
    assert match["unmatched_ledger"] == len(bank["unmatched_ledger"])
    assert match["unmatched_bank"] == len(bank["unmatched_bank"])
    assert match["reconciled"] is bank["reconciled"]

    lines = db.query(models.CloseVarianceLine).filter_by(run_id=run.id).all()
    explain = _detail(run, "explain")
    assert explain["variances"] == len(lines)
    assert explain["material"] == len([v for v in lines if v.material])
    assert explain["explained_by_model"] == len([v for v in lines if v.explained_by == "ai"])


def test_approve_reports_what_it_left_for_a_person(progress_period):
    db, period, user, _ = progress_period
    run = engine.run_close(db, period, user)

    # Approve is nobody's code step, so it is never "done" -- it is waiting.
    assert _status(run, "approve") == "awaiting_review"
    d = _detail(run, "approve")
    exceptions = db.query(models.CloseException).filter_by(run_id=run.id).all()
    lines = db.query(models.CloseVarianceLine).filter_by(run_id=run.id).all()
    assert d["open_exceptions"] == len([e for e in exceptions if e.status == "open"])
    assert d["open_material_exceptions"] == len([e for e in exceptions
                                                 if e.status == "open" and e.material])
    assert d["unapproved_material_variances"] == len([v for v in lines
                                                      if v.material and v.status != "approved"])


# --- failure: absent, not pending -------------------------------------------

def test_a_run_that_dies_in_collect_leaves_later_phases_absent(progress_period, monkeypatch):
    db, period, user, _ = progress_period

    class Broken(FakeLedger):
        def ledger_gl_detail(self, start, end):
            raise RuntimeError("QuickBooks API error (401): token expired")

    monkeypatch.setattr(engine, "_ledger_connector", lambda s: Broken())
    run = engine.run_close(db, period, user)

    assert run.status == "failed" and "token expired" in run.error
    # The one phase that ran is reported as failed. The four that never
    # started are not in the list at all.
    assert _phases(run) == ["collect"]
    assert _status(run, "collect") == "failed"
    assert "token expired" in _detail(run, "collect")["error"]
    # And the reads that did succeed before the failure kept their real counts.
    assert [s["key"] for s in _detail(run, "collect")["steps"]] == ["pnl", "accounts", "tb", "tb_prior", "reported"]


def test_a_failed_run_is_one_row_flipped_to_failed_not_a_second_row(progress_period, monkeypatch):
    """Progress has to belong to the row the caller is handed back."""
    db, period, user, _ = progress_period

    class Broken(FakeLedger):
        def ledger_gl_detail(self, start, end):
            raise RuntimeError("boom")

    monkeypatch.setattr(engine, "_ledger_connector", lambda s: Broken())
    run = engine.run_close(db, period, user)

    rows = db.query(models.CloseRun).filter_by(period_id=period.id).all()
    assert [r.id for r in rows] == [run.id]
    assert rows[0].status == "failed"
    assert rows[0].progress_json, "the progress recorded during the run must survive the rollback"


# --- the synchronous contract is unchanged ----------------------------------

def test_the_synchronous_endpoint_still_returns_the_period_state(close_client):
    """What /v1 depends on: POST .../run answers with period_state, as before."""
    api, src = close_client
    pid = api.post("/api/close/periods", json={"data_source_id": src.id, "month": "2026-10"}).json()["period"]["id"]
    r = api.post(f"/api/close/periods/{pid}/run")
    assert r.status_code == 200
    body = r.json()
    assert set(body) >= {"period", "run", "steps", "tie_outs", "bank", "exceptions", "variances", "blockers"}
    assert body["run"]["status"] == "succeeded"
    assert [s["id"] for s in body["steps"]] == ["collect", "match", "prove", "explain", "approve"]


# --- the background endpoints -----------------------------------------------

def test_run_async_returns_a_run_to_poll_and_finishes_it(close_client, db_session):
    api, src = close_client
    pid = api.post("/api/close/periods", json={"data_source_id": src.id, "month": "2026-10"}).json()["period"]["id"]

    r = api.post(f"/api/close/periods/{pid}/run-async")
    assert r.status_code == 202
    started = r.json()
    assert started["status"] == "running"
    assert started["phases"] == list(engine.CLOSE_PHASES)
    run_id = started["run_id"]

    state = _await_run(api, run_id)
    assert state["status"] == "succeeded", state["error"]
    assert [p["phase"] for p in state["progress"]] == list(engine.CLOSE_PHASES)

    # One row for the run, not one for the queue and one for the work.
    rows = db_session.query(models.CloseRun).filter_by(period_id=pid).all()
    assert [x.id for x in rows] == [run_id]


def test_a_run_is_only_visible_to_its_own_organisation(close_client, make_org_owner, authed_client):
    api, src = close_client
    pid = api.post("/api/close/periods", json={"data_source_id": src.id, "month": "2026-10"}).json()["period"]["id"]
    run_id = api.post(f"/api/close/periods/{pid}/run-async").json()["run_id"]
    _await_run(api, run_id)

    other = authed_client(make_org_owner())
    assert other.get(f"/api/close/runs/{run_id}").status_code == 404


def test_a_run_left_running_is_reported_abandoned_not_rewritten(close_client, db_session, monkeypatch):
    """A deploy mid-run leaves a row nothing will finish. Say so; don't edit it."""
    from datetime import datetime, timedelta

    api, src = close_client
    pid = api.post("/api/close/periods", json={"data_source_id": src.id, "month": "2026-10"}).json()["period"]["id"]
    period = db_session.get(models.ClosePeriod, pid)
    run = models.CloseRun(org_id=period.org_id, period_id=pid, status="running")
    run.created_at = datetime.utcnow() - timedelta(hours=2)
    db_session.add(run)
    db_session.commit()

    state = api.get(f"/api/close/runs/{run.id}").json()
    assert state["status"] == "abandoned"
    # The row itself still says what it was told.
    db_session.refresh(run)
    assert run.status == "running"


def test_run_async_refuses_an_approved_period(close_client, db_session):
    api, src = close_client
    pid = api.post("/api/close/periods", json={"data_source_id": src.id, "month": "2026-10"}).json()["period"]["id"]
    p = db_session.get(models.ClosePeriod, pid)
    p.status = "approved"
    db_session.commit()
    r = api.post(f"/api/close/periods/{pid}/run-async")
    assert r.status_code == 409
    assert "approved" in r.json()["detail"].lower()


def _await_run(api, run_id, tries=200):
    """Poll exactly the way the browser does, until the run stops running."""
    import time

    for _ in range(tries):
        state = api.get(f"/api/close/runs/{run_id}").json()
        if state["status"] != "running":
            return state
        time.sleep(0.05)
    raise AssertionError(f"run {run_id} never finished: {state}")


# close_client lives in test_close; re-export so the fixtures above resolve.
from tests.test_close import close_client  # noqa: E402,F401


# --- the claim this whole feature rests on ----------------------------------

def test_a_poller_sees_progress_while_the_run_is_still_going(close_client, db_session, monkeypatch):
    """Progress is worth nothing if it is only readable once the run is over.

    The run's own session holds its work in a transaction no other connection
    can read, which is exactly why CloseProgress writes on a session of its
    own. This blocks the ledger mid-collect and asserts a reader really can see
    the finished reads, with their real row counts, before the run ends.
    """
    import threading

    from tests.test_close import GL_OCT

    release_gl = threading.Event()
    reached_gl = threading.Event()

    class SlowLedger(FakeLedger):
        def ledger_gl_detail(self, start, end):
            if start.month == 10:
                reached_gl.set()
                assert release_gl.wait(timeout=20), "test never released the ledger"
            return super().ledger_gl_detail(start, end)

    monkeypatch.setattr(engine, "_ledger_connector", lambda s: SlowLedger())
    api, src = close_client
    pid = api.post("/api/close/periods", json={"data_source_id": src.id, "month": "2026-10"}).json()["period"]["id"]
    run_id = api.post(f"/api/close/periods/{pid}/run-async").json()["run_id"]

    assert reached_gl.wait(timeout=20), "the background run never started"

    # Mid-run, from a different connection, through the real endpoint.
    mid = api.get(f"/api/close/runs/{run_id}").json()
    assert mid["status"] == "running"
    collect = next(p for p in mid["progress"] if p["phase"] == "collect")
    assert collect["status"] == "running"

    steps = {s["key"]: s["rows"] for s in collect["detail"]["steps"]}
    # The reads that finished are visible with real counts; the one that is
    # still blocked has not been reported at all.
    assert steps["pnl"] == len(PNL)
    assert steps["accounts"] == len(ACCOUNTS)
    assert "gl" not in steps, "a read still in flight must not be reported as finished"
    # And no later phase has been invented while collect is unfinished.
    assert [p["phase"] for p in mid["progress"]] == ["collect"]

    release_gl.set()
    final = _await_run(api, run_id)
    assert final["status"] == "succeeded", final["error"]
    done_steps = {s["key"]: s["rows"]
                  for s in next(p for p in final["progress"] if p["phase"] == "collect")["detail"]["steps"]}
    assert done_steps["gl"] == len(GL_OCT)
    assert [p["phase"] for p in final["progress"]] == list(engine.CLOSE_PHASES)

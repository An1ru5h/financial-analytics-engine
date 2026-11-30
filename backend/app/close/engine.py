"""Run a month-end close for one period and persist what it found.

run_close() reads the ledger through the standard ledger contract, pins the
non-ledger inputs (bank statement, budget) on the period, computes the
tie-outs, bank reconciliation and variances in code, gets an explanation for
each material variance, and saves it all as a CloseRun with its exceptions
and variance lines. Re-running a period carries earlier review decisions
forward: an exception's status and note by its key, and a line's comment
always, its approval only if its numbers haven't changed.
"""
from __future__ import annotations

import hashlib
import json
import logging
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
from typing import Dict, List, Optional, Tuple

from sqlalchemy.orm import Session

from app.close import checks as C
from app.close import explain as X
from app.close.inputs import generate_demo_bank_statement, generate_demo_budget, pick_bank_account
from app.connectors.factory import get_connector
from app.connectors.ledger import LedgerSource, month_bounds
from app.db import models
from app.db.session import SessionLocal
from app.workflows import activity

logger = logging.getLogger("sidwell.close")

HISTORY_MONTHS = 6  # P&L months read: the period plus five before (budget basis, prior month)


class CloseError(ValueError):
    """A close can't run for a reason the user can act on."""


# The five phases the workspace has always advertised. CLOSE_PHASES is the
# order a run reports them in, and it is the order the code below executes
# them in -- the promise and the reality are the same list.
CLOSE_PHASES = ("collect", "match", "prove", "explain", "approve")


class CloseProgress:
    """A run's progress, written where someone watching can read it.

    Every write opens its own short-lived session and commits. It has to: the
    session running the close keeps its work in an open transaction that no
    other connection can read until the run ends, which is the whole problem
    this solves.

    Two rules, both load-bearing:

    * A phase is recorded only from the point the work for it has finished (or
      begun, for `start`), and `detail` carries only figures that work already
      produced -- the same rule app/engine/events.py states for chat. A row
      count here is len() of what a ledger call actually returned.
    * A phase that was not reached is **absent**, not pending. The UI renders
      an absent phase as not-started. Pre-filling five pending rows would be
      inventing progress.

    Writes happen only where the close's own session has nothing uncommitted,
    so on SQLite the two connections never contend for the write lock. A
    failed write is logged and swallowed: progress is observability, and it
    must never be the reason a close fails.
    """

    def __init__(self, run_id: Optional[int] = None):
        self.run_id = run_id

    def _write(self, mutate) -> None:
        if self.run_id is None:
            return
        db = SessionLocal()
        try:
            run = db.get(models.CloseRun, self.run_id)
            if run is None:
                return
            phases = [dict(p) for p in (run.progress_json or [])]
            mutate(phases)
            run.progress_json = phases  # reassigned: a JSON column tracks no in-place edit
            db.commit()
        except Exception:
            logger.warning("could not record close progress for run %s", self.run_id, exc_info=True)
            db.rollback()
        finally:
            db.close()

    @staticmethod
    def _find(phases: List[dict], phase: str) -> Optional[dict]:
        return next((p for p in phases if p["phase"] == phase), None)

    def start(self, phase: str) -> None:
        def mutate(phases):
            if self._find(phases, phase):
                return
            phases.append({"phase": phase, "status": "running", "detail": {},
                           "started_at": _now(), "finished_at": None})
        self._write(mutate)

    def done(self, phase: str, detail: Optional[dict] = None, status: str = "done") -> None:
        def mutate(phases):
            row = self._find(phases, phase)
            if row is None:
                row = {"phase": phase, "detail": {}, "started_at": _now()}
                phases.append(row)
            row["status"] = status
            row["finished_at"] = _now()
            if detail:
                row["detail"] = {**(row.get("detail") or {}), **detail}
        self._write(mutate)

    def fail(self, phase: str, error: str) -> None:
        self.done(phase, {"error": str(error)[:500]}, status="failed")

    def collect_step(self, key: str, label: str, rows: Optional[int]) -> None:
        """One finished ledger read, with the row count it actually returned."""
        def mutate(phases):
            row = self._find(phases, "collect")
            if row is None:
                row = {"phase": "collect", "status": "running", "detail": {},
                       "started_at": _now(), "finished_at": None}
                phases.append(row)
            steps = list((row.get("detail") or {}).get("steps") or [])
            steps.append({"key": key, "label": label, "rows": rows})
            row["detail"] = {**(row.get("detail") or {}), "steps": steps}
        self._write(mutate)


NO_PROGRESS = CloseProgress(None)


def _now() -> str:
    return datetime.utcnow().isoformat() + "Z"


def parse_month(month: str) -> Tuple[date, date]:
    try:
        start = date.fromisoformat(f"{month}-01")
    except ValueError:
        raise CloseError(f"Month must look like 2026-10, not {month!r}.")
    return month_bounds(start)


def _months_back(start: date, n: int) -> date:
    for _ in range(n):
        start = (start - timedelta(days=1)).replace(day=1)
    return start


def _ledger_connector(src: models.DataSource) -> LedgerSource:
    conn = get_connector(src)
    if not isinstance(conn, LedgerSource):
        raise CloseError(f"'{src.name}' isn't a ledger source. Connect QuickBooks (or another ledger) to run a close.")
    return conn


# --- running ---------------------------------------------------------------------

def run_close(db: Session, period: models.ClosePeriod, user: Optional[models.User],
              connector: Optional[LedgerSource] = None, llm: Optional[X.LLM] = None,
              run_id: Optional[int] = None) -> models.CloseRun:
    """Run the close for one period and return the CloseRun that records it.

    `run_id` adopts a row the caller already created and committed, which is how
    app/close/jobs.py can return an id to poll before the work starts. Left out
    (every synchronous caller), the row is created here instead. Either way
    there is exactly one row per run.
    """
    if period.status == "approved":
        raise CloseError("This period is approved. Reopen it before running the close again.")
    src = db.get(models.DataSource, period.data_source_id)
    conn = connector or _ledger_connector(src)
    check_ready = getattr(conn, "check_ready", None)
    if check_ready:
        try:
            check_ready(period.month)
        except ValueError as e:
            raise CloseError(str(e))

    # The run row is created and committed *before* the ledger is read, for two
    # reasons that happen to want the same thing. A QuickBooks read may refresh
    # its OAuth token, which the connector saves on its own session, and on
    # SQLite that write would wait on (and time out behind) an open write
    # transaction here -- so this session must have nothing outstanding while
    # the ledger is read. And progress is only watchable if the row it belongs
    # to already exists. One commit satisfies both.
    #
    # It also means the row survives the rollback below, so a failed run is the
    # same row flipped to "failed" rather than a second row: progress recorded
    # during the run still belongs to the run that is ultimately returned.
    if run_id is not None:
        run = db.get(models.CloseRun, run_id)
        if run is None or run.org_id != period.org_id or run.period_id != period.id:
            raise CloseError("That run doesn't belong to this period.")
    else:
        run = models.CloseRun(org_id=period.org_id, period_id=period.id, status="running",
                              created_by_user_id=user.id if user else None)
        db.add(run)
    db.commit()
    progress = CloseProgress(run.id)

    collected, collect_error = None, None
    progress.start("collect")
    try:
        collected = _collect(period, conn, progress)
        progress.done("collect")
    except Exception as e:
        logger.exception("close collect failed for period %s", period.id)
        collect_error = e
        progress.fail("collect", e)

    try:
        if collect_error:
            raise collect_error
        _execute(db, period, run, collected, llm, progress)
        run.status = "succeeded"
    except Exception as e:
        logger.exception("close run failed for period %s", period.id)
        db.rollback()
        # The row is committed, so it is still here after the rollback; only
        # the work _execute had staged is gone.
        run = db.get(models.CloseRun, run.id)
        run.status = "failed"
        run.error = str(e)[:2000]
    # The run's work is committed first, with the row still saying "running".
    # Two reasons, and the order matters for both: the approve phase is counted
    # from the rows this commit writes, and a poller that saw "succeeded"
    # before the progress was complete would stop polling and never see the
    # last phase. So the status is the last thing to change.
    outcome, error = run.status, run.error
    run.status = "running"
    db.commit()

    # Approve is a person's step, not the engine's, so it is reported for what
    # it is: what the run left for a human, counted from the rows just saved.
    if outcome == "succeeded":
        open_exceptions = [e for e in _rows(db, models.CloseException, run) if e.status == "open"]
        unapproved = [v for v in _rows(db, models.CloseVarianceLine, run)
                      if v.material and v.status != "approved"]
        progress.done("approve", {
            "open_exceptions": len(open_exceptions),
            "open_material_exceptions": len([e for e in open_exceptions if e.material]),
            "unapproved_material_variances": len(unapproved),
        }, status="awaiting_review")

    run.status, run.error = outcome, error
    run.finished_at = datetime.utcnow()
    activity.record(
        db, org_id=period.org_id, event_type="close.run",
        result=activity.SUCCESS if run.status == "succeeded" else activity.FAILURE,
        actor_type=activity.ACTOR_USER if user else activity.ACTOR_SYSTEM,
        actor_user_id=user.id if user else None, data_source_id=period.data_source_id,
        summary=(f"Ran the {period.month} close." if run.status == "succeeded"
                 else f"The {period.month} close failed: {run.error}"),
        details={"period_id": period.id, "run_id": run.id},
    )
    db.commit()
    db.refresh(run)
    return run


def _collect(period: models.ClosePeriod, conn: LedgerSource,
             progress: "CloseProgress" = NO_PROGRESS) -> dict:
    """1. Collect: everything the close reads from the ledger, in one pass.

    Eight separate reads, each reported as it returns with the row count it
    actually produced. The call order is unchanged and deliberate: the P&L is
    read first because a source may work out its reported net income while
    reading it, and derived_checks is asked last because a source learns which
    balances it had to derive while reading the rest.
    """
    start, end = parse_month(period.month)
    prior_start = _months_back(start, 1)
    prior_end = start - timedelta(days=1)
    prior_label = prior_start.isoformat()[:7]
    out: dict = {}

    def read(key: str, label: str, fn, rows=len):
        value = fn()
        # The count comes from the value the call returned -- never estimated,
        # and never reported before the call came back.
        progress.collect_step(key, label, rows(value) if rows else None)
        out[key] = value

    read("pnl", f"Profit and loss, {HISTORY_MONTHS} months",
         lambda: conn.ledger_pnl_by_month(_months_back(start, HISTORY_MONTHS - 1), end))
    read("accounts", "Chart of accounts", lambda: conn.read_table("accounts").to_dicts())
    read("tb", f"Trial balance, {period.month}", lambda: conn.ledger_trial_balance(start, end))
    read("tb_prior", f"Trial balance, {prior_label}",
         lambda: conn.ledger_trial_balance(prior_start, prior_end))
    read("reported", "Reported net income", lambda: conn.reported_net_income(), rows=None)
    read("gl", f"General ledger postings, {period.month}",
         lambda: conn.ledger_gl_detail(start, end))
    read("gl_prior", f"General ledger postings, {prior_label}",
         lambda: conn.ledger_gl_detail(prior_start, prior_end))
    read("derived", "Balances this source derives",
         lambda: (conn.derived_checks(period.month) if hasattr(conn, "derived_checks") else {}))
    return out


def ledger_reference(db: Session, period: models.ClosePeriod,
                     connector: Optional[LedgerSource] = None) -> dict:
    """The ledger facts an uploaded input is checked against (accounts, P&L,
    GL, trial balance): from the latest good run's snapshot, or read from the
    ledger when the period hasn't run yet."""
    run = _latest_run(db, period.id, succeeded=True)
    if run and run.snapshot_json:
        s = run.snapshot_json
        return {"accounts": s.get("accounts", []), "pnl": s.get("pnl_by_month", []),
                "gl": s.get("gl_detail", []), "tb": s.get("trial_balance", [])}
    conn = connector or _ledger_connector(db.get(models.DataSource, period.data_source_id))
    db.commit()  # see run_close: a token refresh mustn't wait on this session
    c = _collect(period, conn)  # no run to report progress against
    return {"accounts": c["accounts"], "pnl": c["pnl"], "gl": c["gl"], "tb": c["tb"]}


def bank_accounts(ref: dict) -> List[dict]:
    """The ledger's bank accounts, with each one's month-end book balance."""
    tb = {r["account_id"]: r["balance"] for r in ref["tb"]}
    return [{"id": a["id"], "name": a.get("name"), "book_balance": tb.get(a["id"], 0.0)}
            for a in ref["accounts"] if (a.get("account_type") or "").lower() == "bank"]


def default_bank_account(period: models.ClosePeriod, ref: dict) -> Optional[str]:
    current = (period.inputs_json or {}).get("bank") or {}
    if current.get("account_id"):
        return current["account_id"]
    picked = pick_bank_account(ref["accounts"], ref["gl"])
    return picked["id"] if picked else None


def _execute(db: Session, period: models.ClosePeriod, run: models.CloseRun,
             collected: dict, llm: Optional[X.LLM],
             progress: "CloseProgress" = NO_PROGRESS) -> None:
    month = period.month
    start, end = parse_month(month)
    prior_month = _months_back(start, 1).isoformat()[:7]

    accounts, tb, tb_prior = collected["accounts"], collected["tb"], collected["tb_prior"]
    pnl, reported = collected["pnl"], collected["reported"]
    gl, gl_prior = collected["gl"], collected["gl_prior"]

    inputs = dict(period.inputs_json or {})
    if "budget" not in inputs:
        inputs["budget"] = generate_demo_budget(pnl, month)
    if "bank" not in inputs:
        bank_acct = pick_bank_account(accounts, gl)
        if bank_acct:
            closing = next((r["balance"] for r in tb if r["account_id"] == bank_acct["id"]), 0.0)
            inputs["bank"] = generate_demo_bank_statement(
                [p for p in gl if p["account_id"] == bank_acct["id"]],
                bank_acct["id"], bank_acct.get("name"), start, end, closing,
            )
        else:
            inputs["bank"] = None
    period.inputs_json = inputs
    budget, bank = inputs["budget"], inputs.get("bank")

    snapshot = {
        "month": month, "prior_month": prior_month, "read_at": datetime.utcnow().isoformat() + "Z",
        "accounts": accounts, "trial_balance": tb, "trial_balance_prior": tb_prior,
        "pnl_by_month": pnl, "reported_net_income": reported, "gl_detail": gl, "gl_detail_prior": gl_prior,
        "budget": budget, "bank_statement": bank,
    }
    run.snapshot_json = json.loads(json.dumps(snapshot, default=str))
    run.snapshot_hash = hashlib.sha256(json.dumps(run.snapshot_json, sort_keys=True).encode()).hexdigest()

    # 2. Match ----------------------------------------------------------------
    # Matching runs before proving because that is the order the workspace
    # promises. Neither reads the other's result; only _exceptions needs both.
    bank_id = bank["account_id"] if bank else None
    progress.start("match")
    recon = None
    if bank:
        book_closing = next((r["balance"] for r in tb if r["account_id"] == bank_id), 0.0)
        recon = C.reconcile_bank([p for p in gl if p["account_id"] == bank_id], bank, book_closing)
        progress.done("match", {
            "bank_account": recon["account_name"],
            "matched": len(recon["matched"]),
            "unmatched_ledger": len(recon["unmatched_ledger"]),
            "unmatched_bank": len(recon["unmatched_bank"]),
            "reconciled": recon["reconciled"],
        })
    else:
        # It ran and there was nothing to match. Said plainly, because a silent
        # tick here would imply a reconciliation that never happened.
        progress.done("match", {"bank_account": None,
                                "nothing_to_match": "no bank account on this ledger"})

    # 3. Prove ----------------------------------------------------------------
    progress.start("prove")
    mapping = C.auto_mapping(accounts, pnl)
    tie_outs = C.tie_out_checks(month, tb, tb_prior, pnl, reported, gl, mapping, bank_id)
    for c in tie_outs:
        reason = (collected.get("derived") or {}).get(c["id"])
        if reason and c["status"] == "pass":
            c["status"], c["note"] = "info", reason  # can't fail for this source, so it proves nothing
    progress.done("prove", {
        "checks": len(tie_outs),
        "passed": len([c for c in tie_outs if c["status"] == "pass"]),
        "failed": len([c for c in tie_outs if c["status"] == "fail"]),
        # Checks this source cannot fail, so they prove nothing. Counted
        # separately rather than folded into "passed".
        "not_proven": len([c for c in tie_outs if c["status"] == "info"]),
    })

    exceptions = _exceptions(period, tie_outs, recon)

    # 4. Explain --------------------------------------------------------------
    progress.start("explain")
    variances = C.compute_variances(pnl, month, prior_month, budget, mapping,
                                    period.materiality_abs, period.materiality_pct)
    material = [v for v in variances if v["material"]]
    facts = {v["account_id"]: X.driver_facts(v, gl, gl_prior) for v in variances}
    with ThreadPoolExecutor(max_workers=4) as pool:
        explained = dict(zip(
            [v["account_id"] for v in material],
            pool.map(lambda v: X.ai_explanation(facts[v["account_id"]], llm), material),
        ))
    progress.done("explain", {
        "variances": len(variances),
        "material": len(material),
        # How many material variances the model explained, as against the ones
        # that fell back to the computed explanation because it was rejected.
        "explained_by_model": len([e for e in explained.values()
                                   if e and e.get("explained_by") == "ai"]),
    })

    # 4. Persist, carrying earlier decisions forward ------------------------------
    previous = _latest_run(db, period.id, succeeded=True, exclude=run.id)
    prev_exc = {e.key: e for e in _rows(db, models.CloseException, previous)}
    prev_var = {v.account_id: v for v in _rows(db, models.CloseVarianceLine, previous)}

    for e in exceptions:
        row = models.CloseException(org_id=period.org_id, period_id=period.id, run_id=run.id, **e)
        old = prev_exc.get(e["key"])
        if old and old.status != "open":
            row.status, row.note = old.status, old.note
            row.decided_by_user_id, row.decided_at = old.decided_by_user_id, old.decided_at
        db.add(row)

    for v in variances:
        f = facts[v["account_id"]]
        exp = explained.get(v["account_id"])
        cited = set(exp["cited_txn_ids"]) if exp else set()
        evidence = {
            "postings": f["postings"], "postings_total": f["postings_total"], "drivers": f["drivers"],
            "cited_txn_ids": sorted(cited), "threshold": v["threshold"],
            "rejected_reason": exp.get("rejected_reason") if exp else None,
        }
        row = models.CloseVarianceLine(
            org_id=period.org_id, period_id=period.id, run_id=run.id,
            account_id=v["account_id"], account_name=v["account_name"], reporting_line=v["reporting_line"],
            section=v["section"], actual=v["actual"], budget=v["budget"], prior=v["prior"],
            variance=v["variance"], variance_pct=v["variance_pct"], favourable=v["favourable"],
            material=v["material"],
            explanation=exp["explanation"] if exp else None,
            nature=exp["nature"] if exp else None,
            explained_by=exp["explained_by"] if exp else "none",
            evidence_json=evidence,
        )
        old = prev_var.get(v["account_id"])
        if old:
            row.owner_comment = old.owner_comment
            unchanged = all(C.same(getattr(old, k), v[k]) for k in ("actual", "budget", "prior"))
            if old.status == "approved" and unchanged:
                row.status, row.approved_by_user_id, row.approved_at = "approved", old.approved_by_user_id, old.approved_at
            elif old.status == "approved":
                evidence["changed_since_approval"] = True
        db.add(row)

    run.results_json = {
        "mapping": mapping,
        "tie_outs": tie_outs,
        "bank": _recon_summary(recon) if recon else None,
        "materiality": {"abs": period.materiality_abs, "pct": period.materiality_pct},
    }


def _exceptions(period: models.ClosePeriod, tie_outs: List[dict], recon: Optional[dict]) -> List[dict]:
    out = []
    for c in tie_outs:
        if c["status"] != "fail":
            continue
        if c["breaks"]:
            for b in c["breaks"]:
                amount = b.get("difference")
                out.append({
                    "key": f"tie_out:{c['id']}:{b.get('account_id')}",
                    "kind": "tie_out" if c["id"] != "mapping_complete" else "unmapped",
                    "title": f"{c['name']}: {b.get('account_name')}",
                    "detail": c["detail"], "amount": amount,
                    "material": amount is None or abs(amount) >= period.materiality_abs,
                    "source_json": {"check": c["id"], "break": b},
                })
        else:
            out.append({
                "key": f"tie_out:{c['id']}", "kind": "tie_out", "title": c["name"],
                "detail": f"{c['detail']} Difference {c['difference']:,.2f}.", "amount": c["difference"],
                "material": abs(c["difference"]) >= period.materiality_abs,
                "source_json": {"check": c["id"]},
            })
    if recon:
        for p in recon["unmatched_ledger"]:
            out.append({
                "key": f"outstanding:{p.get('txn_id')}:{p['amount']}",
                "kind": "outstanding",
                "title": f"In the books, not on the bank statement: {p.get('txn_type')} {p.get('doc_number') or ''} {p.get('counterparty') or ''}".replace("  ", " ").strip(),
                "detail": f"Posted {p['txn_date']} to {recon['account_name']}. Usually a timing item that clears next month; confirm it does.",
                "amount": p["amount"], "material": abs(p["amount"] or 0.0) >= period.materiality_abs,
                "source_json": {"ledger": p},
            })
        for b in recon["unmatched_bank"]:
            out.append({
                "key": f"not_in_books:{b['date']}:{b['amount']}:{b['description']}",
                "kind": "not_in_books",
                "title": f"On the bank statement, not in the books: {b['description']}",
                "detail": f"Cleared {b['date']} on {recon['account_name']}. Needs a posting in the ledger, or an explanation.",
                "amount": b["amount"], "material": abs(b["amount"]) >= period.materiality_abs,
                "source_json": {"bank": b},
            })
        if not recon["reconciled"]:
            out.append({
                "key": "tie_out:bank_unexplained", "kind": "tie_out",
                "title": f"{recon['account_name']}: bank and book balances don't reconcile",
                "detail": f"Unexplained difference {recon['unexplained_difference']:,.2f} after outstanding items.",
                "amount": recon["unexplained_difference"], "material": True, "source_json": {},
            })
    return out


def _recon_summary(recon: dict) -> dict:
    return {k: v for k, v in recon.items()}


def _latest_run(db: Session, period_id: int, succeeded: bool = False,
                exclude: Optional[int] = None) -> Optional[models.CloseRun]:
    q = db.query(models.CloseRun).filter(models.CloseRun.period_id == period_id)
    if succeeded:
        q = q.filter(models.CloseRun.status == "succeeded")
    if exclude:
        q = q.filter(models.CloseRun.id != exclude)
    return q.order_by(models.CloseRun.id.desc()).first()


def _rows(db: Session, model, run: Optional[models.CloseRun]):
    if not run:
        return []
    return db.query(model).filter(model.run_id == run.id).order_by(model.id).all()


# --- review decisions ------------------------------------------------------------------

def close_policy(db: Session, org_id: int) -> dict:
    """The org's close controls. Separation of duties is on unless an owner
    turned it off (with a reason, which the evidence pack shows)."""
    p = db.get(models.ClosePolicy, org_id)
    if not p:
        return {"require_separate_approver": True, "reason": None, "updated_by": None, "updated_at": None}
    return {"require_separate_approver": p.require_separate_approver, "reason": p.reason,
            "updated_by": _user_name(db, p.updated_by_user_id), "updated_at": _iso(p.updated_at)}


def preparer_id(db: Session, period: models.ClosePeriod) -> Optional[int]:
    """Who prepared this close: whoever ran the run the numbers come from."""
    run = _latest_run(db, period.id, succeeded=True)
    return run.created_by_user_id if run else None


def approval_conflict(db: Session, period: models.ClosePeriod, user: Optional[models.User]) -> Optional[str]:
    """Why `user` may not approve this close or its lines (None when they may)."""
    if user is None or not close_policy(db, period.org_id)["require_separate_approver"]:
        return None
    prepared_by = preparer_id(db, period)
    if prepared_by is not None and prepared_by == user.id:
        return ("You ran this close, so someone else has to approve it (separation of duties). "
                "Ask a colleague to review and approve.")
    return None


def blockers(db: Session, period: models.ClosePeriod, user: Optional[models.User] = None) -> List[str]:
    """Why the period can't be approved yet (empty when it can). With `user`,
    also why that person can't be the one to approve it."""
    run = _latest_run(db, period.id, succeeded=True)
    if not run:
        return ["Run the close first."]
    out = []
    conflict = approval_conflict(db, period, user)
    if conflict:
        out.append(conflict)
    open_material = [e for e in _rows(db, models.CloseException, run) if e.material and e.status == "open"]
    if open_material:
        out.append(f"{len(open_material)} material exception{'s' if len(open_material) != 1 else ''} still open.")
    pending = [v for v in _rows(db, models.CloseVarianceLine, run) if v.material and v.status != "approved"]
    if pending:
        out.append(f"{len(pending)} material variance{'s' if len(pending) != 1 else ''} not yet approved.")
    return out


# --- what the screen shows ----------------------------------------------------------------

def _user_name(db: Session, user_id: Optional[int]) -> Optional[str]:
    if not user_id:
        return None
    u = db.get(models.User, user_id)
    return (u.name or u.email) if u else None


def _iso(dt: Optional[datetime]) -> Optional[str]:
    return dt.isoformat() + "Z" if dt else None


def serialize_exception(db: Session, e: models.CloseException) -> dict:
    return {
        "id": e.id, "key": e.key, "kind": e.kind, "title": e.title, "detail": e.detail, "amount": e.amount,
        "material": e.material, "status": e.status, "note": e.note, "source": e.source_json,
        "decided_by": _user_name(db, e.decided_by_user_id), "decided_at": _iso(e.decided_at),
    }


def serialize_variance(db: Session, v: models.CloseVarianceLine) -> dict:
    return {
        "id": v.id, "account_id": v.account_id, "account_name": v.account_name,
        "reporting_line": v.reporting_line, "section": v.section,
        "actual": v.actual, "budget": v.budget, "prior": v.prior, "variance": v.variance,
        "variance_pct": v.variance_pct, "favourable": v.favourable, "material": v.material,
        "explanation": v.explanation, "nature": v.nature, "explained_by": v.explained_by,
        "evidence": v.evidence_json or {}, "owner_comment": v.owner_comment, "status": v.status,
        "approved_by": _user_name(db, v.approved_by_user_id), "approved_at": _iso(v.approved_at),
    }


def _steps(run: Optional[models.CloseRun], res: dict, snapshot: dict, exceptions: List[dict],
           variances: List[dict], period: models.ClosePeriod, blocking: List[str]) -> List[dict]:
    if not run or run.status != "succeeded":
        return []
    bank = res.get("bank")
    checks = res.get("tie_outs", [])
    failed = [c for c in checks if c["status"] == "fail"]
    info = [c for c in checks if c["status"] == "info"]
    open_exc = [e for e in exceptions if e["status"] == "open"]
    material_lines = [v for v in variances if v["material"]]
    approved = [v for v in material_lines if v["status"] == "approved"]
    by_ai = [v for v in material_lines if v["explained_by"] == "ai"]
    return [
        {"id": "collect", "name": "Collect", "state": "done",
         "detail": f"{len(snapshot.get('gl_detail', []))} GL postings, {len(snapshot.get('trial_balance', []))} TB accounts"
                   + (f", {len(snapshot['bank_statement']['lines'])} bank lines" if snapshot.get("bank_statement") else ""),
         "meta": "Ledger + bank statement + budget"},
        {"id": "match", "name": "Match", "state": ("done" if bank and bank["reconciled"] else "attention") if bank else "waiting",
         "detail": (f"{len(bank['matched'])} of {len(bank['matched']) + len(bank['unmatched_ledger'])} postings matched to the bank"
                    if bank else "No bank account found"),
         "meta": (f"{len(bank['unmatched_ledger']) + len(bank['unmatched_bank'])} unmatched items" if bank else "")},
        {"id": "prove", "name": "Prove", "state": "done" if not failed else "blocked",
         "detail": f"{len(checks) - len(failed) - len(info)} of {len(checks) - len(info)} tie-outs pass"
                   + (f" ({len(info)} not independent for this source)" if info else ""),
         "meta": f"{len(open_exc)} open exception{'s' if len(open_exc) != 1 else ''}"},
        {"id": "explain", "name": "Explain", "state": "done" if material_lines else "waiting",
         "detail": f"{len(material_lines)} material variance{'s' if len(material_lines) != 1 else ''}",
         "meta": f"{len(by_ai)} explained by AI, {len(material_lines) - len(by_ai)} by code"},
        {"id": "approve", "name": "Approve",
         "state": "done" if period.status == "approved" else ("attention" if blocking else "ready"),
         "detail": f"{len(approved)} of {len(material_lines)} material lines approved",
         "meta": "Approved" if period.status == "approved" else (blocking[0] if blocking else "Ready to approve")},
    ]


def comparison(signoff: Optional[dict], variances: List[dict]) -> Optional[dict]:
    """Side by side: the team's signed-off numbers for a month they already
    closed, against what Sidwell computed from the same ledger. Every account
    in either is listed, with the difference and both explanations."""
    if not signoff:
        return None
    ours = {v["account_id"]: v for v in variances}
    theirs = {l["account_id"]: l for l in signoff.get("lines", [])}
    rows = []
    for aid in sorted(set(ours) | set(theirs), key=lambda a: ((ours.get(a) or theirs.get(a))["account_name"] or "")):
        v, t = ours.get(aid), theirs.get(aid)
        sidwell = v["actual"] if v else 0.0
        team = t["amount"] if t else None
        diff = None if team is None else C.r2(sidwell - team)
        rows.append({
            "account_id": aid, "account_name": (v or t)["account_name"], "section": (v or t).get("section"),
            "sidwell_actual": sidwell, "team_actual": team, "difference": diff,
            "agrees": diff is not None and abs(diff) < 1.0,
            "material": bool(v and v["material"]),
            "sidwell_explanation": v.get("explanation") if v else None,
            "team_comment": (t or {}).get("comment"),
            "status": ("only_sidwell" if t is None else "only_team" if v is None and team else
                       "agrees" if diff is not None and abs(diff) < 1.0 else "differs"),
        })
    differs = [r for r in rows if r["status"] in ("differs", "only_team", "only_sidwell") and
               not (r["status"] == "only_sidwell" and abs(r["sidwell_actual"]) < 1.0)]
    return {
        "label": signoff.get("label"), "source": signoff.get("source"),
        "rows": rows,
        "summary": {
            "compared": len(rows), "agree": sum(1 for r in rows if r["status"] == "agrees"),
            "differ": len(differs),
            "material": sum(1 for r in rows if r["material"]),
            "material_without_team_comment": sum(1 for r in rows if r["material"] and not r["team_comment"]),
            "team_unmatched_rows": len(signoff.get("unmatched", [])),
        },
    }


def period_state(db: Session, period: models.ClosePeriod, user: Optional[models.User] = None) -> dict:
    src = db.get(models.DataSource, period.data_source_id)
    run = _latest_run(db, period.id)
    good = _latest_run(db, period.id, succeeded=True)
    exceptions = [serialize_exception(db, e) for e in _rows(db, models.CloseException, good)]
    variances = [serialize_variance(db, v) for v in _rows(db, models.CloseVarianceLine, good)]
    res = (good.results_json or {}) if good else {}
    snapshot = (good.snapshot_json or {}) if good else {}
    inputs = period.inputs_json or {}
    blocking = blockers(db, period, user) if period.status != "approved" else []
    events = [
        {"type": e.event_type, "result": e.result, "summary": e.summary, "by": _user_name(db, e.actor_user_id),
         "at": _iso(e.created_at)}
        for e in db.query(models.ActivityEvent)
        .filter(models.ActivityEvent.org_id == period.org_id, models.ActivityEvent.event_type.like("close.%"))
        .order_by(models.ActivityEvent.id.desc()).limit(200)
        if (e.details_json or {}).get("period_id") == period.id
    ][:50]
    budget, bank = inputs.get("budget"), inputs.get("bank")
    signoff = inputs.get("signoff")
    policy = close_policy(db, period.org_id)
    return {
        "period": {
            "id": period.id, "month": period.month, "status": period.status,
            "materiality_abs": period.materiality_abs, "materiality_pct": period.materiality_pct,
            "approved_by": _user_name(db, period.approved_by_user_id), "approved_at": _iso(period.approved_at),
            "data_source": {"id": src.id, "name": src.name, "kind": src.kind} if src else None,
        },
        "run": None if not run else {
            "id": run.id, "status": run.status, "error": run.error, "created_at": _iso(run.created_at),
            "finished_at": _iso(run.finished_at), "snapshot_hash": run.snapshot_hash,
            "by": _user_name(db, run.created_by_user_id),
        },
        "last_good_run_id": good.id if good else None,
        "inputs": {
            "budget": budget and {k: budget[k] for k in ("label", "generated", "basis", "unmatched", "source")
                                  if k in budget},
            "bank": bank and {k: bank[k] for k in ("label", "generated", "account_id", "account_name",
                                                   "opening_balance", "closing_balance", "notes", "source")
                              if k in bank},
            "signoff": signoff and {k: signoff[k] for k in ("label", "unmatched", "source") if k in signoff},
        },
        "comparison": comparison(signoff, variances),
        "policy": policy,
        "viewer": None if user is None else {
            "id": user.id, "role": user.role,
            "prepared_this_close": preparer_id(db, period) == user.id,
            "approval_blocked": approval_conflict(db, period, user),
        },
        "mapping": res.get("mapping") and {"version": res["mapping"]["version"], "label": res["mapping"]["label"],
                                           "accounts": len(res["mapping"]["lines"])},
        "tie_outs": res.get("tie_outs", []),
        "bank": res.get("bank"),
        "exceptions": exceptions,
        "variances": variances,
        "steps": _steps(good, res, snapshot, exceptions, variances, period, blocking),
        "blockers": blocking,
        "activity": events,
    }

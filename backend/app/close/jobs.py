"""Run a close in the background so the browser can watch it instead of waiting.

A close takes 15-30 seconds. The synchronous POST .../run holds the request
open for all of it, which is right for the public API (where a caller wants one
answer) but leaves the workspace staring at a banner. This module runs the same
engine.run_close on a worker thread and hands back a run id; the browser then
polls GET /api/close/runs/{id} and reads the progress the engine records as it
goes.

Four things worth knowing about what this is and is not:

* **The synchronous endpoint is untouched.** engine.run_close has three callers
  (this module, POST .../run, and InputsPanel's auto-rerun through it), and the
  public API at app/public_api/app.py calls the synchronous one directly. The
  background path is strictly additional, so /v1 cannot be affected by it.

* **One CloseRun row, not two.** The row is created here so the HTTP response
  can return an id to poll immediately, and run_close is then given that row to
  use rather than making its own. A queue row of its own would be a second
  CloseRun with no snapshot and no results, and CloseRun rows are the close's
  persisted evidence -- `_latest_run`, the preparer, the approval blockers and
  the evidence pack all read them.

* **One run at a time, deliberately.** A single worker thread, not a pool: a
  close is a long read against someone's ledger, and letting several pile up
  against one rate-limited QuickBooks account would make all of them slower and
  some of them fail. A request arriving while the worker is busy is queued, and
  its row simply has no progress yet -- which is what empty progress means.

* **The thread lives in the web process, so it does not survive a deploy.** A
  restart mid-run leaves a row saying "running" that never finishes. That is
  reported rather than hidden: run_state() calls such a row `abandoned` once it
  is older than CLOSE_RUN_STALE_SECONDS. It does not rewrite the row, because
  nothing here can tell a dead worker from a slow ledger, and quietly flipping
  persisted evidence to "failed" on a guess is worse than saying so.
"""
from __future__ import annotations

import logging
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta

from sqlalchemy.orm import Session

from app.close import engine
from app.core.config import settings
from app.db import models
from app.db.session import SessionLocal

logger = logging.getLogger("sidwell.close.jobs")

# Module singleton, the same idiom already used for the explanation pool in
# close/engine.py. max_workers=1 is the point, not a placeholder.
_POOL = ThreadPoolExecutor(max_workers=1, thread_name_prefix="close-run")


def start(db: Session, period: models.ClosePeriod, user: models.User) -> models.CloseRun:
    """Create the run row, hand the work to the worker, return the row.

    Raises CloseError for the things the caller should hear about as a 409 now
    rather than discover as a background failure later.
    """
    if period.status == "approved":
        raise engine.CloseError("This period is approved. Reopen it before running the close again.")

    run = models.CloseRun(org_id=period.org_id, period_id=period.id, status="running",
                          created_by_user_id=user.id)
    db.add(run)
    db.commit()
    db.refresh(run)

    # Only plain ints cross the thread boundary. A SQLAlchemy Session is not
    # thread-safe and neither are the instances attached to one, so the worker
    # loads its own.
    _POOL.submit(_run, run.id, period.id, user.id)
    return run


def _run(run_id: int, period_id: int, user_id: int) -> None:
    """The worker. Owns its session for the whole job and closes it."""
    db = SessionLocal()
    try:
        period = db.get(models.ClosePeriod, period_id)
        user = db.get(models.User, user_id)
        if period is None or user is None:  # deleted while queued
            _fail(run_id, "The period is no longer there.")
            return
        try:
            engine.run_close(db, period, user, run_id=run_id)
        except engine.CloseError as e:
            # Something the user can act on, not a crash: recorded as this
            # run's reason for failing, not logged as an exception.
            _fail(run_id, str(e))
        except Exception as e:
            logger.exception("background close failed for period %s", period_id)
            _fail(run_id, str(e)[:2000])
    finally:
        db.close()


def _fail(run_id: int, error: str) -> None:
    """Mark the row failed on a fresh session.

    A fresh one because the reason we are here may be that the worker's session
    is in a broken transaction, and this write has to land regardless -- a row
    left saying "running" is what produces the abandoned state above.
    """
    db = SessionLocal()
    try:
        row = db.get(models.CloseRun, run_id)
        if row is None:
            return
        row.status = "failed"
        row.error = error[:2000]
        row.finished_at = datetime.utcnow()
        db.commit()
    except Exception:
        logger.warning("could not mark close run %s failed", run_id, exc_info=True)
        db.rollback()
    finally:
        db.close()


def run_state(db: Session, run: models.CloseRun) -> dict:
    """What a poller sees. Reports staleness; never rewrites the row.

    `progress` holds only the phases that actually happened, in the order they
    happened. `phases` is the full advertised list, so the UI can show the ones
    still to come without the engine having to claim they are pending.
    """
    status = run.status
    if status == "running":
        age = datetime.utcnow() - (run.created_at or datetime.utcnow())
        if age > timedelta(seconds=settings.CLOSE_RUN_STALE_SECONDS):
            status = "abandoned"
    return {
        "run_id": run.id,
        "period_id": run.period_id,
        "status": status,
        "error": run.error,
        "progress": list(run.progress_json or []),
        "phases": list(engine.CLOSE_PHASES),
        "created_at": run.created_at.isoformat() + "Z" if run.created_at else None,
        "finished_at": run.finished_at.isoformat() + "Z" if run.finished_at else None,
    }

"""Background scheduler for periodic read-only pulls from customer data
sources. Runs one APScheduler job per active ScheduledPull row.

Uses a plain thread-based BackgroundScheduler rather than an asyncio
scheduler: the actual pull (app/tasks/pull.py) does synchronous SQLAlchemy
Core I/O, so a dedicated scheduler thread keeps that off the request event
loop without wrapping every connector call in async.

start_scheduler() is called once from app.main's startup event.
sync_jobs_from_db() re-reads ScheduledPull rows and reconciles the live job
set against them -- called there, and again after every create/update
through POST /api/sources/{id}/schedule so a change takes effect
immediately, without an app restart.
"""
import logging
from datetime import datetime
from typing import Optional

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.interval import IntervalTrigger

from app.db import models
from app.db.session import SessionLocal
from app.tasks.pull import FREQUENCIES, run_pull

logger = logging.getLogger("sidwell.tasks.scheduler")

_JOB_PREFIX = "scheduled_pull_"
_scheduler: Optional[BackgroundScheduler] = None


def _job_id(pull_id: int) -> str:
    return f"{_JOB_PREFIX}{pull_id}"


def get_scheduler() -> BackgroundScheduler:
    global _scheduler
    if _scheduler is None:
        _scheduler = BackgroundScheduler(timezone="UTC")
    return _scheduler


def start_scheduler() -> None:
    sched = get_scheduler()
    if not sched.running:
        sched.start()
    sync_jobs_from_db()


def shutdown_scheduler(wait: bool = False) -> None:
    global _scheduler
    if _scheduler is not None and _scheduler.running:
        _scheduler.shutdown(wait=wait)
    _scheduler = None


def sync_jobs_from_db() -> None:
    """Reconcile APScheduler's in-memory jobs with ScheduledPull rows: add or
    refresh a job for every active row, drop jobs for rows that are now
    inactive or gone."""
    sched = get_scheduler()
    db = SessionLocal()
    try:
        pulls = db.query(models.ScheduledPull).all()
        active_ids = {p.id for p in pulls if p.is_active}
        for job in sched.get_jobs():
            if job.id.startswith(_JOB_PREFIX):
                pull_id = int(job.id[len(_JOB_PREFIX):])
                if pull_id not in active_ids:
                    sched.remove_job(job.id)
        for pull in pulls:
            if pull.is_active:
                _schedule_job(sched, pull)
    finally:
        db.close()


def _schedule_job(sched: BackgroundScheduler, pull: "models.ScheduledPull") -> None:
    interval = FREQUENCIES[pull.frequency]
    seconds = int(interval.total_seconds())
    # The grace period has to stay under the interval. At a flat 300s a
    # restart could fire several catch-up runs of a 5-minute schedule back to
    # back, each a full table replace.
    grace = min(300, max(1, seconds // 2))
    sched.add_job(
        run_pull,
        trigger=IntervalTrigger(seconds=seconds),
        args=[pull.id],
        id=_job_id(pull.id),
        replace_existing=True,
        next_run_time=pull.next_run or datetime.utcnow(),
        max_instances=1,
        coalesce=True,
        misfire_grace_time=grace,
    )

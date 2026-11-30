"""The actual work of one scheduled pull: read a table from a customer
SourceConnector and land it in a staging table in the app-state DB, then
register/refresh a Dataset for it so it's queryable like any other source.

Kept separate from app/tasks/scheduler.py (the APScheduler wiring) so the
pull itself can be unit-tested by calling run_pull() directly -- no
scheduler thread involved.

Read-only: this only ever pulls FROM the customer source INTO app storage.
No write-back to the source is implemented.
"""
import logging
import time
from datetime import datetime, timedelta

import pandas as pd

from app.connectors.base import normalize_type
from app.connectors.catalog import STATUS_AUTH_REQUIRED, classify_failure, redact_secrets, spec_for_kind
from app.connectors.factory import get_connector
from app.core.config import settings
from app.db import models
from app.db.session import SessionLocal
from app.db.session import engine as app_engine
from app.ingestion.loader import sanitize_identifier

logger = logging.getLogger("sidwell.tasks.pull")

FREQUENCIES = {
    "5min": timedelta(minutes=5),
    "15min": timedelta(minutes=15),
    "hourly": timedelta(hours=1),
    "daily": timedelta(days=1),
    "weekly": timedelta(weeks=1),
}

# Anything faster than hourly is only offered where a pull is cheap: a full
# read_table with if_exists="replace" every five minutes against QuickBooks,
# Xero or NetSuite will meet the provider's rate limit, and five failures in a
# row auto-pause the schedule (MAX_CONSECUTIVE_FAILURES below) -- so the
# visible result of allowing it would be sync silently stopping. Direct SQL
# sources have no such limit and no per-call cost.
SUB_HOURLY = frozenset({"5min", "15min"})


def sub_hourly_refusal(frequency: str, source_kind: str):
    """Why this source may not be pulled this often, or None when it may.

    Two separate reasons to refuse, and they are not interchangeable:

    * the host cannot keep the promise (it sleeps, so the pull never runs),
      which is about this deployment and applies to every source; and
    * the source cannot afford it (a full re-read against a metered API),
      which is about the connector.

    The host is checked first, because when it applies no choice of source
    makes the cadence real. The source check is an allow-list, not a
    deny-list: a connector added later is refused until someone decides it is
    cheap enough, rather than quietly inheriting a 5-minute schedule against a
    metered API.
    """
    from app.connectors.factory import SQL_KINDS  # local: avoids a load cycle

    if frequency not in SUB_HOURLY:
        return None
    if not settings.SUB_HOURLY_SYNC_ENABLED:
        return (
            f"A {FREQUENCIES[frequency].seconds // 60}-minute sync isn't available on "
            "this deployment. The server sleeps when nobody is using it, and the "
            "scheduler sleeps with it, so a sync this frequent would be skipped "
            "rather than run late. Hourly is the fastest cadence this host keeps."
        )
    if (source_kind or "").lower() in SQL_KINDS:
        return None
    every = FREQUENCIES[frequency].seconds // 60
    return (
        f"A {every}-minute sync isn't available for '{source_kind}'. Each sync "
        f"re-reads the whole table -- there is no incremental cursor -- so this "
        f"would take {24 * 60 // every} full copies a day of a ledger that changes "
        "a few times a day. On a large table that also risks the provider's rate "
        "limit (Intuit allows 500 requests a minute per company, and a big table "
        "pages), and five failures in a row auto-pause the schedule. Hourly is the "
        "fastest useful option here."
    )

MAX_RETRIES = 3
RETRY_BACKOFF_SECONDS = 5  # linear backoff: 5s, 10s between attempts
# Auto-pause (is_active=False) once a schedule has failed this many runs in a
# row, rather than retrying a permanently broken source forever.
MAX_CONSECUTIVE_FAILURES = 5


def staging_table_name(org_id: int, data_source_id: int, table_name: str) -> str:
    return f"staging_{org_id}_{data_source_id}_{sanitize_identifier(table_name)}"[:63]


def _read_with_retries(connector, table_name: str):
    last_exc: Exception = RuntimeError("no attempt made")
    for attempt in range(1, MAX_RETRIES + 1):
        try:
            return connector.read_table(table_name)
        except Exception as e:
            last_exc = e
            logger.warning(
                "Pull attempt %d/%d for table %r failed: %s: %s",
                attempt, MAX_RETRIES, table_name, type(e).__name__, e,
            )
            if attempt < MAX_RETRIES:
                time.sleep(RETRY_BACKOFF_SECONDS * attempt)
    raise last_exc


def _upsert_staging_dataset(db, pull: models.ScheduledPull, physical_name: str, columns: list,
                            row_count: int = None, refreshed_at=None) -> None:
    """Find-or-create the Dataset for this staging table and replace its
    Fields to match the columns just pulled. Schema drift is handled by
    recreating the Field rows, not diffing -- simplest correct behaviour."""
    from app.api.datasets import _default_role  # local import: avoids a module-load cycle

    ds = (
        db.query(models.Dataset)
        .filter(
            models.Dataset.org_id == pull.org_id,
            models.Dataset.data_source_id == pull.data_source_id,
            models.Dataset.physical_name == physical_name,
        )
        .first()
    )
    if ds is None:
        ds = models.Dataset(
            org_id=pull.org_id,
            data_source_id=pull.data_source_id,
            physical_name=physical_name,
            display_name=f"{pull.table_name} (scheduled)",
            kind="staging",
        )
        db.add(ds)
        db.flush()
    else:
        for f in list(ds.fields):
            db.delete(f)
        db.flush()

    ds.schema_snapshot_json = {"columns": columns}
    # How old the data behind an answer is, recorded where a chat answer can
    # cite it. Both values come from the pull that just finished.
    ds.last_refreshed_at = refreshed_at
    ds.row_count = row_count
    for c in columns:
        db.add(
            models.Field(
                dataset_id=ds.id,
                name=c["name"],
                data_type=c["type"],
                semantic_role=_default_role(c["name"], c["type"]),
                display_name=c["name"].replace("_", " ").title(),
            )
        )


def run_pull(pull_id: int, manual: bool = False) -> None:
    """Execute one scheduled pull end to end. Opens and closes its own DB
    session -- safe to call directly (tests, a manual trigger) or from the
    scheduler's worker thread. `manual=True` ("Sync now") also runs a paused
    schedule, without resuming it."""
    db = SessionLocal()
    try:
        pull = db.query(models.ScheduledPull).filter(models.ScheduledPull.id == pull_id).first()
        if pull is None or (not pull.is_active and not manual):
            return  # deleted or paused since the job was scheduled

        now = datetime.utcnow()
        synced_rows = None
        try:
            connector = get_connector(pull.data_source)
            df = _read_with_retries(connector, pull.table_name)
            physical_name = staging_table_name(pull.org_id, pull.data_source_id, pull.table_name)
            # df.to_pandas() would pull in pyarrow (not otherwise a dependency
            # here) just for this conversion; to_dicts() stays pure-Python.
            # Passing `columns=` explicitly keeps an empty source table from
            # losing its column names in the conversion.
            pdf = pd.DataFrame(df.to_dicts(), columns=df.columns)
            pdf.to_sql(physical_name, app_engine, if_exists="replace", index=False)
            columns = [
                {"name": col, "type": normalize_type(str(dtype))}
                for col, dtype in zip(pdf.columns, pdf.dtypes)
            ]
            _upsert_staging_dataset(db, pull, physical_name, columns,
                                    row_count=len(pdf), refreshed_at=now)

            pull.staging_table_name = physical_name
            synced_rows = len(pdf)
            pull.last_status = "success"
            pull.last_error = None
            pull.consecutive_failures = 0
        except Exception as e:
            message = redact_secrets(str(e)) or type(e).__name__
            logger.error("Scheduled pull %d failed: %s: %s", pull_id, type(e).__name__, message)
            pull.last_status = "error"
            pull.last_error = message[:2000]
            pull.consecutive_failures += 1
            # Rejected credentials won't fix themselves on retry -- surface
            # that on the connection so the user is prompted to re-authenticate.
            if classify_failure(message) == STATUS_AUTH_REQUIRED and pull.data_source is not None:
                pull.data_source.status = STATUS_AUTH_REQUIRED
                pull.data_source.status_detail = message[:1000]
            if pull.consecutive_failures >= MAX_CONSECUTIVE_FAILURES:
                pull.is_active = False
                logger.warning(
                    "Scheduled pull %d auto-paused after %d consecutive failures",
                    pull_id, pull.consecutive_failures,
                )
        finally:
            pull.last_run = now
            pull.next_run = now + FREQUENCIES[pull.frequency] if pull.is_active else None
            _record_sync_activity(db, pull, manual, synced_rows)
            db.commit()
        if pull.last_status == "success":
            try:
                from app.workflows.triggers import on_source_synced

                on_source_synced(pull.org_id, pull.data_source_id, now)
            except ImportError:
                pass
    finally:
        db.close()


def _record_sync_activity(db, pull, manual: bool, synced_rows) -> None:
    from app.workflows import activity

    src = pull.data_source
    name = src.name if src is not None else f"source #{pull.data_source_id}"
    ok = pull.last_status == "success"
    activity.record(
        db,
        org_id=pull.org_id,
        event_type="sync_completed" if ok else "sync_failed",
        result=activity.SUCCESS if ok else activity.FAILURE,
        actor_type=activity.ACTOR_USER if manual else activity.ACTOR_SYSTEM,
        data_source_id=pull.data_source_id,
        connector_id=(spec_for_kind(src.kind).id if src is not None and spec_for_kind(src.kind) else None),
        summary=(f"Synced {synced_rows:,} rows of '{pull.table_name}' from {name}." if ok
                 else f"Sync of '{pull.table_name}' from {name} failed: {pull.last_error}"),
        details={"table": pull.table_name, "staging_table": pull.staging_table_name, "manual": manual,
                 "consecutive_failures": pull.consecutive_failures, "auto_paused": not pull.is_active and not ok},
    )

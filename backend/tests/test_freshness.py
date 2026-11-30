"""Gate 4: data that refreshes itself, and answers that say how old it is.

The honest ceiling, stated where it cannot be missed: QuickBooks and Xero are
/connect + /callback only -- there are no webhooks anywhere in this repo -- and
run_pull does a full read_table with if_exists="replace" and no cursor. So
nothing here is live, and nothing claims to be. What it does instead is record
when each sync happened and how many rows it wrote, and put that age into every
answer built on the data.
"""
from datetime import datetime, timedelta

import pytest

from app.core.config import settings
from app.db import models
from app.tasks.pull import FREQUENCIES, SUB_HOURLY, run_pull, sub_hourly_refusal
from app.tasks.scheduler import _job_id, get_scheduler, sync_jobs_from_db

from tests.test_scheduler import (  # noqa: F401
    _reset_scheduler, data_source, scheduled_pull, sqlite_source_path,
)


# --- frequencies ------------------------------------------------------------

def test_the_finer_frequencies_exist_and_are_what_they_say():
    assert FREQUENCIES["5min"] == timedelta(minutes=5)
    assert FREQUENCIES["15min"] == timedelta(minutes=15)
    assert SUB_HOURLY == {"5min", "15min"}


@pytest.mark.parametrize("frequency", sorted(FREQUENCIES))
def test_the_misfire_grace_period_never_exceeds_the_interval(frequency, scheduled_pull, db_session):
    """A grace period longer than the interval lets a restart fire a burst of
    catch-up runs, each a full table replace."""
    scheduled_pull.frequency = frequency
    db_session.commit()
    sync_jobs_from_db()

    job = get_scheduler().get_job(_job_id(scheduled_pull.id))
    assert job is not None
    interval = FREQUENCIES[frequency].total_seconds()
    assert job.misfire_grace_time <= interval
    assert job.trigger.interval.total_seconds() == interval


@pytest.fixture
def sub_hourly_allowed(monkeypatch):
    """A deployment whose host stays awake, so sub-hourly is a real promise.

    The default is the opposite, which is why most of these tests have to ask
    for it explicitly.
    """
    monkeypatch.setattr(settings, "SUB_HOURLY_SYNC_ENABLED", True)


def test_sub_hourly_is_refused_outright_on_a_host_that_sleeps():
    """The default deployment, and the reason has nothing to do with the source.

    A free web service sleeps after ~15 minutes idle and the scheduler runs
    inside it, so no choice of connector makes a 5-minute cadence real: the
    pull does not run late, it does not run.
    """
    assert settings.SUB_HOURLY_SYNC_ENABLED is False, "the shipped default must be off"

    for kind in ("postgres", "mysql", "quickbooks", "some_new_api"):
        refusal = sub_hourly_refusal("5min", kind)
        assert refusal, f"{kind} should be refused on a sleeping host"
        assert "sleeps" in refusal
        # It gives the host's reason, not the rate-limit reason. Telling a
        # Postgres owner about provider throttling would be a lie.
        assert "auto-pause" not in refusal

    # The gate is about the rate, not about scheduling: hourly is unaffected.
    assert sub_hourly_refusal("hourly", "quickbooks") is None
    assert sub_hourly_refusal("daily", "postgres") is None


def test_sub_hourly_is_refused_for_metered_sources_and_allowed_for_sql(sub_hourly_allowed):
    assert sub_hourly_refusal("5min", "postgres") is None
    assert sub_hourly_refusal("15min", "mysql") is None
    assert sub_hourly_refusal("hourly", "quickbooks") is None  # hourly is fine anywhere

    for kind in ("quickbooks", "xero", "netsuite"):
        refusal = sub_hourly_refusal("5min", kind)
        assert refusal and kind in refusal
        # It says why, including the consequence that would otherwise be silent.
        assert "auto-pause" in refusal

    # A connector nobody has vetted is refused rather than allowed by default.
    assert sub_hourly_refusal("5min", "some_new_api") is not None


def test_the_api_refuses_a_five_minute_quickbooks_schedule(
    db_session, make_org_owner, authed_client, sub_hourly_allowed
):
    user = make_org_owner()
    src = models.DataSource(org_id=user.org_id, name="QuickBooks Online", kind="quickbooks",
                            status="connected", config_json={"realm_id": "1"})
    db_session.add(src)
    db_session.commit()
    api = authed_client(user)

    r = api.post(f"/api/sources/{src.id}/schedule",
                 json={"table_name": "invoices", "frequency": "5min"})
    assert r.status_code == 400
    assert "5-minute" in r.json()["detail"]

    # Hourly on the same source is accepted, so the refusal is about the rate,
    # not about the source being unschedulable.
    assert api.post(f"/api/sources/{src.id}/schedule",
                    json={"table_name": "invoices", "frequency": "hourly"}).status_code == 200


def test_the_api_accepts_a_fifteen_minute_sql_schedule(
    data_source, make_org_owner, authed_client, db_session, sub_hourly_allowed
):
    owner = db_session.query(models.User).filter_by(org_id=data_source.org_id).first()
    api = authed_client(owner)
    r = api.post(f"/api/sources/{data_source.id}/schedule",
                 json={"table_name": "widgets", "frequency": "15min"})
    assert r.status_code == 200, r.text
    assert r.json()["frequency"] == "15min"


def test_the_api_refuses_sub_hourly_for_sql_too_when_the_host_sleeps(
    data_source, authed_client, db_session
):
    """No fixture here: this is the shipped default.

    A direct SQL source is cheap enough to read every 15 minutes, so without
    the host gate this would be accepted -- and then skipped for every hour
    nobody had the app open.
    """
    owner = db_session.query(models.User).filter_by(org_id=data_source.org_id).first()
    api = authed_client(owner)

    r = api.post(f"/api/sources/{data_source.id}/schedule",
                 json={"table_name": "widgets", "frequency": "15min"})
    assert r.status_code == 400
    assert "sleeps" in r.json()["detail"]

    # Hourly on the same source still works, so nothing is unschedulable.
    assert api.post(f"/api/sources/{data_source.id}/schedule",
                    json={"table_name": "widgets", "frequency": "hourly"}).status_code == 200


def test_the_api_tells_the_ui_whether_sub_hourly_is_available(
    make_org_owner, authed_client, monkeypatch
):
    """The frequency menu is built from this, so it has to be reported.

    Without it the UI would either offer every cadence everywhere, or hide them
    everywhere -- and the deployment that can keep the promise is exactly the
    one that should be allowed to offer it.
    """
    api = authed_client(make_org_owner())

    assert api.get("/api/me").json()["capabilities"]["sub_hourly_sync"] is False

    monkeypatch.setattr(settings, "SUB_HOURLY_SYNC_ENABLED", True)
    assert api.get("/api/me").json()["capabilities"]["sub_hourly_sync"] is True


# --- freshness recorded on the dataset -------------------------------------

def test_a_pull_records_when_it_ran_and_how_many_rows_it_wrote(db_session, scheduled_pull):
    before = datetime.utcnow() - timedelta(seconds=1)
    run_pull(scheduled_pull.id)
    db_session.refresh(scheduled_pull)

    ds = (db_session.query(models.Dataset)
          .filter(models.Dataset.physical_name == scheduled_pull.staging_table_name).first())
    assert ds.row_count == 3, "the count must be the rows the pull actually wrote"
    assert ds.last_refreshed_at is not None and ds.last_refreshed_at >= before


def test_a_rerun_moves_the_refresh_time_forward(db_session, scheduled_pull):
    run_pull(scheduled_pull.id)
    db_session.refresh(scheduled_pull)
    ds = (db_session.query(models.Dataset)
          .filter(models.Dataset.physical_name == scheduled_pull.staging_table_name).first())
    first = ds.last_refreshed_at

    run_pull(scheduled_pull.id)
    db_session.expire(ds)
    assert ds.last_refreshed_at >= first


# --- freshness in the answer ------------------------------------------------

def test_an_answer_from_synced_data_carries_the_age_of_that_data(db_session, scheduled_pull):
    """The piece that serves the trust story: every number carries its age."""
    from app.engine.executor import QueryExecutor
    from app.engine.resolver import get_dataset_context

    run_pull(scheduled_pull.id)
    db_session.refresh(scheduled_pull)
    ds = (db_session.query(models.Dataset)
          .filter(models.Dataset.physical_name == scheduled_pull.staging_table_name).first())

    ctx = get_dataset_context(db_session, scheduled_pull.org_id, ds.id)
    fresh = QueryExecutor(ctx.dataset, ctx.connector)._freshness()

    assert fresh["data_freshness"] == "last scheduled sync"
    assert fresh["data_as_of"] == ds.last_refreshed_at.isoformat() + "Z"
    assert fresh["dataset_row_count"] == 3
    # Which source this answer's data came from, so a client can tell whether a
    # sync that just finished was the one behind this answer.
    assert fresh["data_source_id"] == ds.data_source_id


def test_a_live_table_says_it_was_read_live_rather_than_claiming_an_age(db_session, scheduled_pull):
    """A live source is read at query time, which is a different claim from a
    synced copy's age. It must not borrow the other one's wording."""
    from app.engine.executor import QueryExecutor
    from app.engine.resolver import get_dataset_context

    run_pull(scheduled_pull.id)
    db_session.refresh(scheduled_pull)
    ds = (db_session.query(models.Dataset)
          .filter(models.Dataset.physical_name == scheduled_pull.staging_table_name).first())
    ds.kind = "table"  # pretend it is the live table, not a staging copy
    db_session.commit()

    ctx = get_dataset_context(db_session, scheduled_pull.org_id, ds.id)
    fresh = QueryExecutor(ctx.dataset, ctx.connector)._freshness()
    assert fresh == {"data_as_of": None, "data_freshness": "read live at query time",
                     "data_source_id": ds.data_source_id}


def test_a_staging_dataset_with_no_recorded_sync_says_so(db_session, scheduled_pull):
    """It does not fall back to created_at, which nothing measured."""
    from app.engine.executor import QueryExecutor
    from app.engine.resolver import get_dataset_context

    run_pull(scheduled_pull.id)
    db_session.refresh(scheduled_pull)
    ds = (db_session.query(models.Dataset)
          .filter(models.Dataset.physical_name == scheduled_pull.staging_table_name).first())
    ds.last_refreshed_at = None
    db_session.commit()

    ctx = get_dataset_context(db_session, scheduled_pull.org_id, ds.id)
    assert QueryExecutor(ctx.dataset, ctx.connector)._freshness() == {
        "data_as_of": None, "data_freshness": "no sync recorded",
        "data_source_id": ds.data_source_id}


# --- the polling signal -----------------------------------------------------

def test_activity_events_can_be_polled_from_an_id_without_gaps(db_session, make_org_owner, authed_client):
    from app.workflows import activity

    user = make_org_owner()
    api = authed_client(user)
    for i in range(3):
        activity.record(db_session, org_id=user.org_id, event_type="sync.completed",
                        result=activity.SUCCESS, actor_type=activity.ACTOR_SYSTEM,
                        summary=f"event {i}")
    db_session.commit()

    everything = api.get("/api/activity").json()["events"]
    assert len(everything) >= 3
    newest = max(e["id"] for e in everything)

    # Nothing newer than the newest.
    assert api.get(f"/api/activity?since_id={newest}").json()["events"] == []

    # And exactly the ones after a given point, not a window that could miss an
    # event sharing a second with another.
    cutoff = sorted(e["id"] for e in everything)[-3]
    after = api.get(f"/api/activity?since_id={cutoff}").json()["events"]
    assert {e["id"] for e in after} == {e["id"] for e in everything if e["id"] > cutoff}


def test_polling_activity_is_still_org_scoped(db_session, make_org_owner, authed_client):
    from app.workflows import activity

    mine = make_org_owner()
    activity.record(db_session, org_id=mine.org_id, event_type="sync.completed",
                    result=activity.SUCCESS, actor_type=activity.ACTOR_SYSTEM, summary="mine")
    db_session.commit()

    other = authed_client(make_org_owner())
    assert other.get("/api/activity?since_id=0").json()["events"] == []

"""Tests for scheduled data ingestion:
  - app/tasks/pull.py::run_pull -- the actual pull/retry/error-handling logic
  - app/tasks/scheduler.py -- reconciling APScheduler jobs with ScheduledPull rows
  - POST /api/sources/{source_id}/schedule -- the API that creates/updates a pull

run_pull() and sync_jobs_from_db() are called directly rather than through a
live APScheduler thread, so these tests don't depend on wall-clock timing.
"""
import os
import tempfile

import pytest
from sqlalchemy import create_engine, inspect, text

import app.tasks.pull as pull_module
from app.db import models
from app.tasks.pull import FREQUENCIES, MAX_CONSECUTIVE_FAILURES, run_pull, staging_table_name
from app.tasks.scheduler import _job_id, get_scheduler, shutdown_scheduler, sync_jobs_from_db


@pytest.fixture
def sqlite_source_path():
    fd, path = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    eng = create_engine(f"sqlite:///{path}")
    with eng.begin() as c:
        c.execute(text("CREATE TABLE widgets (id INTEGER, name TEXT)"))
        for i in range(3):
            c.execute(text("INSERT INTO widgets VALUES (:i, :n)"), {"i": i, "n": f"w{i}"})
    eng.dispose()
    yield path
    try:
        os.remove(path)
    except (PermissionError, OSError):
        pass


@pytest.fixture
def data_source(db_session, make_org_owner, sqlite_source_path):
    owner = make_org_owner()
    src = models.DataSource(
        org_id=owner.org_id,
        name="Widgets DB",
        kind="sqlite",
        config_json={"database": sqlite_source_path},
        status="connected",
    )
    db_session.add(src)
    db_session.commit()
    db_session.refresh(src)
    return src


@pytest.fixture
def scheduled_pull(db_session, data_source):
    pull = models.ScheduledPull(
        org_id=data_source.org_id,
        data_source_id=data_source.id,
        table_name="widgets",
        frequency="daily",
        is_active=True,
    )
    db_session.add(pull)
    db_session.commit()
    db_session.refresh(pull)
    return pull


# -- run_pull: happy path -------------------------------------------------


def test_run_pull_lands_rows_in_a_staging_table(db_session, scheduled_pull):
    run_pull(scheduled_pull.id)

    db_session.refresh(scheduled_pull)
    assert scheduled_pull.last_status == "success"
    assert scheduled_pull.last_error is None
    assert scheduled_pull.consecutive_failures == 0
    assert scheduled_pull.last_run is not None
    assert scheduled_pull.next_run == scheduled_pull.last_run + FREQUENCIES["daily"]

    expected_table = staging_table_name(
        scheduled_pull.org_id, scheduled_pull.data_source_id, "widgets"
    )
    assert scheduled_pull.staging_table_name == expected_table

    from app.db.session import engine as app_engine

    assert inspect(app_engine).has_table(expected_table)
    with app_engine.connect() as conn:
        rows = list(conn.execute(text(f"SELECT * FROM {expected_table}")))
    assert len(rows) == 3


def test_run_pull_registers_a_queryable_dataset(db_session, scheduled_pull):
    run_pull(scheduled_pull.id)
    db_session.refresh(scheduled_pull)

    ds = (
        db_session.query(models.Dataset)
        .filter(models.Dataset.physical_name == scheduled_pull.staging_table_name)
        .first()
    )
    assert ds is not None
    assert ds.kind == "staging"
    field_names = {f.name for f in ds.fields}
    assert field_names == {"id", "name"}


def test_run_pull_reruns_replace_staging_table_and_fields(db_session, scheduled_pull, sqlite_source_path):
    run_pull(scheduled_pull.id)
    db_session.refresh(scheduled_pull)
    ds_id_first = (
        db_session.query(models.Dataset)
        .filter(models.Dataset.physical_name == scheduled_pull.staging_table_name)
        .first()
        .id
    )

    # Source gains a column and a row; a second pull should reflect both,
    # reusing the same Dataset row rather than creating a second one.
    eng = create_engine(f"sqlite:///{sqlite_source_path}")
    with eng.begin() as c:
        c.execute(text("ALTER TABLE widgets ADD COLUMN price REAL"))
        c.execute(text("INSERT INTO widgets VALUES (3, 'w3', 9.99)"))
    eng.dispose()

    run_pull(scheduled_pull.id)
    db_session.refresh(scheduled_pull)

    ds = (
        db_session.query(models.Dataset)
        .filter(models.Dataset.physical_name == scheduled_pull.staging_table_name)
        .first()
    )
    assert ds.id == ds_id_first
    assert {f.name for f in ds.fields} == {"id", "name", "price"}

    from app.db.session import engine as app_engine

    with app_engine.connect() as conn:
        rows = list(conn.execute(text(f"SELECT * FROM {scheduled_pull.staging_table_name}")))
    assert len(rows) == 4


# -- run_pull: retry + error handling --------------------------------------


class _FlakyConnector:
    """Fails `fail_times` calls to read_table, then delegates to a real connector."""

    def __init__(self, real_connector, fail_times, kind="sqlite"):
        self._real = real_connector
        self._fail_times = fail_times
        self._calls = 0
        self.kind = kind

    def sa_engine(self):
        return self._real.sa_engine()

    def read_table(self, table, **kwargs):
        self._calls += 1
        if self._calls <= self._fail_times:
            raise RuntimeError(f"transient failure #{self._calls}")
        return self._real.read_table(table, **kwargs)


class _AlwaysFailsConnector:
    kind = "sqlite"

    def read_table(self, table, **kwargs):
        raise RuntimeError("source is unreachable")

    def sa_engine(self):
        return None


def test_run_pull_retries_transient_failures_then_succeeds(
    monkeypatch, db_session, scheduled_pull, data_source
):
    from app.connectors.sqlalchemy_connector import SQLAlchemyConnector

    monkeypatch.setattr(pull_module, "RETRY_BACKOFF_SECONDS", 0)
    real = SQLAlchemyConnector("sqlite", data_source.config_json, None)
    flaky = _FlakyConnector(real, fail_times=2)
    monkeypatch.setattr(pull_module, "get_connector", lambda src: flaky)

    run_pull(scheduled_pull.id)

    db_session.refresh(scheduled_pull)
    assert scheduled_pull.last_status == "success"
    assert scheduled_pull.consecutive_failures == 0
    assert flaky._calls == 3  # 2 failures + 1 success, within MAX_RETRIES


def test_run_pull_gives_up_after_max_retries_and_records_error(
    monkeypatch, db_session, scheduled_pull
):
    monkeypatch.setattr(pull_module, "RETRY_BACKOFF_SECONDS", 0)
    monkeypatch.setattr(pull_module, "get_connector", lambda src: _AlwaysFailsConnector())

    run_pull(scheduled_pull.id)

    db_session.refresh(scheduled_pull)
    assert scheduled_pull.last_status == "error"
    assert "unreachable" in scheduled_pull.last_error
    assert scheduled_pull.consecutive_failures == 1
    assert scheduled_pull.is_active is True  # below the auto-pause threshold
    assert scheduled_pull.next_run is not None  # still rescheduled for next interval


def test_run_pull_auto_pauses_after_max_consecutive_failures(
    monkeypatch, db_session, scheduled_pull
):
    monkeypatch.setattr(pull_module, "RETRY_BACKOFF_SECONDS", 0)
    monkeypatch.setattr(pull_module, "get_connector", lambda src: _AlwaysFailsConnector())

    for _ in range(MAX_CONSECUTIVE_FAILURES):
        run_pull(scheduled_pull.id)
        db_session.refresh(scheduled_pull)

    assert scheduled_pull.consecutive_failures == MAX_CONSECUTIVE_FAILURES
    assert scheduled_pull.is_active is False
    assert scheduled_pull.next_run is None  # paused schedules aren't re-queued


def test_run_pull_is_a_noop_for_unknown_pull_id():
    run_pull(999999999)  # must not raise


def test_run_pull_is_a_noop_for_a_paused_pull(db_session, scheduled_pull):
    scheduled_pull.is_active = False
    db_session.commit()

    run_pull(scheduled_pull.id)

    db_session.refresh(scheduled_pull)
    assert scheduled_pull.last_run is None  # never touched


# -- scheduler job sync -----------------------------------------------------


@pytest.fixture(autouse=True)
def _reset_scheduler():
    yield
    shutdown_scheduler()


def test_sync_jobs_from_db_adds_a_job_for_an_active_pull(scheduled_pull):
    sync_jobs_from_db()
    job = get_scheduler().get_job(_job_id(scheduled_pull.id))
    assert job is not None


def test_sync_jobs_from_db_removes_the_job_once_inactive(db_session, scheduled_pull):
    sync_jobs_from_db()
    assert get_scheduler().get_job(_job_id(scheduled_pull.id)) is not None

    scheduled_pull.is_active = False
    db_session.commit()
    sync_jobs_from_db()

    assert get_scheduler().get_job(_job_id(scheduled_pull.id)) is None


# -- API: POST /api/sources/{source_id}/schedule ----------------------------


def test_create_schedule_for_a_source(monkeypatch, make_org_owner, authed_client):
    _patch_get_connector(monkeypatch)
    owner = make_org_owner()
    api = authed_client(owner)
    src = api.post(
        "/api/sources",
        json={
            "name": "Sched Source",
            "kind": "postgres",
            "config": {"host": "db.internal", "database": "app", "username": "u"},
            "password": "pw",
        },
    ).json()

    resp = api.post(
        f"/api/sources/{src['id']}/schedule",
        json={"table_name": "orders", "frequency": "daily"},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["table_name"] == "orders"
    assert body["frequency"] == "daily"
    assert body["is_active"] is True
    assert body["next_run"] is not None


def test_updating_a_schedule_reuses_the_same_row(monkeypatch, make_org_owner, authed_client, db_session):
    _patch_get_connector(monkeypatch)
    owner = make_org_owner()
    api = authed_client(owner)
    src = api.post(
        "/api/sources",
        json={
            "name": "Sched Source 2",
            "kind": "postgres",
            "config": {"host": "db.internal", "database": "app", "username": "u"},
            "password": "pw",
        },
    ).json()

    first = api.post(
        f"/api/sources/{src['id']}/schedule",
        json={"table_name": "orders", "frequency": "daily"},
    ).json()
    second = api.post(
        f"/api/sources/{src['id']}/schedule",
        json={"table_name": "customers", "frequency": "hourly"},
    ).json()

    assert first["id"] == second["id"]
    assert second["table_name"] == "customers"
    assert second["frequency"] == "hourly"
    count = (
        db_session.query(models.ScheduledPull)
        .filter(models.ScheduledPull.data_source_id == src["id"])
        .count()
    )
    assert count == 1


def test_schedule_rejects_sample_source(make_org_owner, authed_client):
    owner = make_org_owner()
    api = authed_client(owner)
    sources = api.get("/api/sources").json()
    sample = next(s for s in sources if s["kind"] == "sample")

    resp = api.post(
        f"/api/sources/{sample['id']}/schedule",
        json={"table_name": "transactions", "frequency": "daily"},
    )
    assert resp.status_code == 400


def test_schedule_rejects_unknown_frequency(monkeypatch, make_org_owner, authed_client):
    _patch_get_connector(monkeypatch)
    owner = make_org_owner()
    api = authed_client(owner)
    src = api.post(
        "/api/sources",
        json={
            "name": "Sched Source 3",
            "kind": "postgres",
            "config": {"host": "db.internal", "database": "app", "username": "u"},
            "password": "pw",
        },
    ).json()

    resp = api.post(
        f"/api/sources/{src['id']}/schedule",
        json={"table_name": "orders", "frequency": "every-blue-moon"},
    )
    assert resp.status_code == 422


def test_schedule_requires_ownership(monkeypatch, make_org_owner, authed_client):
    _patch_get_connector(monkeypatch)
    owner_a = make_org_owner()
    api_a = authed_client(owner_a)
    src = api_a.post(
        "/api/sources",
        json={
            "name": "Owner A Source",
            "kind": "postgres",
            "config": {"host": "db.internal", "database": "app", "username": "u"},
            "password": "pw",
        },
    ).json()

    owner_b = make_org_owner()
    api_b = authed_client(owner_b)
    resp = api_b.post(
        f"/api/sources/{src['id']}/schedule",
        json={"table_name": "orders", "frequency": "daily"},
    )
    assert resp.status_code == 404


def _patch_get_connector(monkeypatch):
    """POST /api/sources only accepts kind='postgres'/'mysql', but there's no
    live Postgres/MySQL in CI -- swap in the always-available SampleConnector
    so create_source's own test_connection() call succeeds without a network."""
    import app.api.sources as sources_module
    from app.connectors.sample_connector import SampleConnector

    monkeypatch.setattr(sources_module, "get_connector", lambda src: SampleConnector())


def test_a_scheduled_pull_dataset_can_actually_be_queried(db_session, scheduled_pull):
    """The whole point of a scheduled pull is that you can then ask questions
    of the refreshed data.

    The staging table is written to the app-state DB, but the Dataset is
    registered against the *live* DataSource, so resolving it through the
    live source's connector asks that source for a table it has never heard
    of. test_run_pull_registers_a_queryable_dataset only checks that the
    Dataset row and its Field names exist -- it never resolves a connector or
    reads a row, so it passes either way.
    """
    from app.engine.resolver import get_dataset_context

    run_pull(scheduled_pull.id)
    db_session.refresh(scheduled_pull)

    ds = (
        db_session.query(models.Dataset)
        .filter(models.Dataset.physical_name == scheduled_pull.staging_table_name)
        .first()
    )

    ctx = get_dataset_context(db_session, scheduled_pull.org_id, ds.id)

    # The connector must read the staging copy, not be sent to the live source.
    assert ctx.connector.test_connection().ok, "the resolved connector cannot see the staging table"
    rows = ctx.connector.read_table(ds.physical_name)
    assert len(rows) == 3
    assert set(rows.columns) == {"id", "name"}

    # The source is still reported as where the data came from -- that is what
    # the audit trail and the system prompt need.
    assert ctx.data_source.id == scheduled_pull.data_source_id
    assert not ctx.is_legacy_financial

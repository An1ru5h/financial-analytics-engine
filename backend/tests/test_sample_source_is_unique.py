"""One built-in sample source per organisation, under concurrency.

The live database grew duplicates: two organisations each had two "Sample
Data (Built-in)" sources and six datasets, the copies created milliseconds
apart. ensure_sample_source() read, found nothing, and inserted -- and four
endpoints call it, three of which the Data Sources page loads at once, so two
requests could both pass the check. The user saw every sample dataset twice.

These tests pin the two halves of the fix: the schema refuses a second copy,
and the losing caller recovers instead of raising.
"""
import threading

import pytest
from sqlalchemy.exc import IntegrityError

from app.db import models
from app.db.session import SessionLocal
from app.engine.resolver import SAMPLE_SOURCE_NAME, ensure_sample_source


def _sample_sources(db, org_id):
    return (
        db.query(models.DataSource)
        .filter(models.DataSource.org_id == org_id, models.DataSource.kind == "sample")
        .all()
    )


def test_calling_it_twice_creates_one_source(db_session, make_org_owner):
    user = make_org_owner()
    first = ensure_sample_source(db_session, user.org_id)
    second = ensure_sample_source(db_session, user.org_id)

    assert first.id == second.id
    assert len(_sample_sources(db_session, user.org_id)) == 1
    datasets = db_session.query(models.Dataset).filter(
        models.Dataset.data_source_id == first.id).all()
    assert len(datasets) == 4, "the four sample tables, once each"


def test_the_database_refuses_a_second_sample_source(db_session, make_org_owner):
    """The guarantee has to live in the schema, not only in the function.

    Application-side checking is what failed; without the index a future
    caller could reintroduce the same race somewhere else.
    """
    user = make_org_owner()
    ensure_sample_source(db_session, user.org_id)

    db_session.add(models.DataSource(
        org_id=user.org_id, name=SAMPLE_SOURCE_NAME, kind="sample",
        config_json={}, status="connected"))
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()


def test_a_duplicate_physical_table_is_refused(db_session, make_org_owner):
    user = make_org_owner()
    src = ensure_sample_source(db_session, user.org_id)

    db_session.add(models.Dataset(
        org_id=user.org_id, data_source_id=src.id, physical_name="transactions",
        display_name="Transactions (again)", kind="table", schema_snapshot_json={}))
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()


def test_concurrent_callers_still_end_up_with_one(make_org_owner):
    """The actual failure: two requests seeding the same fresh org at once."""
    user = make_org_owner()
    org_id = user.org_id
    barrier = threading.Barrier(2)
    errors = []

    def seed():
        db = SessionLocal()
        try:
            barrier.wait(timeout=10)
            ensure_sample_source(db, org_id)
        except Exception as exc:          # noqa: BLE001 - reported below
            errors.append(exc)
        finally:
            db.close()

    threads = [threading.Thread(target=seed) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=20)

    assert not errors, f"a caller failed instead of recovering: {errors}"

    db = SessionLocal()
    try:
        assert len(_sample_sources(db, org_id)) == 1
        rows = (
            db.query(models.Dataset)
            .filter(models.Dataset.org_id == org_id)
            .all()
        )
        names = sorted(d.physical_name for d in rows)
        assert names == ["budgets", "headcount", "sample_sales_orders", "transactions"]
    finally:
        db.close()

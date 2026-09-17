"""Stress the schema-agnostic engine against datasets shaped nothing like the
built-in sample data or the existing sales_orders fixture: different column
naming conventions, a non-ISO date format arriving through the real upload
path, a target field with a non-obvious name, and a SQL-reserved-word column
name. This is the automated stand-in for "prove the generic path on 2-3 real
client schemas" — there's no real client data to test against, but the point
is the engine shouldn't be quietly relying on the sample dataset's naming."""
import os
import tempfile
from dataclasses import dataclass
from typing import List

import pytest
from sqlalchemy import create_engine, text

from app.connectors.sqlalchemy_connector import SQLAlchemyConnector
from app.engine.executor import QueryExecutor
from app.engine.plan import AnalysisPlan
from app.ingestion.loader import load_tabular


@dataclass
class FakeField:
    name: str
    data_type: str
    semantic_role: str


@dataclass
class FakeDataset:
    physical_name: str
    display_name: str
    fields: List[FakeField]


@pytest.fixture
def temp_db_path():
    fd, path = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    yield path
    try:
        os.remove(path)
    except (PermissionError, OSError):
        pass


# -- Fixture A: non-English column names, non-ISO (DD-MM-YYYY) date strings,
# ingested through the real upload path (app/ingestion/loader.py), not a
# hand-built SQL table. -------------------------------------------------
def test_generic_path_handles_localised_columns_via_real_loader(temp_db_path):
    engine = create_engine(f"sqlite:///{temp_db_path}")
    csv = (
        b"boekingsdatum,land,bedrag_eur\n"
        b"05-01-2026,Nederland,1000\n"
        b"20-01-2026,Belgie,500\n"
        b"11-02-2026,Nederland,800\n"
    )
    table_name = "file_1_boekingen"
    columns, n_rows = load_tabular(engine, csv, "boekingen.csv", table_name)
    assert n_rows == 3
    col_types = {c["name"]: c["type"] for c in columns}
    assert col_types["boekingsdatum"] == "date"  # non-ISO date strings still detected
    assert col_types["bedrag_eur"] == "number"

    connector = SQLAlchemyConnector("sqlite", {"database": temp_db_path}, None)
    ds = FakeDataset(
        physical_name=table_name,
        display_name="Boekingen",
        fields=[
            FakeField("boekingsdatum", "date", "date"),
            FakeField("land", "string", "dimension"),
            FakeField("bedrag_eur", "number", "measure"),
        ],
    )
    executor = QueryExecutor(ds, connector, data_source_name="Test Upload")
    plan = AnalysisPlan(analysis="breakdown", measure="bedrag_eur", aggregation="sum", group_by=["land"])
    out = executor.execute(plan)
    by_land = {r["land"]: r["amount"] for r in out["data"]["breakdown"]}
    assert by_land["Nederland"] == pytest.approx(1800.0)
    assert by_land["Belgie"] == pytest.approx(500.0)
    connector._engine.dispose()
    engine.dispose()


# -- Fixture B: a target-role field with a non-obvious name, to confirm
# variance analysis follows semantic roles rather than a hardcoded name. --
@pytest.fixture
def target_role_db(temp_db_path):
    eng = create_engine(f"sqlite:///{temp_db_path}")
    with eng.begin() as c:
        c.execute(text("CREATE TABLE spend (department TEXT, actual_spend REAL, plan_amt REAL)"))
        rows = [("Marketing", 1200.0, 1000.0), ("Engineering", 800.0, 900.0)]
        for r in rows:
            c.execute(text("INSERT INTO spend VALUES (:d,:a,:p)"), dict(d=r[0], a=r[1], p=r[2]))
    yield temp_db_path
    eng.dispose()


def test_variance_follows_target_role_not_field_name(target_role_db):
    connector = SQLAlchemyConnector("sqlite", {"database": target_role_db}, None)
    ds = FakeDataset(
        physical_name="spend",
        display_name="Spend",
        fields=[
            FakeField("department", "string", "dimension"),
            FakeField("actual_spend", "number", "measure"),
            FakeField("plan_amt", "number", "target"),  # deliberately non-obvious name
        ],
    )
    executor = QueryExecutor(ds, connector, data_source_name="Test PG")
    plan = AnalysisPlan(analysis="variance", measure="actual_spend", group_by=["department"])
    out = executor.execute(plan)
    assert out["data"]["total_actual"] == pytest.approx(2000.0)
    assert out["data"]["total_budget"] == pytest.approx(1900.0)
    connector._engine.dispose()


# -- Fixture C: a measure column name that collides with a SQL reserved
# word, to stress identifier quoting through SQLAlchemy Core's compiler. --
@pytest.fixture
def reserved_word_db(temp_db_path):
    eng = create_engine(f"sqlite:///{temp_db_path}")
    with eng.begin() as c:
        c.execute(text('CREATE TABLE line_items (category TEXT, "order" REAL)'))
        rows = [("Hardware", 300.0), ("Software", 450.0), ("Hardware", 100.0)]
        for r in rows:
            c.execute(text('INSERT INTO line_items VALUES (:cat, :o)'), dict(cat=r[0], o=r[1]))
    yield temp_db_path
    eng.dispose()


def test_reserved_word_column_name_is_quoted(reserved_word_db):
    connector = SQLAlchemyConnector("sqlite", {"database": reserved_word_db}, None)
    ds = FakeDataset(
        physical_name="line_items",
        display_name="Line Items",
        fields=[
            FakeField("category", "string", "dimension"),
            FakeField("order", "number", "measure"),
        ],
    )
    executor = QueryExecutor(ds, connector, data_source_name="Test PG")
    plan = AnalysisPlan(analysis="breakdown", measure="order", aggregation="sum", group_by=["category"])
    out = executor.execute(plan)
    by_cat = {r["category"]: r["amount"] for r in out["data"]["breakdown"]}
    assert by_cat["Hardware"] == pytest.approx(400.0)
    assert by_cat["Software"] == pytest.approx(450.0)
    connector._engine.dispose()

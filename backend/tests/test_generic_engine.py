"""Schema-agnostic executor + connector, exercised against a real (temp) SQLite
database standing in for an arbitrary customer source."""
import os
import tempfile
from dataclasses import dataclass
from typing import List

import pytest
from sqlalchemy import create_engine, text

from app.connectors.sqlalchemy_connector import SQLAlchemyConnector
from app.engine.executor import QueryExecutor, PlanValidationError
from app.engine.plan import AnalysisPlan, Filter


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
def source_db():
    fd, path = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    eng = create_engine(f"sqlite:///{path}")
    with eng.begin() as c:
        c.execute(
            text(
                "CREATE TABLE sales_orders ("
                "order_date DATE, region TEXT, product TEXT, revenue REAL, revenue_target REAL)"
            )
        )
        rows = [
            ("2026-01-05", "US", "Widget", 1000.0, 900.0),
            ("2026-01-20", "US", "Gadget", 500.0, 600.0),
            ("2026-02-11", "EMEA", "Widget", 800.0, 850.0),
            ("2026-02-15", "APAC", "Gadget", 300.0, 200.0),
            ("2026-03-02", "US", "Widget", 1200.0, 1000.0),
        ]
        for r in rows:
            c.execute(text("INSERT INTO sales_orders VALUES (:d,:r,:p,:rev,:t)"),
                      dict(d=r[0], r=r[1], p=r[2], rev=r[3], t=r[4]))
    yield path
    eng.dispose()
    try:
        os.remove(path)
    except (PermissionError, OSError):
        pass


@pytest.fixture
def executor(source_db):
    connector = SQLAlchemyConnector("sqlite", {"database": source_db}, None)
    yield _make_executor(connector, source_db)
    eng = connector._engine
    if eng is not None:
        eng.dispose()


def _make_executor(connector, source_db):
    ds = FakeDataset(
        physical_name="sales_orders",
        display_name="Sales Orders",
        fields=[
            FakeField("order_date", "date", "date"),
            FakeField("region", "string", "dimension"),
            FakeField("product", "string", "dimension"),
            FakeField("revenue", "number", "measure"),
            FakeField("revenue_target", "number", "target"),
        ],
    )
    return QueryExecutor(ds, connector, data_source_name="Test PG")


def test_connection_and_introspection(source_db):
    connector = SQLAlchemyConnector("sqlite", {"database": source_db}, None)
    assert connector.test_connection().ok
    tables = [t.name for t in connector.list_tables()]
    assert "sales_orders" in tables
    cols = {c.name: c.normalized_type for c in connector.introspect("sales_orders")}
    assert cols["revenue"] == "number"
    assert cols["order_date"] == "date"


def test_breakdown_by_region(executor):
    plan = AnalysisPlan(analysis="breakdown", measure="revenue", aggregation="sum", group_by=["region"])
    out = executor.execute(plan)
    by_region = {r["region"]: r["amount"] for r in out["data"]["breakdown"]}
    assert by_region["US"] == pytest.approx(2700.0)
    assert by_region["EMEA"] == pytest.approx(800.0)
    assert out["data"]["total"] == pytest.approx(3800.0)
    assert "SUM" in out["pushdown_sql"].upper()


def test_period_filter_and_total(executor):
    plan = AnalysisPlan(
        analysis="total", measure="revenue", aggregation="sum",
        date_field="order_date", period={"start": "2026-02-01", "end": "2026-02-28"},
    )
    out = executor.execute(plan)
    assert out["data"]["total"] == pytest.approx(1100.0)


def test_variance_against_target(executor):
    plan = AnalysisPlan(analysis="variance", measure="revenue", group_by=["region"],
                        target_measure="revenue_target")
    out = executor.execute(plan)
    d = out["data"]
    assert d["total_actual"] == pytest.approx(3800.0)
    assert d["total_budget"] == pytest.approx(3550.0)
    assert d["total_variance"] == pytest.approx(250.0)
    top = d["drivers"][0]
    assert top["region"] == "US"  # biggest absolute variance


def test_filter_is_parameterised(executor):
    plan = AnalysisPlan(
        analysis="breakdown", measure="revenue", group_by=["product"],
        filters=[Filter(field="region", operator="equals", value="US")],
    )
    out = executor.execute(plan)
    by_product = {r["product"]: r["amount"] for r in out["data"]["breakdown"]}
    assert by_product == {"Widget": pytest.approx(2200.0), "Gadget": pytest.approx(500.0)}


def test_a_comparison_without_a_figure_is_explained_not_crashed(executor):
    # A vague question ("contributors.") can plan a variance on a row count, which
    # can't be summed; it used to raise KeyError('count') and surface as "Analysis failed".
    plan = AnalysisPlan(analysis="variance", measure="count", group_by=["region"])
    with pytest.raises(PlanValidationError, match="needs a figure to compare, for example revenue"):
        executor.execute(plan)


def test_unknown_field_rejected(executor):
    plan = AnalysisPlan(analysis="breakdown", measure="revenue", group_by=["nope"])
    with pytest.raises(PlanValidationError):
        executor.execute(plan)


def test_variance_without_target_rejected(source_db):
    connector = SQLAlchemyConnector("sqlite", {"database": source_db}, None)
    ds = FakeDataset(
        "sales_orders", "Sales Orders",
        [FakeField("region", "string", "dimension"), FakeField("revenue", "number", "measure")],
    )
    ex = QueryExecutor(ds, connector)
    with pytest.raises(PlanValidationError):
        ex.execute(AnalysisPlan(analysis="variance", measure="revenue", group_by=["region"]))


def test_unfiltered_row_count_counts_the_table(executor):
    # "How many transactions are there?" answered 1: with no filter the
    # statement was "SELECT count(*)" with no FROM clause.
    res = executor.execute(AnalysisPlan(analysis="total", measure="count", aggregation="count"))
    assert res["data"]["total"] == 5
    res = executor.execute(AnalysisPlan(analysis="total", measure="count", aggregation="sum"))
    assert res["data"]["total"] == 5


def test_ranking_groups_by_the_column_the_question_names():
    # "Which department spent the most?" came back as one ungrouped total.
    from app.engine.planner import infer_group_by
    plan = AnalysisPlan(analysis="ranking", measure="amount", limit=1)
    infer_group_by("Which department spent the most?", plan, ["region", "department"])
    assert plan.group_by == ["department"]
    plan = AnalysisPlan(analysis="ranking", measure="amount", group_by=["region"])
    infer_group_by("Which department spent the most?", plan, ["department"])
    assert plan.group_by == ["region"]  # an explicit grouping is kept
    plan = AnalysisPlan(analysis="total", measure="amount")
    infer_group_by("Total spend by department", plan, ["department"])
    assert plan.group_by is None  # only rankings and breakdowns
    plan = AnalysisPlan(analysis="breakdown", measure="amount")
    infer_group_by("Show spend across categories", plan, ["category"])
    assert plan.group_by == ["category"]

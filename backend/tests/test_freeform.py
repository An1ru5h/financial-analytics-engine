"""Open questions: the SQL check, the isolated in-memory run, and the
orchestrator falling back to it when the planner can't map a question."""
import json

import polars as pl
import pytest

from app.engine import freeform as F

ALLOWED = ["orders"]


@pytest.mark.parametrize("sql", [
    "SELECT region, SUM(revenue) FROM orders GROUP BY region",
    "WITH big AS (SELECT * FROM orders WHERE units > 10) SELECT COUNT(*) FROM big",
    "SELECT COUNT(*) * 100.0 / (SELECT COUNT(*) FROM orders) FROM orders WHERE units > 10",
    "SELECT region, RANK() OVER (ORDER BY SUM(revenue) DESC) FROM orders GROUP BY region",
])
def test_reads_of_the_dataset_pass_and_get_a_row_limit(sql):
    out = F.check_sql(sql, ALLOWED, "sqlite")
    assert "LIMIT" in out.upper()


@pytest.mark.parametrize("sql, why", [
    ("DELETE FROM orders", "read-only"),
    ("UPDATE orders SET revenue = 0", "read-only"),
    ("DROP TABLE orders", "read-only"),
    ("SELECT 1; DROP TABLE orders", "one query"),
    ("SELECT * FROM users", "isn't part of this dataset"),
    ("SELECT * FROM orders JOIN data_sources ON 1=1", "isn't part of this dataset"),
    ("SELECT * FROM sqlite_master", "isn't part of this dataset"),
    ("SELECT * FROM main.orders_other", "isn't part of this dataset"),
    ("SELECT load_extension('x') FROM orders", "isn't allowed"),
    ("SELECT pg_read_file('/etc/passwd') FROM orders", "isn't allowed"),
    ("SELEC nonsense", "valid SQL|read-only"),
])
def test_anything_else_is_refused(sql, why):
    with pytest.raises(F.FreeformError, match=why):
        F.check_sql(sql, ALLOWED, "sqlite")


def test_in_memory_run_sees_only_the_dataset():
    frames = {"orders": pl.DataFrame({"region": ["US", "EU", "US"], "units": [12, 3, 20], "revenue": [100.0, 50.0, 300.0]})}
    df = F.run_in_memory("SELECT COUNT(*) AS n, COUNT(*) * 100.0 / (SELECT COUNT(*) FROM orders) AS pct "
                         "FROM orders WHERE units > 10", frames)
    assert df.to_dicts() == [{"n": 2, "pct": pytest.approx(66.666, rel=1e-3)}]
    with pytest.raises(F.FreeformError):
        F.run_in_memory("SELECT * FROM users", frames)          # nothing else exists in there
    with pytest.raises(F.FreeformError):
        F.run_in_memory("DELETE FROM orders", frames)           # and it's read-only


def _fake_llm(monkeypatch, replies):
    """Replace the orchestrator's model: planner/explainer calls are answered in order."""
    from app.engine import orchestrator as O

    calls = []

    class Msg:
        def __init__(self, content): self.content = content

    class Resp:
        def __init__(self, content): self.choices = [type("C", (), {"message": Msg(content)})()]

    def create(model=None, messages=None, **_):
        calls.append(messages)
        return Resp(replies.pop(0) if replies else "Narrative.")
    monkeypatch.setattr(O.client.chat.completions, "create", create, raising=False)
    return calls


@pytest.fixture
def sample_ctx(db_session, make_org_owner):
    from app.engine.resolver import get_dataset_context
    user = make_org_owner()
    return get_dataset_context(db_session, user.org_id, None)


def test_planner_misses_are_answered_with_a_checked_query(monkeypatch, db_session, sample_ctx):
    from app.engine.orchestrator import Orchestrator
    sql = 'SELECT "department", COUNT(DISTINCT "vendor") AS vendors FROM transactions GROUP BY "department"'
    calls = _fake_llm(monkeypatch, [json.dumps({"kind": "sql", "sql": sql, "title": "Vendors per department"}),
                                    "Sales uses the most vendors."])
    out = Orchestrator(db_session)._run_freeform("How many distinct vendors per department?", sample_ctx)
    assert out["plan"]["analysis"] == "open_query" and out["text"] == "Sales uses the most vendors."
    assert out["data"]["table"]["columns"] == ["department", "vendors"] and out["data"]["row_count"] > 0
    assert "LIMIT" in out["audit_metadata"]["query"] and "in-memory" in out["evidence"]
    assert "transactions" in calls[0][0]["content"] and "budgets" in calls[0][0]["content"]


def test_a_bad_query_gets_one_retry_then_gives_up(monkeypatch, db_session, sample_ctx):
    from app.engine.orchestrator import Orchestrator
    bad = json.dumps({"kind": "sql", "sql": "SELECT * FROM users"})
    _fake_llm(monkeypatch, [bad, bad])
    assert Orchestrator(db_session)._run_freeform("show me users", sample_ctx) is None


def test_general_and_clarifying_answers(monkeypatch, db_session, sample_ctx):
    from app.engine.orchestrator import Orchestrator
    _fake_llm(monkeypatch, [json.dumps({"kind": "general", "answer": "EBITDA is earnings before ..."}),
                            json.dumps({"kind": "clarify", "question": "Contributors to what: spend or revenue?"})])
    o = Orchestrator(db_session)
    g = o._run_freeform("What is EBITDA?", sample_ctx)
    assert g["text"].startswith("EBITDA") and "not taken from your data" in g["text"]
    c = o._run_freeform("contributors.", sample_ctx)
    assert c["text"] == "Contributors to what: spend or revenue?" and c["plan"]["analysis"] == "clarify"


def test_without_a_dataset_nothing_is_guessed(db_session):
    from app.engine.orchestrator import Orchestrator
    assert Orchestrator(db_session)._run_freeform("anything", None) is None

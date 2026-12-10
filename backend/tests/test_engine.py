import pytest
from app.engine.calculations import FinanceEngine, FinancialAnalysisPlan, PlanValidationError
from app.db.models import Transaction, Budget, Base
from datetime import date
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

@pytest.fixture
def db_session():
    # Setup in-memory SQLite for testing
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(bind=engine)
    Session = sessionmaker(bind=engine)
    session = Session()
    
    # Insert test data
    session.add(Transaction(date=date(2026, 7, 1), account="Expenses", department="Technology", category="Software", region="US", vendor="AWS", amount=1000.0, currency="USD"))
    session.add(Transaction(date=date(2026, 7, 1), account="Expenses", department="Operations", category="Rent", region="US", vendor="WeWork", amount=500.0, currency="USD"))
    session.add(Transaction(date=date(2026, 7, 1), account="Revenue", department="Sales", category="Subscriptions", region="US", vendor="Customer", amount=5000.0, currency="USD"))
    
    session.add(Budget(period_start=date(2026, 7, 1), period_end=date(2026, 7, 31), account="Expenses", department="Technology", category="Software", region="US", budget_amount=800.0, currency="USD"))
    session.add(Budget(period_start=date(2026, 7, 1), period_end=date(2026, 7, 31), account="Expenses", department="Operations", category="Rent", region="US", budget_amount=500.0, currency="USD"))
    session.add(Budget(period_start=date(2026, 7, 1), period_end=date(2026, 7, 31), account="Revenue", department="Sales", category="Subscriptions", region="US", budget_amount=4500.0, currency="USD"))
    session.commit()
    
    yield session
    
    session.close()
    Base.metadata.drop_all(bind=engine)

def test_variance_execution(db_session):
    engine = FinanceEngine(db_session)
    plan = FinancialAnalysisPlan(
        metric="expenses",
        analysis="variance",
        comparison="budget",
        group_by=["department"]
    )
    result = engine.execute(plan)
    
    assert result["total_actual"] == 1500.0
    assert result["total_budget"] == 1300.0
    assert result["total_variance"] == 200.0
    
    # Technology should be top driver with 200 variance
    top_driver = result["drivers"][0]
    assert top_driver["department"] == "Technology"
    assert top_driver["variance"] == 200.0

@pytest.mark.parametrize("metric", [None, "budget"])
def test_waterfall_without_named_metric(db_session, metric):
    """"Waterfall from Budget to Actuals by department" names no real metric;
    it must be answered (as expenses vs budget), not rejected."""
    engine = FinanceEngine(db_session)
    plan = FinancialAnalysisPlan(metric=metric, analysis="waterfall", comparison="none", group_by=["department"])
    engine.validate(engine.normalize(plan))
    result = engine.execute(plan)

    assert plan.metric == "expenses"
    assert result["start_amount"] == 1300.0
    assert result["end_amount"] == 1500.0
    assert result["waterfall_steps"][0]["step"] == "Budget (Starting)"
    assert result["waterfall_steps"][-1]["step"] == "Actual (Final)"


def test_unrelated_question_still_rejected(db_session):
    engine = FinanceEngine(db_session)
    plan = engine.normalize(FinancialAnalysisPlan(metric=None, analysis="total"))
    with pytest.raises(PlanValidationError):
        engine.validate(plan)


def test_aggregate_execution(db_session):
    engine = FinanceEngine(db_session)
    plan = FinancialAnalysisPlan(
        metric="revenue",
        analysis="total",
        group_by=["category"]
    )
    result = engine.execute(plan)
    
    assert result["total"] == 5000.0
    assert len(result["breakdown"]) == 1
    assert result["breakdown"][0]["category"] == "Subscriptions"
    assert result["breakdown"][0]["amount"] == 5000.0


def test_model_rejection_is_reported_never_faked(db_session, monkeypatch):
    """A model misconfiguration -- missing/invalid key, or a model the provider
    no longer serves -- must be reported as such.

    It must never fall back to the hardcoded expenses-vs-budget answer this
    code used to produce. The fixture above seeds real transactions and
    budgets, so that fallback returned genuine-looking figures ($1,500 actual
    vs $1,300 budget) for a question the user never asked, labelled only with
    a parenthetical "(Mock LLM response ...)". On a product whose promise is
    that every number is traceable, that is the worst possible failure mode.
    """
    from app.engine import orchestrator as orch_module

    def rejected(self, question, history=None):
        raise RuntimeError(
            "Error code: 404 - {'error': {'message': 'model_not_found', 'code': 404}}"
        )

    monkeypatch.setattr(orch_module.Orchestrator, "generate_query_plan", rejected)

    out = orch_module.Orchestrator(db_session).execute_and_explain("Why is opex up?")

    # Nothing fabricated: no figures, no invented plan.
    assert out["data"] == {}
    assert not out.get("plan")

    # And nothing that reads like an answer to a different question.
    text = out["text"].lower()
    assert "mock" not in text
    assert "operating expenses show a variance" not in text
    assert "variance against budget" not in text

    # It says what actually happened, and does not leak the provider's message.
    assert "rejected the request" in text
    assert "nothing was run against your data" in text
    assert "model_not_found" not in out["text"]
    assert "404" not in out["text"]


def test_ranking_without_a_limit_comes_back_largest_first(db_session):
    # "Which department spent the most?" has no limit; the rows used to come
    # back in group_by's arbitrary order, so a smaller department could be
    # listed above a bigger one.
    db_session.add(Transaction(date=date(2026, 7, 2), account="Expenses", department="Legal", category="Fees", region="US", vendor="Firm", amount=750.0, currency="USD"))
    db_session.commit()
    engine = FinanceEngine(db_session)
    for _ in range(5):  # polars group order varies run to run
        result = engine.execute(FinancialAnalysisPlan(metric="expenses", analysis="ranking", group_by=["department"]))
        amounts = [r["amount"] for r in result["breakdown"]]
        assert amounts == sorted(amounts, reverse=True)
        assert len(amounts) == 3

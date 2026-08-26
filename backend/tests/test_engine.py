import pytest
from app.engine.calculations import FinanceEngine, FinancialAnalysisPlan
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

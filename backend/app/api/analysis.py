from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session
from app.db.session import get_db
from app.engine.calculations import FinanceEngine

router = APIRouter(prefix="/api/analysis", tags=["analysis"])

@router.get("/variance")
def get_variance(
    dimension: str = Query("department", description="Dimension to group by (e.g. department, category)"),
    db: Session = Depends(get_db)
):
    engine = FinanceEngine(db)
    result = engine.calculate_variance_by_dimension(dimension)
    return result

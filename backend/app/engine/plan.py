"""Schema-agnostic analysis DSL.

Produced by the planner (LLM, constrained by dataset metadata) and consumed by
the QueryExecutor. Field references are validated against the dataset's
registered Field set before execution.
"""
from typing import Any, List, Literal, Optional

from pydantic import BaseModel, Field as PydField

Aggregation = Literal["sum", "avg", "min", "max", "count"]
Analysis = Literal[
    "total",
    "breakdown",
    "ranking",
    "trend",
    "variance",
    "driver_analysis",
    "waterfall",
    "completeness",
]
Operator = Literal[
    "equals", "not_equals", "contains", "greater_than", "less_than", "in"
]


class Filter(BaseModel):
    field: str
    operator: Operator
    value: Any


class Period(BaseModel):
    start: Optional[str] = None
    end: Optional[str] = None


class AnalysisPlan(BaseModel):
    analysis: Analysis = "breakdown"
    # Field name of the measure to aggregate, or "count" for row counts.
    measure: str = "count"
    aggregation: Aggregation = "sum"
    group_by: Optional[List[str]] = None
    date_field: Optional[str] = None
    period: Optional[Period] = None
    filters: Optional[List[Filter]] = None
    # For variance / driver_analysis: the field holding the plan/target value.
    target_measure: Optional[str] = None
    limit: Optional[int] = PydField(default=None)

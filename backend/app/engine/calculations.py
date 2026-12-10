import polars as pl
from sqlalchemy.orm import Session
from app.db.models import Transaction, Budget
from pydantic import BaseModel
from typing import List, Optional, Any, Literal

# DSL Schemas
class Filter(BaseModel):
    field: str
    operator: Literal["equals", "not_equals", "contains", "greater_than", "less_than"]
    value: Any

class Period(BaseModel):
    start: Optional[str] = None
    end: Optional[str] = None

class FinancialAnalysisPlan(BaseModel):
    # Optional (not falsely-required) so the LLM's structured output can
    # signal "couldn't determine this" with a real null instead of being
    # forced to emit the literal string "None" — see FinanceEngine.validate.
    metric: Optional[str] = None
    analysis: Optional[str] = None
    period: Optional[Period] = None
    comparison: Optional[str] = "none"
    filters: Optional[List[Filter]] = None
    group_by: Optional[List[str]] = None
    limit: Optional[int] = None

# What this dataset can actually be asked about — used to catch a plan that
# doesn't correspond to anything real before it reaches the calculation
# engine, rather than letting an unrecognized metric/field/value silently
# fall through to "total of everything" and get narrated as if meaningful.
VALID_METRICS = {"revenue", "expenses", "budget", "margin", "spend"}
# Analyses that are inherently "actuals vs budget", so they don't need the
# question to name a metric.
BUDGET_COMPARISON_ANALYSES = {
    "variance", "driver_analysis", "waterfall", "bridge",
    "completeness", "anomalies", "risk_audit", "audit",
}
FILTERABLE_FIELDS = {"department", "category", "region", "vendor", "account"}


class PlanValidationError(ValueError):
    pass


class FinanceEngine:
    def __init__(self, db: Session):
        self.db = db
        self._distinct_cache: dict = {}

    def _distinct_values(self, field: str) -> set:
        """Actual values seen in either table for a filterable field, so a
        filter can be checked against reality instead of just executed."""
        if field in self._distinct_cache:
            return self._distinct_cache[field]
        values: set = set()
        for model in (Transaction, Budget):
            if hasattr(model, field):
                col = getattr(model, field)
                values.update(v for (v,) in self.db.query(col).distinct().all() if v is not None)
        self._distinct_cache[field] = values
        return values

    def normalize(self, plan: FinancialAnalysisPlan) -> FinancialAnalysisPlan:
        """Fill in what a budget-vs-actual question implies but never states.

        "Waterfall from Budget to Actuals by department" names no metric, so the
        planner (correctly) leaves it null -- and a model that does pick one
        often picks "budget", which would compare budget against itself. Both
        mean the same thing to the person asking: actual spend against budget.
        Revenue must be asked for by name, otherwise this defaults to expenses.
        """
        if (plan.analysis or "").lower() in BUDGET_COMPARISON_ANALYSES:
            if (plan.metric or "").lower() in ("", "budget"):
                plan.metric = "expenses"
            if not plan.comparison or plan.comparison == "none":
                plan.comparison = "budget"
        return plan

    def validate(self, plan: FinancialAnalysisPlan) -> None:
        """Raise PlanValidationError when the plan can't be meaningfully
        answered from this dataset, instead of silently computing a number
        over the wrong (or no) data and letting the narrative step dress it
        up as a real answer."""
        if not plan.metric or plan.metric.lower() not in VALID_METRICS:
            raise PlanValidationError(
                "I can only analyze revenue, expenses, budget, margin, or spend from "
                "this dataset, and couldn't map your question to one of those."
            )
        for f in plan.filters or []:
            if f.value in (None, ""):
                continue
            if f.field not in FILTERABLE_FIELDS:
                raise PlanValidationError(
                    f"This dataset doesn't have a '{f.field}' field. You can filter by: "
                    f"{', '.join(sorted(FILTERABLE_FIELDS))}."
                )
            if f.operator != "equals":
                continue
            known = self._distinct_values(f.field)
            if known and str(f.value) not in known:
                raise PlanValidationError(
                    f"'{f.value}' isn't a {f.field} in this dataset. Available "
                    f"{f.field}s: {', '.join(sorted(str(v) for v in known))}."
                )

    def _get_base_df(self, metric: str) -> pl.DataFrame:
        if metric in ["budget"]:
            records = self.db.query(Budget).all()
            data = [{
                "date": b.period_start,
                "account": b.account,
                "department": b.department,
                "category": b.category,
                "region": b.region,
                "amount": b.budget_amount,
            } for b in records]
        else:
            records = self.db.query(Transaction).all()
            data = [{
                "date": t.date,
                "account": t.account,
                "department": t.department,
                "category": t.category,
                "region": t.region,
                "vendor": t.vendor,
                "amount": t.amount,
            } for t in records]
            
            if metric == "expenses":
                data = [d for d in data if d["account"].lower() == "expenses"]
            elif metric == "revenue":
                data = [d for d in data if d["account"].lower() == "revenue"]
                
        if not data:
            return pl.DataFrame(schema={"date": pl.Date, "account": pl.Utf8, "department": pl.Utf8, "category": pl.Utf8, "region": pl.Utf8, "amount": pl.Float64, "month": pl.Utf8})
        
        df = pl.DataFrame(data)
        if "date" in df.columns:
            df = df.with_columns(pl.col("date").dt.strftime("%Y-%m").alias("month"))
        return df

    def _apply_filters(self, df: pl.DataFrame, filters: List[Filter]) -> pl.DataFrame:
        if not filters:
            return df
        for f in filters:
            if f.value is None or f.value == "" or f.field not in df.columns:
                continue
            if f.operator == "equals":
                df = df.filter(pl.col(f.field) == f.value)
            elif f.operator == "not_equals":
                df = df.filter(pl.col(f.field) != f.value)
            elif f.operator == "contains":
                df = df.filter(pl.col(f.field).str.contains(str(f.value)))
            elif f.operator == "greater_than":
                df = df.filter(pl.col(f.field) > f.value)
            elif f.operator == "less_than":
                df = df.filter(pl.col(f.field) < f.value)
        return df
        
    def _apply_period(self, df: pl.DataFrame, period: Optional[Period]) -> pl.DataFrame:
        if not period or df.is_empty():
            return df
        
        from datetime import datetime, date
        
        def parse_date_str(d_str: str, is_end: bool = False) -> Optional[date]:
            if not d_str or not isinstance(d_str, str):
                return None
            d_clean = d_str.strip().lower()
            
            if "present_year" in d_clean or "current_year" in d_clean or "this_year" in d_clean or d_clean == "2026":
                return date(2026, 12, 31) if is_end else date(2026, 1, 1)
            if "last_year" in d_clean or d_clean == "2025":
                return date(2025, 12, 31) if is_end else date(2025, 1, 1)
            
            formats = ["%Y-%m-%d", "%Y-%m", "%Y/%m/%d", "%Y"]
            for fmt in formats:
                try:
                    dt = datetime.strptime(d_clean, fmt).date()
                    if fmt == "%Y" and is_end:
                        return date(dt.year, 12, 31)
                    return dt
                except ValueError:
                    continue
            return None

        try:
            start_date = parse_date_str(period.start, is_end=False)
            end_date = parse_date_str(period.end, is_end=True)
            
            if start_date and "date" in df.columns:
                df = df.filter(pl.col("date") >= start_date)
            if end_date and "date" in df.columns:
                df = df.filter(pl.col("date") <= end_date)
        except Exception:
            pass
            
        return df

    def aggregate(self, plan: FinancialAnalysisPlan) -> dict:
        df = self._get_base_df(plan.metric)
        df = self._apply_filters(df, plan.filters)
        df = self._apply_period(df, plan.period)
        
        if df.is_empty():
            return {"total": 0, "breakdown": []}
            
        total = df["amount"].sum()
        
        if plan.group_by:
            agg_df = df.group_by(plan.group_by).agg(pl.col("amount").sum())
            if "month" in plan.group_by or plan.analysis == "trend":
                agg_df = agg_df.sort("month" if "month" in agg_df.columns else plan.group_by[0])
            else:
                # Largest first. Without this a breakdown/ranking with no limit
                # came back in group_by's arbitrary order (HR listed above a
                # bigger Finance in a "which spent the most" answer).
                agg_df = agg_df.sort("amount", descending=True)
                if plan.limit:
                    agg_df = agg_df.head(plan.limit)
            return {"total": total, "breakdown": agg_df.to_dicts()}
            
        return {"total": total}

    def variance(self, plan: FinancialAnalysisPlan) -> dict:
        actuals_df = self._get_base_df(plan.metric)
        actuals_df = self._apply_filters(actuals_df, plan.filters)
        actuals_df = self._apply_period(actuals_df, plan.period)
        
        budget_df = self._get_base_df("budget")
        account = "Expenses" if plan.metric == "expenses" else "Revenue" if plan.metric == "revenue" else None
        if account:
            budget_df = budget_df.filter(pl.col("account").str.to_lowercase() == account.lower())
        budget_df = self._apply_filters(budget_df, plan.filters)
        budget_df = self._apply_period(budget_df, plan.period)
        
        grouping = plan.group_by if plan.group_by else ["department"]
        
        if actuals_df.is_empty() and budget_df.is_empty():
            return {"total_actual": 0, "total_budget": 0, "total_variance": 0, "variance_percent": 0, "drivers": []}

        actuals_agg = actuals_df.group_by(grouping).agg(pl.col("amount").alias("actual").sum()) if not actuals_df.is_empty() else pl.DataFrame(schema={**{g: pl.Utf8 for g in grouping}, "actual": pl.Float64})
        budget_agg = budget_df.group_by(grouping).agg(pl.col("amount").alias("budget").sum()) if not budget_df.is_empty() else pl.DataFrame(schema={**{g: pl.Utf8 for g in grouping}, "budget": pl.Float64})
        
        joined = actuals_agg.join(budget_agg, on=grouping, how="outer").fill_null(0.0)
        joined = joined.with_columns([
            (pl.col("actual") - pl.col("budget")).alias("variance"),
            ((pl.col("actual") - pl.col("budget")) / pl.when(pl.col("budget") == 0).then(None).otherwise(pl.col("budget"))).alias("variance_percent")
        ])
        
        total_actual = joined["actual"].sum() if "actual" in joined.columns else 0
        total_budget = joined["budget"].sum() if "budget" in joined.columns else 0
        total_var = total_actual - total_budget
        total_var_pct = (total_var / total_budget) if total_budget != 0 else 0
        
        drivers_df = joined.with_columns(pl.col("variance").abs().alias("abs_variance")).sort("abs_variance", descending=True).drop("abs_variance")
        if plan.limit:
            drivers_df = drivers_df.head(plan.limit)
            
        return {
            "total_actual": total_actual,
            "total_budget": total_budget,
            "total_variance": total_var,
            "variance_percent": total_var_pct,
            "drivers": drivers_df.to_dicts()
        }

    def waterfall(self, plan: FinancialAnalysisPlan) -> dict:
        """Calculates a bridge/waterfall starting from Budget to Actuals through drivers."""
        var_res = self.variance(plan)
        start_val = var_res["total_budget"]
        end_val = var_res["total_actual"]
        
        steps = [{"step": "Budget (Starting)", "amount": start_val, "type": "total"}]
        for d in var_res["drivers"]:
            keyName = [k for k in d.keys() if k not in ['actual', 'budget', 'variance', 'variance_percent', 'actual_amount', 'budget_amount', 'department_right']][0]
            steps.append({
                "step": d[keyName],
                "delta": d["variance"],
                "type": "positive" if d["variance"] > 0 else "negative"
            })
        steps.append({"step": "Actual (Final)", "amount": end_val, "type": "total"})
        
        return {
            "start_amount": start_val,
            "end_amount": end_val,
            "total_variance": var_res["total_variance"],
            "waterfall_steps": steps,
            "drivers": var_res["drivers"]
        }

    def completeness_and_anomalies(self, plan: FinancialAnalysisPlan) -> dict:
        """Surfaces data completeness gaps, unposted items, and statistical outliers."""
        var_res = self.variance(plan)
        drivers = var_res["drivers"]
        
        gaps = []
        anomalies = []
        
        for d in drivers:
            keyName = [k for k in d.keys() if k not in ['actual', 'budget', 'variance', 'variance_percent', 'actual_amount', 'budget_amount', 'department_right']][0]
            name = d[keyName]
            actual = d.get("actual", 0)
            budget = d.get("budget", 0)
            
            # 1. Missing / Unposted Detection (Budgeted but zero actuals)
            if budget > 5000 and actual == 0:
                gaps.append({
                    "entity": name,
                    "issue": "Missing Actuals / Unposted Transactions",
                    "budget": budget,
                    "actual": 0
                })
            # 2. Unbudgeted Spend
            elif budget == 0 and actual > 5000:
                gaps.append({
                    "entity": name,
                    "issue": "Unbudgeted Operational Spend",
                    "budget": 0,
                    "actual": actual
                })
            # 3. High Variance Anomaly (> 25% deviation)
            pct = abs(d.get("variance_percent", 0))
            if pct > 0.25 and abs(d.get("variance", 0)) > 20000:
                anomalies.append({
                    "entity": name,
                    "variance": d.get("variance", 0),
                    "variance_percent": round(pct * 100, 1),
                    "severity": "High" if pct > 0.4 else "Moderate"
                })
                
        return {
            "summary": f"Audited {len(drivers)} dimensions for data completeness and anomalies.",
            "completeness_gaps": gaps,
            "statistical_anomalies": anomalies,
            "drivers": drivers,
            "total_variance": var_res["total_variance"]
        }

    def execute(self, plan: FinancialAnalysisPlan) -> dict:
        """Router for financial analysis primitives."""
        if plan.analysis in ["completeness", "anomalies", "risk_audit", "audit"]:
            return self.completeness_and_anomalies(plan)
        elif plan.analysis in ["waterfall", "bridge"]:
            return self.waterfall(plan)
        elif plan.analysis in ["variance", "driver_analysis"] and plan.comparison == "budget":
            return self.variance(plan)
        elif plan.analysis in ["total", "breakdown", "ranking", "trend"]:
            return self.aggregate(plan)
        
        return self.aggregate(plan)

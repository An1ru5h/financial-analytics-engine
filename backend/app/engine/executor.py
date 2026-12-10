"""Schema-agnostic query executor.

Given a registered Dataset (+ its semantic Field metadata) and a live
SourceConnector, compiles an AnalysisPlan to a parameterised aggregation and
runs it. Pushdown (SQL compiled + executed in the source, only aggregates
returned) when the connector exposes a SQLAlchemy engine; otherwise a local
Polars pull path with identical output shapes.

Output dicts intentionally mirror the legacy FinanceEngine so the existing
frontend chart/table/audit rendering keeps working unchanged.
"""
import datetime
import time
import uuid
from typing import Any, List, Optional

import polars as pl
from sqlalchemy import Column, MetaData, Table, and_, func, select

from app.engine.plan import AnalysisPlan


class PlanValidationError(ValueError):
    pass


def _parse_date(s: Optional[str], is_end: bool) -> Optional[datetime.date]:
    if not s or not isinstance(s, str):
        return None
    s = s.strip()
    for fmt in ("%Y-%m-%d", "%Y/%m/%d", "%Y-%m", "%Y"):
        try:
            d = datetime.datetime.strptime(s, fmt).date()
            if fmt == "%Y":
                return datetime.date(d.year, 12, 31) if is_end else datetime.date(d.year, 1, 1)
            if fmt == "%Y-%m" and is_end:
                nxt = datetime.date(d.year + (d.month == 12), (d.month % 12) + 1, 1)
                return nxt - datetime.timedelta(days=1)
            return d
        except ValueError:
            continue
    return None


class QueryExecutor:
    def __init__(self, dataset, connector, data_source_name: str = "Data Source"):
        self.dataset = dataset
        self.connector = connector
        self.data_source_name = data_source_name
        self.fields = list(dataset.fields)
        self._by_name = {f.name: f for f in self.fields}
        self._schema = None
        cfg = getattr(connector, "_config", None)
        if isinstance(cfg, dict):
            self._schema = cfg.get("schema")

    # -- metadata helpers -------------------------------------------------
    def dimensions(self) -> List[str]:
        return [f.name for f in self.fields if f.semantic_role in ("dimension", "identifier")]

    def measures(self) -> List[str]:
        return [f.name for f in self.fields if f.semantic_role in ("measure", "target")]

    def date_fields(self) -> List[str]:
        return [f.name for f in self.fields if f.semantic_role == "date" or f.data_type == "date"]

    def target_field(self) -> Optional[str]:
        for f in self.fields:
            if f.semantic_role == "target":
                return f.name
        return None

    # -- validation -----------------------------------------------------
    def _require_field(self, name: str, what: str):
        if name not in self._by_name:
            raise PlanValidationError(
                f"{what} refers to unknown field '{name}'. "
                f"Known fields: {', '.join(sorted(self._by_name)) or '(none)'}."
            )

    def validate(self, plan: AnalysisPlan):
        if plan.measure and plan.measure != "count":
            self._require_field(plan.measure, "measure")
        # Trend buckets by month internally; any group_by the planner emitted
        # (e.g. "month" / a date_trunc expression) is ignored, not validated.
        if plan.analysis != "trend":
            for g in plan.group_by or []:
                self._require_field(g, "group_by")
        for flt in plan.filters or []:
            self._require_field(flt.field, "filter")
        if plan.date_field:
            self._require_field(plan.date_field, "date_field")
        if plan.analysis in ("variance", "driver_analysis", "waterfall", "completeness"):
            # These sum actuals against a target, so they need a real number column;
            # "count" (rows) can't be summed. A vague question ("contributors.") can
            # produce that plan; say what's missing rather than crash the query.
            if not plan.measure or plan.measure == "count":
                choices = [m for m in self.measures() if m != self.target_field()]
                raise PlanValidationError(
                    "Comparing actuals to a target needs a figure to compare"
                    + (f", for example {', '.join(choices[:3])}" if choices else "")
                    + ". Try naming it in your question.")
            tgt = plan.target_measure or self.target_field()
            if not tgt:
                raise PlanValidationError(
                    "This analysis compares actuals to a target, but no field on this "
                    "dataset is mapped with the 'target' role."
                )
            self._require_field(tgt, "target_measure")

    # -- categorical filter value checks ---------------------------------
    # Field-name validation above only confirms the *column* is real. A
    # filter like department='Legal' on a real column still silently
    # returns zero rows when "Legal" isn't an actual value — and nothing
    # downstream can tell that apart from a genuine zero, so the narrative
    # step ends up writing a confident explanation for a typo'd or
    # made-up entity. This checks equals/not_equals filters on string
    # (categorical) fields against the dataset's real values before running
    # the query, the same guardrail applied to the sample-data engine.
    def _categorical_equals_filters(self, plan: AnalysisPlan):
        for flt in plan.filters or []:
            if flt.operator not in ("equals", "not_equals") or flt.value in (None, ""):
                continue
            field = self._by_name.get(flt.field)
            if field and field.data_type == "string":
                yield flt

    def _check_filters_pushdown(self, plan: AnalysisPlan):
        tbl = self._table()
        eng = self.connector.sa_engine()
        with eng.connect() as conn:
            for flt in self._categorical_equals_filters(plan):
                col = tbl.c[flt.field]
                exists = conn.execute(select(col).where(col == flt.value).limit(1)).first()
                if exists:
                    continue
                sample = [r[0] for r in conn.execute(select(col).distinct().limit(8))]
                raise PlanValidationError(
                    f"'{flt.value}' doesn't appear as a value in '{flt.field}' for "
                    f"{self.dataset.display_name}. " + (
                        f"Some real values: {', '.join(str(s) for s in sample)}."
                        if sample else "That field has no data yet."
                    )
                )

    def _check_filters_df(self, df: pl.DataFrame, plan: AnalysisPlan):
        for flt in self._categorical_equals_filters(plan):
            if flt.field not in df.columns:
                continue
            known = set(df[flt.field].drop_nulls().to_list())
            if str(flt.value) not in {str(v) for v in known}:
                sample = sorted(str(v) for v in known)[:8]
                raise PlanValidationError(
                    f"'{flt.value}' doesn't appear as a value in '{flt.field}' for "
                    f"{self.dataset.display_name}. " + (
                        f"Some real values: {', '.join(sample)}." if sample else "That field has no data yet."
                    )
                )

    # -- SQLAlchemy Core building --------------------------------------
    def _table(self) -> Table:
        md = MetaData()
        return Table(
            self.dataset.physical_name,
            md,
            *[Column(f.name) for f in self.fields],
            schema=self._schema,
        )

    def _agg(self, tbl: Table, plan: AnalysisPlan, alias: str = "amount"):
        if plan.measure == "count" or plan.aggregation == "count":
            return func.count().label(alias)
        col = tbl.c[plan.measure]
        fn = {"sum": func.sum, "avg": func.avg, "min": func.min, "max": func.max}[plan.aggregation]
        return fn(col).label(alias)

    def _cond(self, col, op: str, value: Any):
        if op == "equals":
            return col == value
        if op == "not_equals":
            return col != value
        if op == "contains":
            return col.like(f"%{value}%")
        if op == "greater_than":
            return col > value
        if op == "less_than":
            return col < value
        if op == "in":
            return col.in_(value if isinstance(value, (list, tuple)) else [value])
        raise PlanValidationError(f"Unsupported operator: {op}")

    def _where(self, tbl: Table, plan: AnalysisPlan):
        conds = []
        for flt in plan.filters or []:
            if flt.value in (None, ""):
                continue
            conds.append(self._cond(tbl.c[flt.field], flt.operator, flt.value))
        date_field = plan.date_field or (self.date_fields()[0] if self.date_fields() else None)
        if plan.period and date_field:
            start = _parse_date(plan.period.start, is_end=False)
            end = _parse_date(plan.period.end, is_end=True)
            if start:
                conds.append(tbl.c[date_field] >= start)
            if end:
                conds.append(tbl.c[date_field] <= end)
        return conds

    def _month_expr(self, col):
        d = self.connector.dialect()
        if d == "postgresql":
            return func.to_char(func.date_trunc("month", col), "YYYY-MM")
        if d == "mysql":
            return func.date_format(col, "%Y-%m")
        if d == "sqlite":
            return func.strftime("%Y-%m", col)
        # Generic fallback: lexical prefix of the ISO date text.
        return func.substr(col, 1, 7)

    # -- compilation entry --------------------------------------------
    def _build_statement(self, plan: AnalysisPlan):
        tbl = self._table()
        conds = self._where(tbl, plan)

        if plan.analysis in ("variance", "driver_analysis", "waterfall", "completeness"):
            target = plan.target_measure or self.target_field()
            grouping = plan.group_by or (self.dimensions()[:1] or [self.fields[0].name])
            grp_cols = [tbl.c[g] for g in grouping]
            stmt = select(
                *grp_cols,
                func.sum(tbl.c[plan.measure]).label("actual"),
                func.sum(tbl.c[target]).label("budget"),
            )
            if conds:
                stmt = stmt.where(and_(*conds))
            stmt = stmt.group_by(*grp_cols)
            return stmt, grouping, "variance"

        if plan.analysis == "trend":
            date_field = plan.date_field or (self.date_fields()[0] if self.date_fields() else None)
            if not date_field:
                raise PlanValidationError("Trend analysis needs a date field on the dataset.")
            m = self._month_expr(tbl.c[date_field]).label("month")
            stmt = select(m, self._agg(tbl, plan)).select_from(tbl)
            if conds:
                stmt = stmt.where(and_(*conds))
            stmt = stmt.group_by(m).order_by(m)
            return stmt, ["month"], "aggregate"

        # total / breakdown / ranking
        grouping = plan.group_by or []
        grp_cols = [tbl.c[g] for g in grouping]
        agg = self._agg(tbl, plan)
        # select_from: count(*) names no column, so with no filter or grouping
        # the statement had no FROM at all -- "SELECT count(*)" -- which returns
        # 1 on every database. "How many transactions are there?" answered 1.
        stmt = (select(*grp_cols, agg) if grp_cols else select(agg)).select_from(tbl)
        if conds:
            stmt = stmt.where(and_(*conds))
        if grp_cols:
            stmt = stmt.group_by(*grp_cols).order_by(agg.desc())
        if plan.limit and grp_cols:
            stmt = stmt.limit(plan.limit)
        return stmt, grouping, "aggregate"

    # -- execution --------------------------------------------------
    def _run(self, stmt) -> tuple:
        eng = self.connector.sa_engine()
        started = time.perf_counter()
        opts = {}
        if self.connector.dialect() == "postgresql":
            opts = {"postgresql_readonly": True}
        with eng.connect().execution_options(**opts) as conn:
            result = conn.execute(stmt)
            rows = [dict(r._mapping) for r in result]
        duration_ms = int((time.perf_counter() - started) * 1000)
        try:
            sql_text = str(stmt.compile(eng, compile_kwargs={"literal_binds": True}))
        except Exception:
            sql_text = str(stmt.compile(eng))
        return rows, sql_text, duration_ms

    def execute(self, plan: AnalysisPlan) -> dict:
        self.validate(plan)

        if not self.connector.supports_pushdown():
            return self._execute_pull(plan)

        self._check_filters_pushdown(plan)
        stmt, grouping, kind = self._build_statement(plan)
        rows, sql_text, duration_ms = self._run(stmt)

        if kind == "variance":
            data = self._shape_variance(rows, grouping, plan)
        else:
            data = self._shape_aggregate(rows, grouping, plan)

        egressed = 0  # pushdown: only aggregate rows leave the source
        audit = {
            "execution_mode": "Direct SQL Pushdown",
            "target_warehouse": f"{self.data_source_name} ({self.connector.dialect()})",
            "dataset": self.dataset.display_name,
            "trace_id": f"SQL-{uuid.uuid4().hex[:10].upper()}",
            "timestamp": datetime.datetime.utcnow().isoformat() + "Z",
            "raw_rows_egressed": egressed,
            "summary_rows_returned": len(rows),
            "duration_ms": duration_ms,
            "audit_compliance": "Executed read-only; aggregate results only",
            **self._freshness(),
        }
        return {"data": data, "audit_metadata": audit, "pushdown_sql": sql_text}

    def _freshness(self) -> dict:
        """How old the data behind this answer is.

        Two genuinely different claims, so the audit trail says which one it is
        making instead of printing one figure for both. A staging dataset holds
        a copy that a scheduled pull wrote, so its rows are as of that pull. A
        live table is read at query time, so its rows are as of the query.

        A staging dataset with no recorded pull says so. It does not fall back
        to created_at, which would put an age in the audit trail that nothing
        measured.
        """
        # The source id is carried so a client can tell whether a sync that just
        # finished was the one behind *this* answer. Without it the only honest
        # option would be to mark every answer stale whenever anything synced.
        base = {"data_source_id": getattr(self.dataset, "data_source_id", None)}
        kind = getattr(self.dataset, "kind", None)
        if kind != "staging":
            return {**base, "data_as_of": None, "data_freshness": "read live at query time"}
        refreshed = getattr(self.dataset, "last_refreshed_at", None)
        if not refreshed:
            return {**base, "data_as_of": None, "data_freshness": "no sync recorded"}
        return {
            **base,
            "data_as_of": refreshed.isoformat() + "Z",
            "data_freshness": "last scheduled sync",
            "dataset_row_count": getattr(self.dataset, "row_count", None),
        }

    # -- pull path (Polars, for non-pushdown sources e.g. files) ----
    def _execute_pull(self, plan: AnalysisPlan) -> dict:
        started = time.perf_counter()
        needed = set(self.dimensions()) | set(self.measures()) | set(self.date_fields())
        df = self.connector.read_table(self.dataset.physical_name, columns=sorted(needed) or None)
        n_egressed = df.height
        self._check_filters_df(df, plan)

        for flt in plan.filters or []:
            if flt.value in (None, "") or flt.field not in df.columns:
                continue
            col = pl.col(flt.field)
            op = flt.operator
            if op == "equals":
                df = df.filter(col == flt.value)
            elif op == "not_equals":
                df = df.filter(col != flt.value)
            elif op == "contains":
                df = df.filter(col.cast(pl.Utf8).str.contains(str(flt.value)))
            elif op == "greater_than":
                df = df.filter(col > flt.value)
            elif op == "less_than":
                df = df.filter(col < flt.value)
            elif op == "in":
                vals = flt.value if isinstance(flt.value, (list, tuple)) else [flt.value]
                df = df.filter(col.is_in(list(vals)))

        date_field = plan.date_field or (self.date_fields()[0] if self.date_fields() else None)
        if plan.period and date_field and date_field in df.columns:
            df = df.with_columns(pl.col(date_field).cast(pl.Date, strict=False))
            start = _parse_date(plan.period.start, is_end=False)
            end = _parse_date(plan.period.end, is_end=True)
            if start:
                df = df.filter(pl.col(date_field) >= start)
            if end:
                df = df.filter(pl.col(date_field) <= end)

        duration_ms = int((time.perf_counter() - started) * 1000)

        def agg_expr(name: str):
            if plan.measure == "count" or plan.aggregation == "count":
                return pl.len().alias(name)
            fn = {
                "sum": pl.col(plan.measure).sum,
                "avg": pl.col(plan.measure).mean,
                "min": pl.col(plan.measure).min,
                "max": pl.col(plan.measure).max,
            }[plan.aggregation]
            return fn().alias(name)

        variance_like = plan.analysis in ("variance", "driver_analysis", "waterfall", "completeness")
        if variance_like:
            target = plan.target_measure or self.target_field()
            grouping = plan.group_by or (self.dimensions()[:1] or [self.fields[0].name])
            agg_df = df.group_by(grouping).agg(
                [pl.col(plan.measure).sum().alias("actual"), pl.col(target).sum().alias("budget")]
            )
            rows = agg_df.to_dicts()
            data = self._shape_variance(rows, grouping, plan)
        elif plan.analysis == "trend":
            if not date_field:
                raise PlanValidationError("Trend analysis needs a date field on the dataset.")
            tmp = df.with_columns(
                pl.col(date_field).cast(pl.Date, strict=False).dt.strftime("%Y-%m").alias("month")
            )
            agg_df = tmp.group_by("month").agg(agg_expr("amount")).sort("month")
            data = self._shape_aggregate(agg_df.to_dicts(), ["month"], plan)
        else:
            grouping = plan.group_by or []
            if grouping:
                agg_df = df.group_by(grouping).agg(agg_expr("amount")).sort("amount", descending=True)
                if plan.limit:
                    agg_df = agg_df.head(plan.limit)
                data = self._shape_aggregate(agg_df.to_dicts(), grouping, plan)
            else:
                agg_df = df.select(agg_expr("amount"))
                data = self._shape_aggregate(agg_df.to_dicts(), [], plan)

        audit = {
            "execution_mode": "Local Compute (Pull)",
            "target_warehouse": f"{self.data_source_name} (file/pull)",
            "dataset": self.dataset.display_name,
            "trace_id": f"PULL-{uuid.uuid4().hex[:10].upper()}",
            "timestamp": datetime.datetime.utcnow().isoformat() + "Z",
            "raw_rows_egressed": n_egressed,
            "summary_rows_returned": len(data.get("breakdown", data.get("drivers", []))) or 1,
            "duration_ms": duration_ms,
            "audit_compliance": "Rows pulled into Sidwell compute, aggregated locally",
            **self._freshness(),
        }
        return {"data": data, "audit_metadata": audit, "pushdown_sql": None}

    # -- output shaping (mirrors legacy FinanceEngine) --------------
    def _num(self, v):
        try:
            return float(v) if v is not None else 0.0
        except (TypeError, ValueError):
            return 0.0

    def _shape_aggregate(self, rows: List[dict], grouping: List[str], plan: AnalysisPlan) -> dict:
        if not grouping:
            total = self._num(rows[0]["amount"]) if rows else 0.0
            return {"total": total}
        breakdown = []
        total = 0.0
        for r in rows:
            amt = self._num(r.get("amount"))
            total += amt
            item = {g: r.get(g) for g in grouping}
            item["amount"] = amt
            breakdown.append(item)
        return {"total": total, "breakdown": breakdown, "analysis": plan.analysis}

    def _shape_variance(self, rows: List[dict], grouping: List[str], plan: AnalysisPlan) -> dict:
        drivers = []
        for r in rows:
            actual = self._num(r.get("actual"))
            budget = self._num(r.get("budget"))
            variance = actual - budget
            d = {g: r.get(g) for g in grouping}
            d.update(
                {
                    "actual": actual,
                    "budget": budget,
                    "variance": variance,
                    "variance_percent": (variance / budget) if budget else None,
                }
            )
            drivers.append(d)
        drivers.sort(key=lambda d: abs(d["variance"]), reverse=True)
        if plan.limit:
            drivers = drivers[: plan.limit]

        total_actual = sum(d["actual"] for d in drivers)
        total_budget = sum(d["budget"] for d in drivers)
        total_var = total_actual - total_budget
        result = {
            "total_actual": total_actual,
            "total_budget": total_budget,
            "total_variance": total_var,
            "variance_percent": (total_var / total_budget) if total_budget else 0,
            "drivers": drivers,
        }

        if plan.analysis == "waterfall":
            steps = [{"step": "Budget (Starting)", "amount": total_budget, "type": "total"}]
            key = grouping[0] if grouping else "group"
            for d in drivers:
                steps.append(
                    {
                        "step": d.get(key),
                        "delta": d["variance"],
                        "type": "positive" if d["variance"] > 0 else "negative",
                    }
                )
            steps.append({"step": "Actual (Final)", "amount": total_actual, "type": "total"})
            result.update(
                {"start_amount": total_budget, "end_amount": total_actual, "waterfall_steps": steps}
            )

        if plan.analysis == "completeness":
            key = grouping[0] if grouping else "group"
            gaps, anomalies = [], []
            for d in drivers:
                name = d.get(key)
                if d["budget"] > 5000 and d["actual"] == 0:
                    gaps.append({"entity": name, "issue": "Missing Actuals / Unposted", "budget": d["budget"], "actual": 0})
                elif d["budget"] == 0 and d["actual"] > 5000:
                    gaps.append({"entity": name, "issue": "Unbudgeted Spend", "budget": 0, "actual": d["actual"]})
                pct = abs(d["variance_percent"] or 0)
                if pct > 0.25 and abs(d["variance"]) > 20000:
                    anomalies.append(
                        {
                            "entity": name,
                            "variance": d["variance"],
                            "variance_percent": round(pct * 100, 1),
                            "severity": "High" if pct > 0.4 else "Moderate",
                        }
                    )
            result.update(
                {
                    "summary": f"Audited {len(drivers)} dimensions for completeness and anomalies.",
                    "completeness_gaps": gaps,
                    "statistical_anomalies": anomalies,
                }
            )

        return result

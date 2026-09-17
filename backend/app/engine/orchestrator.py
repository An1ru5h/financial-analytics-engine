import os
import json
import logging
import datetime
import uuid
from dotenv import load_dotenv
from openai import OpenAI
from typing import Optional
from sqlalchemy.orm import Session

from app.engine.calculations import FinanceEngine, FinancialAnalysisPlan, PlanValidationError as LegacyPlanValidationError
from app.engine.executor import QueryExecutor, PlanValidationError
from app.engine.planner import generate_plan
from app.engine.resolver import DatasetContext

# Load environment variables from .env
load_dotenv()

# OpenRouter Setup via OpenAI SDK. An explicit timeout keeps a hung upstream
# from tying up a request/worker thread indefinitely (SDK default is 10 min).
client = OpenAI(
    api_key=os.getenv("OPENROUTER_API_KEY", "mock-key-for-now"),
    base_url="https://openrouter.ai/api/v1",
    timeout=30.0,
    max_retries=1,
)

EXPLAINER_MODEL = os.getenv("SIDWELL_EXPLAINER_MODEL", "openai/gpt-4o-mini")

logger = logging.getLogger(__name__)


def _describe_legacy_sql(plan: FinancialAnalysisPlan) -> str:
    """A representative SQL sketch for the sample dataset (display only)."""
    table = "transactions" if plan.metric in ("expenses", "revenue", "spend") else "budgets"
    group = ", ".join(plan.group_by) if plan.group_by else "department"
    amount = "amount" if table == "transactions" else "budget_amount"
    where = ""
    if plan.metric in ("expenses", "revenue"):
        where = f"\nWHERE LOWER(account) = '{plan.metric}'"
    return (
        f"SELECT {group}, SUM({amount}) AS total\nFROM {table}{where}\n"
        f"GROUP BY {group}\nORDER BY total DESC"
    )


class Orchestrator:
    def __init__(self, db: Session):
        self.db = db
        self.engine = FinanceEngine(db)

    # ------------------------------------------------------------------
    # Public entry
    # ------------------------------------------------------------------
    def execute_and_explain(
        self, question: str, dataset_ctx: Optional[DatasetContext] = None
    ) -> dict:
        if dataset_ctx is None or dataset_ctx.is_legacy_financial:
            return self._run_legacy(question, dataset_ctx)
        return self._run_generic(question, dataset_ctx)

    # ------------------------------------------------------------------
    # Generic, schema-agnostic path (real connected sources)
    # ------------------------------------------------------------------
    def _run_generic(self, question: str, ctx: DatasetContext) -> dict:
        executor = QueryExecutor(
            dataset=ctx.dataset,
            connector=ctx.connector,
            data_source_name=ctx.data_source.name,
        )
        plan, used_fallback = generate_plan(executor, question)
        fallback_note = (
            " (This answer used a simplified keyword-based interpretation of "
            "your question. Please double-check it against the data below.)"
            if used_fallback
            else ""
        )
        try:
            result = executor.execute(plan)
        except PlanValidationError as e:
            return {
                "text": f"I couldn't run that against **{ctx.dataset.display_name}**: {e}{fallback_note}",
                "data": {},
                "plan": plan.model_dump(),
                "evidence": "Plan rejected before execution (schema validation).",
                "used_fallback_plan": used_fallback,
            }

        data = result["data"]
        explanation = self._explain(question, plan.model_dump(), data, ctx.dataset.display_name)
        return {
            "text": explanation + fallback_note,
            "data": data,
            "plan": plan.model_dump(),
            "pushdown_sql": result.get("pushdown_sql"),
            "audit_metadata": result["audit_metadata"],
            "evidence": (
                f"Ran a {plan.analysis} analysis on '{ctx.dataset.display_name}' "
                f"via {result['audit_metadata']['execution_mode']}."
                + (" Plan was heuristic (LLM planner unavailable)." if used_fallback else "")
            ),
            "used_fallback_plan": used_fallback,
        }

    # ------------------------------------------------------------------
    # Legacy financial path (sample transactions/budgets) — unchanged
    # ------------------------------------------------------------------
    def _sample_date_range(self) -> str:
        """The transactions table's actual min/max date, computed fresh each
        call rather than hardcoded — a hardcoded range drifts stale as more
        sample data is seeded and silently truncates unscoped questions."""
        from sqlalchemy import func
        from app.engine.calculations import Transaction

        row = self.db.query(func.min(Transaction.date), func.max(Transaction.date)).first()
        if not row or not row[0]:
            return "no transactions loaded yet"
        return f"{row[0].isoformat()} to {row[1].isoformat()}"

    def generate_query_plan(self, question: str) -> FinancialAnalysisPlan:
        response = client.beta.chat.completions.parse(
            model=os.getenv("SIDWELL_PLANNER_MODEL", "meta-llama/llama-3.1-8b-instruct"),
            messages=[
                {
                    "role": "system",
                    "content": f"""You are an enterprise financial query planner for Sidwell.
Current Context: The active fiscal year is 2026. Transactional data actually available covers {self._sample_date_range()}.

Translate the user's question into a structured FinancialAnalysisPlan.

Rules:
- Valid metrics: revenue, expenses, budget, margin, spend. If the question isn't
  actually about one of these (e.g. off-topic, or asks about a concept this
  dataset doesn't have), leave metric null — do not guess.
- Valid analyses: total, variance, growth, trend, ranking, driver_analysis, waterfall, bridge, completeness, anomalies, audit.
- Valid comparisons: budget, previous_period, none.
- Valid group_by dimensions: department, category, region, vendor, account.
- Filters: ONLY create filters when a specific entity is requested (e.g. department='Marketing' or region='US'). Do NOT add filters with empty or null values. Use the entity name exactly as the user wrote it — do not normalize or guess a different one.
- When the user asks 'by department' or 'breakdown by category', use group_by, NOT filters.
- When the user asks for a 'trend' or 'monthly trend' or 'spending over time', set analysis='trend' and group_by=['month'].
- If the user asks about a 'waterfall' or 'bridge' or walk from budget to actuals, set analysis='waterfall', comparison='budget', and set appropriate group_by (default to ['department']).
- If the user asks about 'missing data', 'unposted entries', 'anomalies', or 'risks', set analysis='completeness', comparison='budget', and set appropriate group_by (default to ['department']).
- If the user asks about variance or why expenses are over budget, set analysis='variance', comparison='budget', and set appropriate group_by (default to ['department']).
- Only set `period` when the user asks for a specific timeframe; use ISO dates
  (YYYY-MM-DD) within the available range shown above. Otherwise leave it null
  — do not default to any particular window.
""",
                },
                {"role": "user", "content": question},
            ],
            response_format=FinancialAnalysisPlan,
        )
        return response.choices[0].message.parsed

    def _run_legacy(self, question: str, ctx: Optional[DatasetContext]) -> dict:
        try:
            plan = self.generate_query_plan(question)
            try:
                self.engine.validate(plan)
            except LegacyPlanValidationError as e:
                return {
                    "text": str(e),
                    "data": {},
                    "plan": plan.model_dump(),
                    "evidence": "Plan rejected before execution — the question didn't map to this dataset.",
                }
            data = self.engine.execute(plan)
            explanation = self._explain(question, plan.model_dump_json(), data, "Sample Data")

            pushdown_sql = _describe_legacy_sql(plan)
            query_trace_id = f"SMPL-{uuid.uuid4().hex[:8].upper()}"

            return {
                "text": explanation,
                "data": data,
                "plan": plan.model_dump(),
                "pushdown_sql": pushdown_sql,
                "audit_metadata": {
                    "execution_mode": "Sample Dataset (deterministic engine)",
                    "target_warehouse": "Sample Data (Built-in)",
                    "trace_id": query_trace_id,
                    "timestamp": datetime.datetime.utcnow().isoformat() + "Z",
                    "raw_rows_egressed": 0,
                    "summary_rows_returned": len(data.get("drivers", data.get("breakdown", []))),
                    "audit_compliance": "Deterministic in-process calculation",
                },
                "evidence": f"Executed a {plan.analysis or 'total'} analysis on the sample dataset.",
            }
        except Exception as e:
            err_str = str(e).lower()
            if any(k in err_str for k in ("api_key", "mock-key", "not_found", "not found", "decommissioned", "403", "404")):
                plan = FinancialAnalysisPlan(
                    metric="expenses", analysis="variance", comparison="budget", group_by=["department"]
                )
                data = self.engine.execute(plan)
                return {
                    "text": f"Operating expenses show a variance against budget. (Mock LLM response due to API error: {e})",
                    "data": data,
                    "plan": plan.model_dump(),
                    "evidence": "Executed deterministic variance analysis.",
                }
            raise e

    # ------------------------------------------------------------------
    # Shared explanation step
    # ------------------------------------------------------------------
    def _explain(self, question: str, plan_repr, data, dataset_label: str) -> str:
        plan_str = plan_repr if isinstance(plan_repr, str) else json.dumps(plan_repr)
        explanation_prompt = f"""
        You are Sidwell, an enterprise AI data-intelligence analyst helping a finance or advisory firm
        analyze a client company's data on behalf of that client's CFO and executive team.
        Analyze the user's question using the provided deterministic query results.

        Dataset: {dataset_label}
        User's Question: {question}
        Analysis Plan Generated: {plan_str}
        Data Results: {json.dumps(data, default=str)}

        Response Structure (Executive Decision Grade):
        1. **Executive Summary & Key Drivers**: 2-3 concise bullets on what moved and the primary root causes (bold key figures and percentages).
        2. **Audit & Data Grounding**: One sentence confirming the exact source numbers and mathematical verification. If the Analysis Plan has a `period`, state the exact date range the figures cover — a reader must never have to guess whether a number is for a specific window or all available data.
        3. **Actionable Recommendation / Next Investigation**: 1-2 concrete, high-impact recommendations or a specific drill-down.

        Keep it executive-ready and free of filler. Do not paste raw JSON or full tables (the UI renders charts/tables separately).
        """
        try:
            res = client.chat.completions.create(
                model=EXPLAINER_MODEL,
                messages=[{"role": "user", "content": explanation_prompt}],
            )
            return res.choices[0].message.content
        except Exception as e:
            logger.exception("narrative generation failed for dataset=%s", dataset_label)
            return (
                f"Here are the results for **{dataset_label}**. "
                "A written narrative isn't available right now — see the chart "
                "and audit panel below for the exact figures."
            )

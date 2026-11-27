import os
import re
import json
import logging
import datetime
import uuid
from dotenv import load_dotenv
from app.core import llm
from typing import Optional
from sqlalchemy.orm import Session

from app.engine.calculations import FinanceEngine, FinancialAnalysisPlan, PlanValidationError as LegacyPlanValidationError
from app.engine.events import NULL, EventSink
from app.engine.executor import QueryExecutor, PlanValidationError
from app.engine.planner import generate_plan
from app.engine.resolver import DatasetContext
from app.engine.sidwell_prompt import build_system_prompt
from app.db import models

# Load environment variables from .env
load_dotenv()

# The AI model client and model names come from the one gateway
# (app/core/llm.py): OpenRouter, a customer-hosted model, Azure OpenAI or off.
client = llm.client
EXPLAINER_MODEL = llm.EXPLAINER_MODEL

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
    def __init__(self, db: Session, events: EventSink = NULL):
        # `events` is how this pipeline reports its progress. The default sink
        # does nothing, which is what keeps the non-streaming callers --
        # POST /api/chat/message, the public API, the MCP server -- exactly as
        # they were. See app/engine/events.py.
        self.db = db
        self.events = events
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
        plan, used_fallback = generate_plan(executor, question, events=self.events)
        fallback_note = (
            " (This answer used a simplified keyword-based interpretation of "
            "your question. Please double-check it against the data below.)"
            if used_fallback
            else ""
        )
        try:
            result = executor.execute(plan)
        except PlanValidationError as e:
            open_answer = self._run_freeform(question, ctx)
            if open_answer:
                return open_answer
            rag_answer = self._run_rag(question, ctx.data_source.org_id if ctx else None)
            if rag_answer:
                return rag_answer
            return {
                "text": f"I couldn't run that against **{ctx.dataset.display_name}**: {e}{fallback_note}",
                "data": {},
                "plan": plan.model_dump(),
                "evidence": "Plan rejected before execution (schema validation).",
                "used_fallback_plan": used_fallback,
            }

        data = result["data"]
        explanation = self._explain(
            question, plan.model_dump(), data, ctx.dataset.display_name, ctx.data_source
        )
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
            model=llm.PLANNER_MODEL,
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
- If the user asks about a 'waterfall' or 'bridge' or walk from budget to actuals, set analysis='waterfall', metric='expenses' (or 'revenue' if they say so), comparison='budget', and set appropriate group_by (default to ['department']).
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
                self.engine.normalize(plan)
                self.engine.validate(plan)
            except LegacyPlanValidationError as e:
                open_answer = self._run_freeform(question, ctx)
                if open_answer:
                    return open_answer
                org_id = ctx.data_source.org_id if ctx else None
                rag_answer = self._run_rag(question, org_id)
                if rag_answer:
                    return rag_answer
                return {
                    "text": str(e),
                    "data": {},
                    "plan": plan.model_dump(),
                    "evidence": "Plan rejected before execution — the question didn't map to this dataset.",
                }
            data = self.engine.execute(plan)
            explanation = self._explain(
                question, plan.model_dump_json(), data, "Sample Data",
                ctx.data_source if ctx else None,
            )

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
        except llm.LLMUnavailable as e:
            return {
                "text": f"Questions in plain English need the AI model, and it isn't available here: {e}",
                "data": {},
                "evidence": "No AI model configured; nothing was run.",
            }
        except Exception as e:
            # A model misconfiguration -- a missing or invalid key, or a model
            # name the provider no longer serves -- used to fall through to a
            # hardcoded expenses-vs-budget answer tagged "Mock LLM response".
            # That answered a question nobody asked and put the figures in front
            # of the user as real, on the one product whose whole promise is that
            # every number is traceable. An unusable model is now reported as an
            # unusable model, and nothing is run.
            err_str = str(e).lower()
            if any(k in err_str for k in ("api_key", "mock-key", "not_found", "not found", "decommissioned", "403", "404")):
                # The provider's message can carry the endpoint and key fragments,
                # so it goes to the log, never into the answer.
                logger.error("AI model rejected the request on the sample dataset: %s", e)
                return {
                    "text": (
                        "I couldn't answer that. The AI model this deployment is "
                        "configured to use rejected the request, which usually means "
                        "its API key is missing or invalid, or the configured model is "
                        "no longer available. Nothing was run against your data, and "
                        "no figures below come from your ledger. Whoever administers "
                        "this deployment can check which provider and models it uses "
                        "on the health endpoint."
                    ),
                    "data": {},
                    "evidence": "The AI model rejected the request; no analysis was run.",
                }
            raise e

    # ------------------------------------------------------------------
    # Shared explanation step
    # ------------------------------------------------------------------
    # ------------------------------------------------------------------
    # Open questions the planner can't express (app/engine/freeform.py)
    # ------------------------------------------------------------------
    def _freeform_tables(self, ctx: Optional[DatasetContext]):
        """(tables for the prompt, where to run, the connector, dataset rows) for this dataset.
        The built-in sample answers over both its tables (transactions and budgets)."""
        from app.engine import freeform as F

        # Never guess the organisation: without the caller's dataset there's nothing to answer from.
        if ctx is None:
            raise F.FreeformError("There's no dataset to answer from yet.")
        if ctx.is_legacy_financial:
            datasets = (self.db.query(models.Dataset)
                        .filter(models.Dataset.data_source_id == ctx.data_source.id,
                                models.Dataset.physical_name.in_(("transactions", "budgets"))).all())
        else:
            datasets = [ctx.dataset]
        kind = (ctx.data_source.kind or "").lower()
        # Customer SQL databases: push the checked query down. Everything in Sidwell's own
        # database (sample, uploads) and API sources: query an in-memory copy instead.
        pushdown = kind in ("postgres", "postgresql", "mysql") and ctx.connector.supports_pushdown()
        tables, frames = [], {}
        for d in datasets:
            fields = self.db.query(models.Field).filter(models.Field.dataset_id == d.id).all()
            name = d.physical_name if pushdown else (re.sub(r"[^A-Za-z0-9_]", "_", d.physical_name) or "data")
            if pushdown:
                sample = []
            else:
                df = ctx.connector.read_table(d.physical_name, limit=F.READ_LIMIT)
                frames[name] = df
                sample = F.to_rows(df.head(3))
            cols = [{"name": f.name, "type": f.data_type or "string", "role": f.semantic_role}
                    for f in fields if f.semantic_role != "ignore"]
            if not cols and name in frames:
                cols = [{"name": c, "type": str(t)} for c, t in zip(frames[name].columns, frames[name].dtypes)]
            tables.append(F.Table(name=name, columns=cols, sample=sample))
        label = ctx.dataset.display_name if not ctx.is_legacy_financial else "Sample Data"
        return tables, frames, pushdown, ctx, label

    def _run_freeform(self, question: str, ctx: Optional[DatasetContext]) -> Optional[dict]:
        """An answer for a question the planner couldn't map, or None to keep the planner's reply."""
        from app.engine import freeform as F

        def call(system: str, user: str) -> str:
            res = client.chat.completions.create(
                model=EXPLAINER_MODEL, temperature=0,
                messages=[{"role": "system", "content": system}, {"role": "user", "content": user}])
            return res.choices[0].message.content

        try:
            tables, frames, pushdown, ctx, label = self._freeform_tables(ctx)
            dialect = ctx.connector.sa_engine().dialect.name if pushdown else None
            note = (f"the database is {dialect}" if pushdown else
                    "the query runs on SQLite: use SQLite functions (strftime for dates, CAST for division)")
            reply = F.plan(question, tables, call, note)
            kind = reply.get("kind")
            if kind == "general" and reply.get("answer"):
                return {"text": reply["answer"] + "\n\n_General finance knowledge, not taken from your data._",
                        "data": {}, "plan": {"analysis": "general_answer"},
                        "evidence": "Answered from general knowledge; no data was queried."}
            if kind == "clarify" and reply.get("question"):
                return {"text": reply["question"], "data": {}, "plan": {"analysis": "clarify"},
                        "evidence": "The question was too open to compute; nothing was run."}
            if kind != "sql" or not reply.get("sql"):
                return None
            sql, error = reply["sql"], None
            for attempt in range(2):  # one retry, telling the model what went wrong
                try:
                    allowed = [t.name for t in tables]
                    checked = F.check_sql(sql, allowed, dialect={"postgresql": "postgres"}.get(dialect, dialect) if pushdown else "sqlite")
                    df = F.run_pushdown(checked, ctx.connector.sa_engine()) if pushdown else F.run_in_memory(checked, frames)
                    break
                except F.FreeformError as e:
                    error = str(e)
                    if attempt == 1:
                        raise
                    retry = F.plan(f"{question}\n\nYour previous query failed: {error}\nPrevious query: {sql}\n"
                                   "Write a corrected query.", tables, call, note)
                    sql = retry.get("sql") or sql
            rows = F.to_rows(df)
            data = {"table": {"title": reply.get("title"), "columns": df.columns, "rows": rows},
                    "row_count": len(rows)}
            text = self._explain(question, {"analysis": "open_query", "title": reply.get("title"), "sql": checked},
                                 {"columns": df.columns, "rows": rows[:50], "row_count": len(rows)}, label,
                                 ctx.data_source)
            return {
                "text": text, "data": data, "plan": {"analysis": "open_query", "title": reply.get("title")},
                "pushdown_sql": checked if pushdown else None,
                "evidence": f"Answered with a checked read-only query on {label}"
                            + (" in your database." if pushdown else " (run on an in-memory copy).")
                            + f" Query: {checked}",
                "audit_metadata": {
                    "execution_mode": "Open query (pushdown, read-only)" if pushdown else "Open query (in-memory)",
                    "target_warehouse": label, "trace_id": f"OPEN-{uuid.uuid4().hex[:8].upper()}",
                    "timestamp": datetime.datetime.utcnow().isoformat() + "Z",
                    "summary_rows_returned": len(rows), "query": checked,
                },
            }
        except llm.LLMUnavailable:
            return None
        except F.FreeformError as e:
            logger.info("Open question not answered: %s", e)
            return None
        except Exception:
            logger.exception("Open question failed")
            return None

    # ------------------------------------------------------------------
    # Document RAG (Harvey-like: retrieve passages, generate cited answer)
    # ------------------------------------------------------------------
    def _run_rag(self, question: str, org_id: Optional[int]) -> Optional[dict]:
        """Answer from the org's document library. Returns None if no documents
        are indexed, the LLM is unavailable, or an error occurs."""
        if org_id is None:
            return None
        from app.engine import rag as R

        def call(system: str, user: str) -> str:
            res = client.chat.completions.create(
                model=EXPLAINER_MODEL, temperature=0,
                messages=[{"role": "system", "content": system},
                          {"role": "user", "content": user}])
            return res.choices[0].message.content

        try:
            chunks = R.retrieve(self.db, org_id, question, client)
            if not chunks:
                return None
            answer_text = R.answer(question, chunks, call)
            sources = []
            seen = set()
            for c in chunks:
                key = (c.document_name, c.page_or_section)
                if key not in seen:
                    seen.add(key)
                    label = c.document_name
                    if c.page_or_section:
                        label += f" — {c.page_or_section}"
                    sources.append({"document_name": c.document_name,
                                    "page_or_section": c.page_or_section,
                                    "label": label,
                                    "score": round(c.score, 3)})
            return {
                "text": answer_text,
                "data": {"sources": sources},
                "plan": {"analysis": "document_rag"},
                "evidence": "Answered from the document library using semantic search. "
                            + "Sources: " + "; ".join(s["label"] for s in sources) + ".",
                "audit_metadata": {
                    "execution_mode": "Document RAG",
                    "target_warehouse": "Document Library",
                    "trace_id": f"RAG-{uuid.uuid4().hex[:8].upper()}",
                    "timestamp": datetime.datetime.utcnow().isoformat() + "Z",
                    "summary_rows_returned": len(chunks),
                },
            }
        except llm.LLMUnavailable:
            return None
        except Exception:
            logger.exception("Document RAG failed")
            return None

    def _explain(
        self,
        question: str,
        plan_repr,
        data,
        dataset_label: str,
        data_source: Optional[models.DataSource] = None,
    ) -> str:
        plan_str = plan_repr if isinstance(plan_repr, str) else json.dumps(plan_repr)
        user_content = f"""{question}

Dataset: {dataset_label}
Analysis Plan: {plan_str}
Data Results: {json.dumps(data, default=str)}

If the Analysis Plan has a `period`, state the exact date range the figures cover."""
        try:
            system_prompt = build_system_prompt(self.db, data_source, dataset_label)
            res = client.chat.completions.create(
                model=EXPLAINER_MODEL,
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_content},
                ],
            )
            return res.choices[0].message.content
        except Exception as e:
            logger.exception("narrative generation failed for dataset=%s", dataset_label)
            return (
                f"Here are the results for **{dataset_label}**. "
                "A written narrative isn't available right now — see the chart "
                "and audit panel below for the exact figures."
            )

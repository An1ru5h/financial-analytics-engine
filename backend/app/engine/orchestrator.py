import os
import re
import json
import logging
import datetime
import time
import uuid
from dotenv import load_dotenv
from app.core import llm
from app.core.config import settings
from typing import Optional
from sqlalchemy.orm import Session

from app.engine.calculations import FinanceEngine, FinancialAnalysisPlan, PlanValidationError as LegacyPlanValidationError
from app.engine.events import DONE, NULL, STARTED, EventSink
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



def _count_note(plan_repr) -> str:
    """When the figure is a row count, say so: "headcount in Engineering" on a
    GL was answered "72 people" -- 72 transactions, relabelled."""
    plan = plan_repr if isinstance(plan_repr, dict) else None
    if plan is None and isinstance(plan_repr, str):
        try:
            plan = json.loads(plan_repr)
        except ValueError:
            plan = None
    if not isinstance(plan, dict) or not (plan.get("measure") == "count" or plan.get("aggregation") == "count"):
        return ""
    return ("\n\nThe figures are counts of rows (records) in this dataset. Call them records or "
            "transactions. Do not describe them as people, headcount, customers or any other unit, "
            "and if the question asked for something the dataset does not record, say that plainly "
            "instead of answering with the row count.")


# The explainer gets the figures, not the table behind them. A raw result of a
# few hundred rows was ~12k tokens on its own: over a small provider's per-minute
# token limit (Groq's free tier allows 8k), so the narrative failed outright.
_PROMPT_RESULT_CHARS = 6000


def _results_for_prompt(data, limit: int = _PROMPT_RESULT_CHARS) -> str:
    """JSON for the explainer, trimmed to `limit` characters.

    Lists are cut to their leading rows and the prompt says how many were left
    out, so the model knows it is looking at part of the result and does not
    describe the part as the whole.
    """
    full = json.dumps(data, default=str)
    if len(full) <= limit:
        return full

    def trim(value, keep):
        if isinstance(value, list) and len(value) > keep:
            return value[:keep], len(value)
        return value, None

    for keep in (50, 25, 10, 5):
        omitted = {}
        if isinstance(data, list):
            out, total = trim(data, keep)
            if total:
                omitted["rows"] = total
        elif isinstance(data, dict):
            out = {}
            for k, v in data.items():
                out[k], total = trim(v, keep)
                if total:
                    omitted[k] = total
        else:
            out = data
        text = json.dumps(out, default=str)
        if len(text) <= limit:
            break
    else:
        text = text[:limit]
    note = "; ".join(f"{k}: first {keep} of {n} shown" for k, n in omitted.items())
    return text + (f"\n(Results trimmed for length -- {note}. The full result is shown to the user "
                   "below your text; do not present the rows above as the complete list.)" if note else
                   "\n(Results trimmed for length.)")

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
        self,
        question: str,
        dataset_ctx: Optional[DatasetContext] = None,
        history: Optional[list] = None,
    ) -> dict:
        if dataset_ctx is None or dataset_ctx.is_legacy_financial:
            return self._run_legacy(question, dataset_ctx, history=history or [])
        return self._run_generic(question, dataset_ctx, history=history or [])

    # ------------------------------------------------------------------
    # Generic, schema-agnostic path (real connected sources)
    # ------------------------------------------------------------------
    def _run_generic(self, question: str, ctx: DatasetContext, history: list = []) -> dict:
        executor = QueryExecutor(
            dataset=ctx.dataset,
            connector=ctx.connector,
            data_source_name=ctx.data_source.name,
        )
        plan, used_fallback = generate_plan(executor, question, events=self.events, history=history)
        fallback_note = (
            " (This answer used a simplified keyword-based interpretation of "
            "your question. Please double-check it against the data below.)"
            if used_fallback
            else ""
        )
        self.events.stage("querying", STARTED)
        started = time.perf_counter()
        try:
            result = executor.execute(plan)
        except PlanValidationError as e:
            # Rejected before anything ran, so nothing was read. The real
            # reason is reported rather than a generic failure.
            self.events.stage(
                "querying", DONE,
                ms=int((time.perf_counter() - started) * 1000),
                detail={"ran": False, "rejected_because": str(e)[:300]},
            )
            self.events.stage("fallback", STARTED,
                              detail={"because": "the plan did not fit this dataset"})
            open_answer = self._run_freeform(question, ctx)
            if open_answer:
                self.events.stage("fallback", DONE, detail={"answered_by": "freeform_sql"})
                return open_answer
            rag_answer = self._run_rag(question, ctx.data_source.org_id if ctx else None)
            if rag_answer:
                self.events.stage("fallback", DONE, detail={"answered_by": "document_rag"})
                return rag_answer
            self.events.stage("fallback", DONE, detail={"answered_by": None})
            return {
                "text": f"I couldn't run that against **{ctx.dataset.display_name}**: {e}{fallback_note}",
                "data": {},
                "plan": plan.model_dump(),
                "evidence": "Plan rejected before execution (schema validation).",
                "used_fallback_plan": used_fallback,
            }

        # Every value here is lifted straight out of the audit metadata the
        # executor already built. Nothing is estimated.
        audit = result["audit_metadata"]
        self.events.stage(
            "querying", DONE,
            ms=int((time.perf_counter() - started) * 1000),
            detail={
                "ran": True,
                "execution_mode": audit.get("execution_mode"),
                "summary_rows_returned": audit.get("summary_rows_returned"),
                "raw_rows_egressed": audit.get("raw_rows_egressed"),
            },
        )

        data = result["data"]
        self._emit_evidence(
            plan.model_dump(), data, result["audit_metadata"], result.get("pushdown_sql")
        )
        explanation = self._explainer()(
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

    def generate_query_plan(self, question: str, history: list = []) -> FinancialAnalysisPlan:
        system_content = f"""You are an enterprise financial query planner for Sidwell.
Current context: fiscal year 2026. Data available: {self._sample_date_range()}.

Translate the user's question into a structured FinancialAnalysisPlan.

FINANCIAL VOCABULARY — map these to the correct analysis:
- "over budget" / "overrun" / "unfavorable variance" / "above plan" → analysis=variance, comparison=budget
- "under budget" / "favorable" / "below plan" → analysis=variance, comparison=budget
- "explain the spike" / "what drove" / "why is X up/down" → analysis=variance or driver_analysis
- "tracking to plan" / "how are we doing vs budget" → analysis=variance, comparison=budget
- "trend" / "over time" / "monthly" / "trajectory" / "run rate" → analysis=trend, group_by=['month']
- "top N" / "biggest" / "largest" / "rank" → analysis=ranking
- "bridge" / "waterfall" / "walk from budget to actual" → analysis=waterfall, comparison=budget
- "anomalies" / "missing" / "unposted" / "audit" → analysis=completeness
- "YoY" / "year over year" / "vs last year" / "prior year" → analysis=growth, comparison=previous_period

FOLLOW-UP RESOLUTION — if the question is a follow-up (uses "it", "that", "those", "same", "also", "and what about"):
- Resolve pronouns and implicit dimensions from the prior user turn shown in the conversation history.
- Example: prior question was "Engineering Cloud spend in February" → "what about EMEA?" means same analysis but region=EMEA.

RULES:
- Valid metrics: revenue, expenses, budget, margin, spend. Leave null if off-topic.
- Valid analyses: total, variance, growth, trend, ranking, driver_analysis, waterfall, bridge, completeness, anomalies, audit.
- Valid comparisons: budget, previous_period, none.
- Valid group_by dimensions: department, category, region, vendor, account.
- Filters: ONLY when a specific entity is named. Do NOT add empty filters.
- "by department" / "breakdown by category" → group_by, NOT filters.
- Only set `period` when a specific timeframe is requested; use ISO dates within the range above.
"""
        messages = [{"role": "system", "content": system_content}]
        for h in history:
            messages.append({"role": h["role"], "content": h["content"]})
        messages.append({"role": "user", "content": question})

        response = client.beta.chat.completions.parse(
            model=llm.PLANNER_MODEL,
            messages=messages,
            response_format=FinancialAnalysisPlan,
            max_tokens=settings.LLM_PLANNER_MAX_TOKENS,
        )
        return response.choices[0].message.parsed

    def _run_legacy(self, question: str, ctx: Optional[DatasetContext], history: list = []) -> dict:
        try:
            # The sample dataset is the default for a fresh organisation, so
            # this is the path a first-time demo actually takes. It gets the
            # same stage reporting as the generic path; instrumenting only the
            # generic one would leave a demo showing no progress at all.
            self.events.stage("planning", STARTED)
            started = time.perf_counter()
            plan = self.generate_query_plan(question, history=history)
            from app.engine.planner import infer_group_by
            from app.engine.calculations import FILTERABLE_FIELDS
            infer_group_by(question, plan, sorted(FILTERABLE_FIELDS))
            self.events.stage(
                "planning", DONE,
                ms=int((time.perf_counter() - started) * 1000),
                detail={"analysis": plan.analysis, "metric": plan.metric, "used_fallback": False},
            )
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
            self.events.stage("querying", STARTED)
            started = time.perf_counter()
            data = self.engine.execute(plan)
            self.events.stage(
                "querying", DONE,
                ms=int((time.perf_counter() - started) * 1000),
                detail={
                    "ran": True,
                    "execution_mode": "Sample Dataset (deterministic engine)",
                    "summary_rows_returned": len(data.get("drivers", data.get("breakdown", []))),
                    "raw_rows_egressed": 0,
                },
            )

            # Built before the narrative, not after: the timestamp then records
            # when the figures were produced rather than when the prose
            # finished, and the audit trail can be sent to a streaming caller
            # ahead of the first word of explanation.
            pushdown_sql = _describe_legacy_sql(plan)
            query_trace_id = f"SMPL-{uuid.uuid4().hex[:8].upper()}"
            audit_metadata = {
                "execution_mode": "Sample Dataset (deterministic engine)",
                "target_warehouse": "Sample Data (Built-in)",
                "trace_id": query_trace_id,
                "timestamp": datetime.datetime.utcnow().isoformat() + "Z",
                "raw_rows_egressed": 0,
                "summary_rows_returned": len(data.get("drivers", data.get("breakdown", []))),
                "audit_compliance": "Deterministic in-process calculation",
            }
            self._emit_evidence(plan.model_dump(), data, audit_metadata, pushdown_sql)

            explanation = self._explainer()(
                question, plan.model_dump_json(), data, "Sample Data",
                ctx.data_source if ctx else None,
            )

            return {
                "text": explanation,
                "data": data,
                "plan": plan.model_dump(),
                "pushdown_sql": pushdown_sql,
                "audit_metadata": audit_metadata,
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
                "evidence": "Answered from the document library. "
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

    # Used by both explainers when the model can't produce a narrative. It is
    # always literally true: the figures are computed before the explainer
    # runs, so they and their audit trail are complete either way.
    _NARRATIVE_UNAVAILABLE = (
        "Here are the results for **{label}**. "
        "A written narrative isn't available right now — see the chart "
        "and audit panel below for the exact figures."
    )

    def _explainer(self):
        """Whichever explainer suits the caller.

        Streaming costs nothing extra when someone is listening and is pure
        overhead when nobody is, so the choice is made from the sink rather
        than from a flag threaded through every call.
        """
        return self._explain_stream if self.events.wants_tokens else self._explain

    def _emit_evidence(self, plan_dump, data, audit_metadata, pushdown_sql) -> None:
        """Send the figures and their provenance, before any prose.

        This is not a presentation trick. The explainer is the last step in the
        pipeline and writes nothing but prose, so by the time it runs the
        numbers, the plan, the SQL that was pushed down and the audit metadata
        are all final. Emitting them first is simply the order they are
        produced in -- and it means a reader has the chart and the audit trail
        in front of them before a single word is written about the figures,
        which is the right way round for a product whose claim is that every
        number can be traced.
        """
        self.events.payload("plan", plan=plan_dump)
        self.events.payload(
            "audit", audit_metadata=audit_metadata, pushdown_sql=pushdown_sql
        )
        self.events.payload("data", data=data)

    def _explain_messages(
        self,
        question: str,
        plan_repr,
        data,
        dataset_label: str,
        data_source: Optional[models.DataSource] = None,
    ) -> list:
        """The prompt pair the explainer is sent.

        Pure, and makes no model call, so the streaming and non-streaming
        explainers are sent identical prompts by construction and cannot drift
        apart as one of them is edited.
        """
        plan_str = plan_repr if isinstance(plan_repr, str) else json.dumps(plan_repr)
        user_content = f"""{question}

Dataset: {dataset_label}
Analysis Plan: {plan_str}
Data Results: {_results_for_prompt(data)}

If the Analysis Plan has a `period`, state the exact date range the figures cover.
Describe the figures only as what the Analysis Plan selects. If the question names an account, department, counterparty or period that the plan's filters and period do not restrict to, say plainly that the figures cover all of those rows, not only the one asked about -- never label an unfiltered total with the name from the question. Say this in business terms; never mention "the Analysis Plan" or its fields to the user.{_count_note(plan_repr)}"""
        return [
            {"role": "system", "content": build_system_prompt(self.db, data_source, dataset_label)},
            {"role": "user", "content": user_content},
        ]

    def _explain(
        self,
        question: str,
        plan_repr,
        data,
        dataset_label: str,
        data_source: Optional[models.DataSource] = None,
    ) -> str:
        try:
            res = client.chat.completions.create(
                model=EXPLAINER_MODEL,
                messages=self._explain_messages(
                    question, plan_repr, data, dataset_label, data_source
                ),
            )
            return res.choices[0].message.content
        except Exception:
            logger.exception("narrative generation failed for dataset=%s", dataset_label)
            return self._NARRATIVE_UNAVAILABLE.format(label=dataset_label)

    def _explain_stream(
        self,
        question: str,
        plan_repr,
        data,
        dataset_label: str,
        data_source: Optional[models.DataSource] = None,
    ) -> str:
        """Stream the narrative to self.events, and return the whole of it.

        The returned text is authoritative: it is what gets persisted and what
        the `done` event carries, so a client that accumulated deltas replaces
        its accumulation with this rather than trusting its own copy. That way
        there is one answer, not a client copy and a server copy that can
        disagree.

        For tests: the deltas come from llm.stream_text, which uses the client
        in app/core/llm.py, not the module-level `client` alias here that
        _explain uses. Patch app.core.llm.client to fake a stream.
        """
        chunks = []
        self.events.stage("explaining", STARTED)
        started = time.perf_counter()
        first_token_ms = None
        try:
            messages = self._explain_messages(
                question, plan_repr, data, dataset_label, data_source
            )
            for delta in llm.stream_text(messages, model=EXPLAINER_MODEL):
                if first_token_ms is None:
                    first_token_ms = int((time.perf_counter() - started) * 1000)
                chunks.append(delta)
                self.events.token(delta)
            if not chunks:
                raise RuntimeError("the model returned an empty narrative")
            text = "".join(chunks)
            self.events.stage(
                "explaining", DONE,
                ms=int((time.perf_counter() - started) * 1000),
                detail={"chars": len(text), "first_token_ms": first_token_ms},
            )
            return text
        except Exception:
            logger.exception("streamed narrative failed for dataset=%s", dataset_label)
            self.events.payload(
                "error",
                code="explainer_failed",
                message="The written explanation couldn't be completed.",
                retryable=True,
            )
            if chunks:
                # Real model output, cut short. Keeping it and saying so beats
                # discarding it, and the figures are unaffected either way
                # because they were computed before the explainer ran.
                return "".join(chunks) + (
                    "\n\n_The explanation stopped early. The figures "
                    "and the audit panel below are complete._"
                )
            return self._NARRATIVE_UNAVAILABLE.format(label=dataset_label)

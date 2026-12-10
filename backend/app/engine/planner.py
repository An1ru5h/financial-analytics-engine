"""Dynamic query planner.

Turns a natural-language question into an AnalysisPlan, constrained by the
selected dataset's real, registered schema (field names + semantic roles +
sampled dimension values + date range). No hard-coded business vocabulary.
"""
import re
import logging
import os
import time

import polars as pl
from app.core import llm

from app.engine.events import DONE, NULL, STARTED, EventSink
from app.engine.plan import AnalysisPlan

logger = logging.getLogger(__name__)

client = llm.client  # see app/core/llm.py
PLANNER_MODEL = llm.PLANNER_MODEL


def _profile_dataset(executor) -> dict:
    """Cheap schema profile: dimension sample values + date range."""
    # rows_sampled is reported to the caller as a stage detail. _system_prompt
    # reads only "dimensions" and "date_range", so the extra key does not
    # change the prompt the planner is sent.
    profile = {"dimensions": {}, "date_range": {}, "rows_sampled": 0}
    try:
        sample = executor.connector.read_table(executor.dataset.physical_name, limit=500)
    except Exception as e:  # pragma: no cover - network/db dependent
        logger.warning("dataset profiling skipped: %s", e)
        profile["profiled"] = False
        return profile

    profile["rows_sampled"] = sample.height
    profile["profiled"] = True
    if sample.is_empty():
        return profile

    for dim in executor.dimensions():
        if dim in sample.columns:
            try:
                uniq = sample[dim].drop_nulls().unique().to_list()
                if 0 < len(uniq) <= 25:
                    profile["dimensions"][dim] = [str(v) for v in uniq]
            except Exception:
                pass

    for dfield in executor.date_fields():
        if dfield in sample.columns:
            try:
                col = sample[dfield].cast(pl.Date, strict=False).drop_nulls()
                if len(col):
                    profile["date_range"][dfield] = [str(col.min()), str(col.max())]
            except Exception:
                pass
    return profile


def _system_prompt(executor, profile: dict) -> str:
    lines = [
        "You translate a business question into a strict AnalysisPlan for a data engine.",
        f"Dataset: {executor.dataset.display_name}",
        "",
        "Fields (name | role | type):",
    ]
    for f in executor.fields:
        lines.append(f"  - {f.name} | {f.semantic_role} | {f.data_type or 'string'}")

    if profile.get("dimensions"):
        lines.append("")
        lines.append("Sample dimension values:")
        for dim, vals in profile["dimensions"].items():
            lines.append(f"  - {dim}: {', '.join(vals[:25])}")

    if profile.get("date_range"):
        lines.append("")
        for dfield, (lo, hi) in profile["date_range"].items():
            lines.append(f"Date range of {dfield}: {lo} to {hi}")

    measures = executor.measures() or ["count"]
    dims = executor.dimensions()
    dates = executor.date_fields()
    lines += [
        "",
        "FINANCIAL VOCABULARY — map these to the correct analysis:",
        "- 'over budget' / 'overrun' / 'unfavorable' / 'above plan' → analysis='variance'",
        "- 'under budget' / 'favorable' / 'below plan' → analysis='variance'",
        "- 'explain the spike' / 'what drove' / 'why is X up/down' → analysis='variance'",
        "- 'tracking to plan' / 'vs budget' / 'vs plan' / 'vs target' → analysis='variance'",
        "- 'trend' / 'over time' / 'monthly' / 'trajectory' → analysis='trend', set date_field",
        "- 'YoY' / 'year over year' / 'vs last year' / 'prior year' → analysis='breakdown' or 'trend'",
        "- 'top N' / 'biggest' / 'rank' → analysis='ranking' with limit=N",
        "- 'waterfall' / 'bridge' → analysis='waterfall'",
        "- 'anomalies' / 'missing' / 'audit' → analysis='completeness'",
        "",
        "FOLLOW-UP RESOLUTION — if the question uses 'it', 'that', 'those', 'same', 'also',",
        "'and what about', resolve the implied subject from the prior user turn in the conversation.",
        "Example: prior='Engineering Cloud in February' + current='what about EMEA?' → filter region=EMEA, same analysis.",
        "",
        "Rules:",
        f"- `measure` must be one of: {', '.join(measures)} or \"count\".",
        f"- `group_by` entries must be dimension fields: {', '.join(dims) or '(none)'}.",
        f"- `date_field` (if used) must be one of: {', '.join(dates) or '(none)'}.",
        "- Only add `filters` for a specifically named entity; never with empty values.",
        "- 'by X' / 'breakdown by X' => group_by, not filters.",
        "- 'trend' / 'over time' / 'monthly' => analysis='trend', set date_field, "
        "and leave group_by empty (the engine buckets by month automatically).",
        "- 'top N' / 'largest' => analysis='ranking' with limit=N.",
        "- 'variance' / 'vs budget' / 'vs plan' / 'vs target' => analysis='variance'; "
        "set target_measure to the field with role 'target' if present.",
        "- 'waterfall' / 'bridge' => analysis='waterfall'. "
        "'missing data' / 'anomalies' / 'audit' => analysis='completeness'.",
        "- Only set `period` when the user asks for a specific timeframe; use ISO "
        "dates (YYYY-MM-DD) within the date range shown above. Otherwise leave it null.",
    ]
    return "\n".join(lines)


def _heuristic_plan(executor, question: str) -> AnalysisPlan:
    q = question.lower()
    measures = executor.measures()
    dims = executor.dimensions()
    dates = executor.date_fields()
    measure = measures[0] if measures else "count"
    aggregation = "sum" if measures else "count"

    if any(w in q for w in ("trend", "over time", "monthly", "trajectory", "run-rate", "run rate")) and dates:
        return AnalysisPlan(analysis="trend", measure=measure, aggregation=aggregation, date_field=dates[0])
    if executor.target_field() and any(w in q for w in ("variance", "budget", "plan", "target", "vs ")):
        if any(w in q for w in ("waterfall", "bridge")):
            return AnalysisPlan(analysis="waterfall", measure=measure, group_by=dims[:1] or None,
                                target_measure=executor.target_field())
        if any(w in q for w in ("missing", "anomal", "audit", "unposted", "completeness")):
            return AnalysisPlan(analysis="completeness", measure=measure, group_by=dims[:1] or None,
                                target_measure=executor.target_field())
        return AnalysisPlan(analysis="variance", measure=measure, group_by=dims[:1] or None,
                            target_measure=executor.target_field())
    if any(w in q for w in ("top", "largest", "biggest", "rank")):
        return AnalysisPlan(analysis="ranking", measure=measure, aggregation=aggregation,
                            group_by=dims[:1] or None, limit=5)
    if dims:
        return AnalysisPlan(analysis="breakdown", measure=measure, aggregation=aggregation, group_by=dims[:1])
    return AnalysisPlan(analysis="total", measure=measure, aggregation=aggregation)


PLANNER_ATTEMPTS = 2


def generate_plan(
    executor, question: str, events: EventSink = NULL, history: list = []
) -> tuple[AnalysisPlan, bool]:
    """Returns (plan, used_fallback). `used_fallback` is True when the LLM
    planner failed and a keyword heuristic was used instead — callers should
    surface this to the user rather than presenting the result as if the
    model understood the specific question asked."""
    # Profiling reads the live source on every single question. That is worth
    # reporting: it is real work, it is often the slowest step before the
    # model is even called, and nothing in the UI used to show it happening.
    events.stage("profiling", STARTED)
    started = time.perf_counter()
    profile = _profile_dataset(executor)
    events.stage(
        "profiling", DONE,
        ms=int((time.perf_counter() - started) * 1000),
        detail={
            "rows_sampled": profile.get("rows_sampled", 0),
            "dimensions_profiled": len(profile.get("dimensions") or {}),
            "date_fields_profiled": len(profile.get("date_range") or {}),
            # False when the source could not be read at all, which the
            # planner survives but the reader should know about.
            "profiled": bool(profile.get("profiled")),
        },
    )
    system_prompt = _system_prompt(executor, profile)

    events.stage("planning", STARTED)
    started = time.perf_counter()
    for attempt in range(1, PLANNER_ATTEMPTS + 1):
        try:
            messages = [{"role": "system", "content": system_prompt}]
            for h in history:
                messages.append({"role": h["role"], "content": h["content"]})
            messages.append({"role": "user", "content": question})
            completion = client.beta.chat.completions.parse(
                model=PLANNER_MODEL,
                messages=messages,
                response_format=AnalysisPlan,
            )
            plan = completion.choices[0].message.parsed
            if plan is None:
                raise ValueError("planner returned no parsed plan")
            infer_group_by(question, plan, getattr(executor, "dimensions", list))
            events.stage(
                "planning", DONE,
                ms=int((time.perf_counter() - started) * 1000),
                detail={"attempts": attempt, "analysis": plan.analysis, "used_fallback": False},
            )
            return plan, False
        except Exception as e:
            logger.warning("planner LLM attempt %d/%d failed: %s", attempt, PLANNER_ATTEMPTS, e)

    logger.warning("planner LLM exhausted %d attempts; using heuristic plan", PLANNER_ATTEMPTS)
    plan = _heuristic_plan(executor, question)
    infer_group_by(question, plan, getattr(executor, "dimensions", list))
    # used_fallback has always been returned to the caller and buried in a
    # parenthetical in the prose. As a stage detail it is finally visible at
    # the moment it happens: the model did not understand the question, and a
    # keyword guess was used instead.
    events.stage(
        "planning", DONE,
        ms=int((time.perf_counter() - started) * 1000),
        detail={"attempts": PLANNER_ATTEMPTS, "analysis": plan.analysis, "used_fallback": True},
    )
    return plan, True


def infer_group_by(question: str, plan, dimensions) -> None:
    """Group a ranking/breakdown by the column the question names, if the
    planner left grouping out.

    "Which department spent the most?" was planned as a ranking with no
    group_by: one overall total came back, and the explanation told the user
    to add "group_by" to the query themselves. Mutates `plan` in place.
    `dimensions` is an iterable of column names (display names also accepted).
    """
    if getattr(plan, "analysis", None) not in ("ranking", "breakdown") or getattr(plan, "group_by", None):
        return
    if callable(dimensions):  # resolved only when a grouping is actually missing
        dimensions = dimensions()
    q = f" {re.sub(r'[^a-z0-9]+', ' ', (question or '').lower())} "
    for dim in dimensions:
        if not dim:
            continue
        word = re.sub(r"[^a-z0-9]+", " ", str(dim).lower()).strip()
        forms = {word, word + "s", word + "es", word[:-1] + "ies" if word.endswith("y") else word}
        if any(f" {f} " in q for f in forms):
            plan.group_by = [dim]
            return

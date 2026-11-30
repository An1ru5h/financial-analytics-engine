"""Open questions: what the structured planner can't express.

The planner handles a fixed set of analyses (totals, breakdowns, trends,
variance ...). Anything else comes here, and the model decides which of three
it is:

- data:    it writes ONE read-only SQL query over this dataset's tables, which
           is checked (single SELECT, only these tables, no risky functions)
           and run with a row limit; the result is explained, with the SQL
           shown as evidence.
- general: a finance concept or how-to ("what is EBITDA?"), answered from
           general knowledge and labelled as not coming from the data.
- clarify: too vague to answer ("contributors."): it asks one question back.

Where the SQL runs:
- data held in Sidwell's own database (the sample data, uploaded files) is
  copied into a private in-memory SQLite database and queried there, so a
  query can never reach any other table in the app database;
- a customer's own SQL database gets the query pushed down, inside a
  read-only transaction with a statement timeout;
- API sources (QuickBooks, Xero ...) are read into memory and queried there.
"""
from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass
from typing import Callable, Dict, List, Optional

import polars as pl
import sqlglot
from sqlglot import exp

logger = logging.getLogger("sidwell.freeform")

ROW_LIMIT = 200          # rows returned to the user / the explainer
READ_LIMIT = 200_000     # rows read into memory for in-memory sources
TIMEOUT_MS = 15_000

# Functions a generated query may call. Anything else (file access, extensions,
# sleep, admin functions) is refused.
SAFE_FUNCTIONS = {
    "sum", "avg", "min", "max", "count", "round", "abs", "coalesce", "nullif", "lower", "upper", "length",
    "substr", "substring", "trim", "ltrim", "rtrim", "replace", "concat", "cast", "strftime", "date",
    "date_trunc", "extract", "year", "month", "day", "quarter", "week", "stddev", "stddev_samp", "variance",
    "median", "percentile_cont", "ceil", "ceiling", "floor", "greatest", "least", "if", "iff", "case",
    "row_number", "rank", "dense_rank", "lag", "lead", "first_value", "last_value", "ntile", "count_if",
    "string_agg", "group_concat", "date_part", "to_char", "now", "current_date", "julianday", "datediff",
    "ifnull", "nvl", "sqrt", "power", "ln", "log", "exp", "sign", "mod", "left", "right", "position",
}


class FreeformError(ValueError):
    """The question or the generated query can't be run; the message says why."""


@dataclass
class Table:
    name: str            # what the SQL calls it
    columns: List[dict]  # [{name, type, role}]
    sample: List[dict]   # a few rows, for the model


def check_sql(sql: str, allowed: List[str], dialect: Optional[str] = None) -> str:
    """Return the query (with a row limit) if it's one read-only SELECT over
    `allowed` tables using safe functions; raise FreeformError otherwise."""
    try:
        statements = [s for s in sqlglot.parse(sql, read=dialect) if s is not None]
    except Exception as e:
        raise FreeformError(f"The generated query isn't valid SQL ({str(e).splitlines()[0][:120]}).")
    if len(statements) != 1:
        raise FreeformError("Only one query can run at a time.")
    tree = statements[0]
    if not isinstance(tree, (exp.Select, exp.Union, exp.Intersect, exp.Except)):
        raise FreeformError("Only read-only SELECT queries can run.")
    for bad in (exp.Insert, exp.Update, exp.Delete, exp.Drop, exp.Create, exp.Alter, exp.Command, exp.Merge):
        if tree.find(bad):
            raise FreeformError("Only read-only SELECT queries can run.")
    ctes = {c.alias_or_name.lower() for c in tree.find_all(exp.CTE)}
    ok = {a.lower() for a in allowed}
    for t in tree.find_all(exp.Table):
        name = t.name.lower()
        if t.args.get("db") or t.args.get("catalog"):
            name = ".".join(p for p in (t.args.get("catalog") and t.catalog, t.args.get("db") and t.db, t.name) if p).lower()
        if name not in ok and name not in ctes:
            raise FreeformError(f"The query refers to '{t.sql()}', which isn't part of this dataset.")
    for f in tree.find_all(exp.Func):
        name = (f.name if isinstance(f, exp.Anonymous) else f.sql_name()).lower()
        if isinstance(f, exp.Anonymous) and name not in SAFE_FUNCTIONS:
            raise FreeformError(f"The query uses a function ({name}) that isn't allowed.")
    if isinstance(tree, exp.Select) and not tree.args.get("limit"):
        tree = tree.limit(ROW_LIMIT)
    return tree.sql(dialect=dialect)


SYSTEM = """You answer questions for a finance team about ONE dataset, described below.
Reply with JSON only, one of:
{"kind": "sql", "sql": "<one SELECT query>", "title": "<short description of what it computes>"}
{"kind": "general", "answer": "<answer>"}
{"kind": "clarify", "question": "<one short question back>"}

Use "sql" whenever the question can be answered from the dataset: any aggregation, ranking, filter,
comparison, count, average, top/bottom N, share of total, period over period, distribution.
Rules for SQL: one SELECT (WITH ... is fine); only the tables listed; quote column names exactly as
listed; {dialect_note}; never more than {limit} rows; give computed columns clear aliases.
Use "general" only for questions about finance concepts or how to do something, not about this data.
Use "clarify" when the question is too vague to know what to compute; suggest what they might mean,
using this dataset's real fields."""


def _prompt(tables: List[Table], dialect_note: str) -> str:
    parts = [SYSTEM.replace("{dialect_note}", dialect_note).replace("{limit}", str(ROW_LIMIT)), "", "Tables:"]
    for t in tables:
        cols = ", ".join(f'"{c["name"]}" {c["type"]}' + (f' ({c["role"]})' if c.get("role") else "") for c in t.columns)
        parts.append(f"- {t.name}: {cols}")
        if t.sample:
            parts.append(f"  sample rows: {json.dumps(t.sample[:3], default=str)}")
    return "\n".join(parts)


def _parse_reply(text: str) -> dict:
    m = re.search(r"\{.*\}", text or "", re.S)
    if not m:
        raise FreeformError("The model didn't return an answer I could use.")
    try:
        return json.loads(m.group(0))
    except json.JSONDecodeError:
        raise FreeformError("The model didn't return an answer I could use.")


def plan(question: str, tables: List[Table], call: Callable[[str, str], str], dialect_note: str) -> dict:
    return _parse_reply(call(_prompt(tables, dialect_note), question))


def run_in_memory(sql: str, frames: Dict[str, pl.DataFrame]) -> pl.DataFrame:
    """Load the frames into a private in-memory SQLite database (nothing else is
    in it), make it read-only, and run the query there with a time limit."""
    import sqlite3
    import time

    conn = sqlite3.connect(":memory:")
    try:
        for name, df in frames.items():
            cols = ", ".join('"' + c.replace('"', '""') + '"' for c in df.columns)
            conn.execute(f'CREATE TABLE "{name}" ({cols})')
            marks = ", ".join("?" for _ in df.columns)
            conn.executemany(f'INSERT INTO "{name}" VALUES ({marks})',
                             ([v.isoformat() if hasattr(v, "isoformat") else v for v in row] for row in df.iter_rows()))
        conn.execute("PRAGMA query_only = ON")
        deadline = time.monotonic() + TIMEOUT_MS / 1000
        conn.set_progress_handler(lambda: 1 if time.monotonic() > deadline else 0, 10_000)
        cur = conn.execute(sql)
        cols = [d[0] for d in cur.description or []]
        rows = cur.fetchmany(ROW_LIMIT)
    except Exception as e:
        raise FreeformError(f"The query couldn't run: {str(e).splitlines()[0][:200]}")
    finally:
        conn.close()
    return pl.DataFrame([dict(zip(cols, r)) for r in rows]) if rows else pl.DataFrame({c: [] for c in cols})


def run_pushdown(sql: str, engine) -> pl.DataFrame:
    """On a customer's SQL database: read-only transaction, statement timeout."""
    from sqlalchemy import text
    dialect = engine.dialect.name
    with engine.connect() as conn:
        try:
            if dialect == "postgresql":
                conn.execute(text("SET TRANSACTION READ ONLY"))
                conn.execute(text(f"SET LOCAL statement_timeout = {TIMEOUT_MS}"))
            elif dialect == "mysql":
                conn.execute(text("SET SESSION TRANSACTION READ ONLY"))
                conn.execute(text(f"SET SESSION MAX_EXECUTION_TIME = {TIMEOUT_MS}"))
            elif dialect == "sqlite":
                conn.execute(text("PRAGMA query_only = ON"))
            result = conn.execute(text(sql))
            rows = result.fetchmany(ROW_LIMIT)
            cols = list(result.keys())
        except Exception as e:
            raise FreeformError(f"The query couldn't run: {str(e).splitlines()[0][:200]}")
        finally:
            conn.rollback()
            if dialect == "sqlite":
                conn.execute(text("PRAGMA query_only = OFF"))
    return pl.DataFrame([dict(zip(cols, r)) for r in rows]) if rows else pl.DataFrame({c: [] for c in cols})


def to_rows(df: pl.DataFrame) -> List[dict]:
    return [{k: (v.isoformat() if hasattr(v, "isoformat") else v) for k, v in r.items()} for r in df.to_dicts()]

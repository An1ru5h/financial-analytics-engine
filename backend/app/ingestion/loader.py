"""Mapping-light tabular file loader.

Reads a CSV or XLSX upload into a physical table in the app-state database, so an
uploaded spreadsheet becomes a first-class queryable Dataset (a "file" source).
Column names are sanitised; types are inferred by pandas and normalised for the
semantic layer.
"""
import io
import re
from typing import List, Tuple

import pandas as pd
from sqlalchemy import inspect, text

from app.connectors.base import normalize_type

_SAFE = re.compile(r"[^a-z0-9_]+")

# Tried in order, whole-column (not per-row) so a column is parsed with one
# consistent format rather than pandas' `format="mixed"`, which infers a
# format per value and can silently disagree with itself between pandas
# versions/platforms on ambiguous strings like "05-01-2026" (see the CI
# failure this replaced: identical input parsed as a date locally but as a
# string on Linux/Python 3.11 CI runners).
_DATE_FORMATS = ("%Y-%m-%d", "%d-%m-%Y", "%m-%d-%Y", "%Y/%m/%d", "%d/%m/%Y", "%m/%d/%Y")


def _best_date_parse(series: pd.Series):
    """Return the (parsed, hit_rate) for whichever single format matches most values."""
    best_parsed, best_rate = None, 0.0
    for fmt in _DATE_FORMATS:
        parsed = pd.to_datetime(series, format=fmt, errors="coerce")
        rate = parsed.notna().mean()
        if rate > best_rate:
            best_parsed, best_rate = parsed, rate
    return best_parsed, best_rate


def sanitize_identifier(name: str, fallback: str = "col") -> str:
    s = _SAFE.sub("_", str(name).strip().lower()).strip("_")
    if not s:
        s = fallback
    if s[0].isdigit():
        s = f"_{s}"
    return s[:63]


def physical_table_name(org_id: int, base: str) -> str:
    return f"file_{org_id}_{sanitize_identifier(base, 'upload')}"[:63]


def load_tabular(
    engine, file_bytes: bytes, filename: str, table_name: str
) -> Tuple[List[dict], int]:
    lower = filename.lower()
    if lower.endswith(".csv"):
        df = pd.read_csv(io.BytesIO(file_bytes))
    elif lower.endswith((".xlsx", ".xls")):
        df = pd.read_excel(io.BytesIO(file_bytes))
    else:
        raise ValueError("Only .csv and .xlsx files are supported.")

    if df.empty or len(df.columns) == 0:
        raise ValueError("The file has no data.")

    seen = {}
    new_cols = []
    for c in df.columns:
        s = sanitize_identifier(c)
        if s in seen:
            seen[s] += 1
            s = f"{s}_{seen[s]}"
        else:
            seen[s] = 0
        new_cols.append(s)
    df.columns = new_cols

    # Best-effort date parsing for text columns that look like dates. Checked
    # via is_string_dtype rather than `dtype == object`: pandas 3.x reads CSV
    # text columns into its new default string dtype (not numpy `object`), so
    # the old equality check silently matched nothing and skipped detection
    # entirely under pandas 3.x (though a plain `object` column, e.g. from
    # pd.read_excel, still satisfies is_string_dtype too).
    date_cols = set()
    for col in df.columns:
        if pd.api.types.is_string_dtype(df[col]):
            parsed, rate = _best_date_parse(df[col])
            if rate > 0.8:
                df[col] = parsed.dt.date
                date_cols.add(col)

    with engine.begin() as conn:
        if inspect(engine).has_table(table_name):
            conn.execute(text(f'DROP TABLE "{table_name}"'))
    df.to_sql(table_name, engine, index=False)

    columns = []
    for col in df.columns:
        dtype = str(df[col].dtype)
        if col in date_cols or "datetime" in dtype:
            ntype = "date"
        elif "int" in dtype or "float" in dtype:
            ntype = "number"
        elif "bool" in dtype:
            ntype = "boolean"
        else:
            ntype = normalize_type(dtype)
        columns.append({"name": col, "type": ntype})

    return columns, len(df)

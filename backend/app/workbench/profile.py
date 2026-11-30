"""Identify what a finance file is and report data quality before analysis.

Nothing here changes the data. Every finding points at spreadsheet row numbers
(header = row 1, first data row = row 2) so a reviewer can find it.
"""
import re
from typing import Dict, List, Optional

import pandas as pd

TOLERANCE = 0.005  # half a cent
SAMPLE = 10  # row references listed per finding

_KEY_HINTS = ("account", "acct", "gl_code", "code", "cost_centre", "cost_center", "cc",
              "department", "dept", "vendor", "supplier", "customer", "entity", "region",
              "period", "invoice", "id", "number", "no")
_SUBTOTAL = re.compile(r"\b(sub\s*-?\s*total|total|grand total)\b", re.I)


def _matches(name, needle: str) -> bool:
    """Short needles ("cr", "id", "cc") must be a whole word of the column
    name, so "cr" doesn't match "description". Longer ones may be a substring
    ("account" matches "account_code")."""
    low = str(name).lower()
    tokens = [t for t in re.split(r"[^a-z0-9]+", low) if t]
    if needle in tokens or low == needle:
        return True
    return len(needle) >= 4 and needle in low


def _find(df: pd.DataFrame, *needles: str) -> Optional[str]:
    """First column (in needle priority order) whose name matches."""
    for n in needles:
        for c in df.columns:
            if _matches(c, n):
                return c
    return None


def _row_refs(index) -> List[int]:
    return [int(i) + 2 for i in list(index)[:SAMPLE]]


def column_types(df: pd.DataFrame) -> Dict[str, str]:
    out = {}
    for c in df.columns:
        s = df[c]
        if pd.api.types.is_bool_dtype(s):
            out[c] = "boolean"
        elif pd.api.types.is_numeric_dtype(s):
            out[c] = "number"
        elif pd.api.types.is_datetime64_any_dtype(s):
            out[c] = "date"
        else:
            non_null = s.dropna()
            if len(non_null) and all(hasattr(v, "year") and hasattr(v, "month") for v in non_null.head(50)):
                out[c] = "date"
            elif len(non_null) and _looks_iso_date(non_null):
                # Uploaded dates come back from the app DB as 'YYYY-MM-DD' text.
                out[c] = "date"
            else:
                out[c] = "string"
    return out


def _looks_iso_date(s: pd.Series) -> bool:
    sample = s.astype(str).head(200)
    parsed = pd.to_datetime(sample.str.slice(0, 10), format="%Y-%m-%d", errors="coerce")
    return parsed.notna().mean() > 0.8


def measure_columns(df: pd.DataFrame) -> List[str]:
    """Numeric columns that hold amounts, not codes. An integer column named
    like a key (account 6100, cost centre 20) is a code: summing it is meaningless."""
    keys = set(key_candidates(df))
    return [c for c, t in column_types(df).items() if t == "number" and c not in keys]


def identify(df: pd.DataFrame) -> dict:
    """Best guess at the file type, with the columns that drove the guess."""
    types = column_types(df)
    numeric = measure_columns(df)
    debit, credit = _find(df, "debit", "dr"), _find(df, "credit", "cr_amount", "cr")
    account = _find(df, "account", "acct", "gl_code")
    date = next((c for c, t in types.items() if t == "date"), None) or _find(df, "date", "period")
    budget = _find(df, "budget", "forecast", "plan")
    balance = _find(df, "balance", "closing", "ytd")
    mapping = _find(df, "mapping", "fs_line", "report_line", "line_item", "category", "group", "region")
    vendor = _find(df, "vendor", "supplier", "payee")
    customer = _find(df, "customer", "client", "debtor")
    invoice = _find(df, "invoice", "inv_no", "bill")

    def kind(name, *cols, confidence="medium"):
        used = [c for c in cols if c]
        return {"kind": name, "confidence": confidence, "based_on": used}

    if account and debit and credit and date:
        return kind("GL detail", account, debit, credit, date, confidence="high")
    if account and ((debit and credit) or balance) and not date:
        return kind("Trial balance", account, debit, credit, balance, confidence="high")
    if budget and numeric:
        return kind("Budget / forecast", budget, account, date)
    if vendor and invoice:
        return kind("AP ledger", vendor, invoice)
    if customer and invoice:
        return kind("AR ledger", customer, invoice)
    if (account or mapping) and not numeric:
        return kind("Mapping table", account, mapping)
    if account and date and numeric:
        return kind("GL detail", account, date, numeric[0], confidence="medium")
    if date and numeric:
        return kind("Transaction detail", date, numeric[0], confidence="low")
    return kind("Unrecognised table", confidence="low")


def key_candidates(df: pd.DataFrame) -> List[str]:
    """Columns that look like join keys: named like one, or mostly distinct text/integers."""
    types = column_types(df)
    out = []
    for c in df.columns:
        named = any(_matches(c, h) for h in _KEY_HINTS)
        is_float_measure = types[c] == "number" and not pd.api.types.is_integer_dtype(df[c])
        if named and not is_float_measure:
            out.append(c)
    return out


def _numeric_like_text(s: pd.Series) -> int:
    """How many text values look like numbers with formatting (1,200 / (300) / $5)."""
    vals = s.dropna().astype(str)
    if vals.empty:
        return 0
    pat = re.compile(r"^\(?-?[$€£]?\s?[\d,]+(\.\d+)?\)?$")
    return int(vals.str.strip().str.match(pat).sum())


def quality(df: pd.DataFrame, identity: Optional[dict] = None) -> List[dict]:
    """Data-quality findings. status: ok | warn | fail."""
    identity = identity or identify(df)
    types = column_types(df)
    findings: List[dict] = []

    def add(check, status, detail, rows=None, **extra):
        findings.append({"check": check, "status": status, "detail": detail,
                         "rows": rows or [], **extra})

    # Blank rows
    blank = df.index[df.isna().all(axis=1)]
    add("Blank rows", "warn" if len(blank) else "ok",
        f"{len(blank)} completely blank rows." if len(blank) else "No blank rows.", _row_refs(blank))

    # Exact duplicates (all columns equal)
    dup_mask = df.duplicated(keep=False) & ~df.isna().all(axis=1)
    dup = df.index[dup_mask]
    add("Duplicate rows", "warn" if len(dup) else "ok",
        f"{len(dup)} rows are exact duplicates of another row. They may be genuine; check before removing."
        if len(dup) else "No exact duplicate rows.", _row_refs(dup))

    # Subtotal / total rows that would double count
    text_cols = [c for c, t in types.items() if t == "string"]
    sub_mask = pd.Series(False, index=df.index)
    for c in text_cols:
        sub_mask |= df[c].astype(str).str.contains(_SUBTOTAL, na=False)
    sub = df.index[sub_mask]
    add("Subtotal rows", "warn" if len(sub) else "ok",
        f"{len(sub)} rows look like subtotals or totals. Including them would double count."
        if len(sub) else "No subtotal or total rows found.", _row_refs(sub))

    # Debits vs credits
    debit, credit = _find(df, "debit"), _find(df, "credit")
    if debit and credit and types.get(debit) == "number" and types.get(credit) == "number":
        d, c = float(df[debit].fillna(0).sum()), float(df[credit].fillna(0).sum())
        diff = round(d - c, 2)
        add("Debits equal credits", "ok" if abs(diff) <= TOLERANCE else "fail",
            f"Debits {d:,.2f} vs credits {c:,.2f}; difference {diff:,.2f}.",
            debit_total=round(d, 2), credit_total=round(c, 2), difference=diff)
    elif identity["kind"] in ("Trial balance", "GL detail"):
        amt = _find(df, "amount", "balance", "net", "value")
        if amt and types.get(amt) == "number":
            net = round(float(df[amt].fillna(0).sum()), 2)
            add("Nets to zero", "ok" if abs(net) <= TOLERANCE else "fail",
                f"Signed '{amt}' column nets to {net:,.2f}"
                + ("." if abs(net) <= TOLERANCE else ". A balanced ledger should net to zero."),
                difference=net)

    # Currencies
    cur = _find(df, "currency", "ccy")
    if cur:
        vals = sorted(str(v) for v in df[cur].dropna().unique())
        add("Currencies", "warn" if len(vals) > 1 else "ok",
            f"{len(vals)} currencies: {', '.join(vals[:10])}. Convert only with supplied rates."
            if len(vals) > 1 else f"Single currency: {vals[0] if vals else 'none'}.",
            currencies=vals)

    # Missing periods
    dcol = next((c for c, t in types.items() if t == "date"), None)
    if dcol:
        dates = pd.to_datetime(df[dcol], errors="coerce").dropna()
        if len(dates):
            months = dates.dt.to_period("M")
            present = set(months.unique())
            full = pd.period_range(months.min(), months.max(), freq="M")
            missing = [str(p) for p in full if p not in present]
            add("Missing periods", "warn" if missing else "ok",
                f"No rows for {', '.join(missing[:12])}." if missing
                else f"Every month from {months.min()} to {months.max()} has rows.",
                period_start=str(months.min()), period_end=str(months.max()), missing=missing)
        bad = df.index[df[dcol].notna() & pd.to_datetime(df[dcol], errors="coerce").isna()]
        if len(bad):
            add("Unparseable dates", "warn", f"{len(bad)} values in '{dcol}' aren't valid dates.", _row_refs(bad))

    # Numbers stored as text
    for c in text_cols:
        n = _numeric_like_text(df[c])
        non_null = int(df[c].notna().sum())
        if non_null and n / non_null > 0.8:
            add("Numbers stored as text", "warn",
                f"'{c}' holds numbers as text (e.g. with commas, brackets or currency symbols). "
                "Totals will skip it until it's converted.", column=c)

    # Null keys
    for k in key_candidates(df):
        nulls = df.index[df[k].isna()]
        if len(nulls):
            add("Blank key values", "warn", f"{len(nulls)} rows have no '{k}'. They can't be matched in a join.",
                _row_refs(nulls), column=k)

    return findings


def profile(df: pd.DataFrame) -> dict:
    identity = identify(df)
    types = column_types(df)
    findings = quality(df, identity)
    numeric_totals = {c: round(float(df[c].fillna(0).sum()), 2) for c in measure_columns(df)}
    return {
        "identity": identity,
        "rows": int(len(df)),
        "columns": [{"name": c, "type": types[c]} for c in df.columns],
        "key_candidates": key_candidates(df),
        "numeric_totals": numeric_totals,
        "quality": findings,
        "quality_status": "fail" if any(f["status"] == "fail" for f in findings)
        else "warn" if any(f["status"] == "warn" for f in findings) else "ok",
    }


def signature(df: pd.DataFrame) -> List[dict]:
    """Column structure, used to detect when a recipe's input has changed."""
    types = column_types(df)
    return [{"name": c, "type": types[c]} for c in df.columns]

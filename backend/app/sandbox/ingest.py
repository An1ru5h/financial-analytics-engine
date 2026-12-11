"""Read the four sandbox files into one shape: GL lines, bank lines, budget,
reported figures. Reuses the close module's tolerant CSV/XLSX helpers.

Every reader returns (data, issues, preview). An entity column is optional:
without one, everything belongs to a single entity called "Company"."""
from __future__ import annotations

import re
from collections import defaultdict
from datetime import date, timedelta
from typing import Dict, List, Optional, Tuple

from app.close.uploads import (UploadError, _guess, _headers, _norm, find_header, header_month, parse_dates,
                               parse_money, read_grid)

SINGLE_ENTITY = "Company"
PNL_TYPES = {"income": "Revenue", "other_income": "Revenue", "cogs": "COGS",
             "expense": "Operating expenses", "other_expense": "Operating expenses"}
CREDIT_NATURAL = {"income", "other_income", "liability", "payable", "equity"}
GROUP_NAMES = {"total", "group", "consolidated", "all entities"}
FIGURES = ["Revenue", "COGS", "Gross margin", "Operating expenses", "Net profit", "Closing cash"]


def quarter_bounds(quarter: str) -> Tuple[date, date, List[str]]:
    """'2026-Q4' -> (2026-10-01, 2026-12-31, ['2026-10', '2026-11', '2026-12'])."""
    m = re.fullmatch(r"(20\d\d)-Q([1-4])", quarter or "")
    if not m:
        raise UploadError(f"Quarter should look like 2026-Q4, not {quarter!r}.")
    y, q = int(m.group(1)), int(m.group(2))
    first = 3 * q - 2
    start = date(y, first, 1)
    end = (date(y + (q == 4), 1 if q == 4 else first + 3, 1)) - timedelta(days=1)
    return start, end, [f"{y}-{first + i:02d}" for i in range(3)]


def _issue(level: str, message: str) -> dict:
    return {"level": level, "message": message}


def _missing(message: str, headers: List[str]) -> UploadError:
    """A missing-column error that also says which headings were found, so the
    user can see whether the wrong row was read as the header or a column is
    simply named differently."""
    shown = [h for h in headers if not h.startswith("Column ")][:12]
    found = ", ".join(shown) if shown else "none (check the headings are in one row above the data)"
    return UploadError(f"{message} Column headings found: {found}.")


def _month_labels(months: List[str]) -> List[str]:
    return [date(int(m[:4]), int(m[5:]), 1).strftime("%b %Y") for m in months]


# --- which column is which ------------------------------------------------------------------
# One table for the server's readers and the browser's masking (served by
# GET /api/sandbox/masking-rules), so the two can't disagree about which
# column holds the counterparty or the memo. Patterns are in order of
# preference and are matched against the lower-cased heading.

def _c(*patterns: str, exclude: Tuple[str, ...] = ()) -> dict:
    return {"patterns": list(patterns), "exclude": list(exclude)}


COLUMN_HINTS: Dict[str, dict] = {
    "gl": {
        "keywords": ["date", "account", "debit", "credit", "amount", "memo"],
        "columns": {
            "date": _c(r"^(txn |transaction |posting )?date$", r"date"),
            "entity": _c(r"^entity$", r"subsidiary", r"company", r"business unit", r"^entity"),
            "code": _c(r"account (code|number|no)", r"^(gl )?code$", r"^acct ?(no|#)"),
            "account": _c(r"^account( name)?$", r"account name", r"^account$", r"gl account",
                          exclude=(r"code|number|type",)),
            "type": _c(r"account type", r"^type$", exclude=(r"txn|transaction",)),
            "txn_type": _c(r"txn type", r"transaction type", r"^type$", exclude=(r"account",)),
            "doc": _c(r"doc(ument)? (number|no|#)", r"^num(ber)?$", r"reference", r"^ref"),
            "counterparty": _c(r"counterparty", r"^name$", r"customer|supplier|vendor|payee", r"contact"),
            "memo": _c(r"memo", r"description", r"narration", r"details"),
            "debit": _c(r"^debit", r"\bdr\b"),
            "credit": _c(r"^credit", r"\bcr\b"),
            "amount": _c(r"^amount$", r"amount", r"^value$"),
        },
    },
    "bank": {
        "keywords": ["date", "description", "debit", "credit", "amount", "balance"],
        "columns": {
            "date": _c(r"^(transaction |posting )?date$", r"date", exclude=(r"value date",)),
            "entity": _c(r"^entity$", r"subsidiary", r"company"),
            "account": _c(r"^account$", r"account (name|number)"),
            "description": _c(r"description", r"narrative", r"details", r"memo", r"reference"),
            "debit": _c(r"^debit", r"withdrawal", r"money out", r"paid out"),
            "credit": _c(r"^credit", r"deposit", r"money in", r"paid in"),
            "amount": _c(r"^amount$", r"amount", exclude=(r"balance",)),
            "balance": _c(r"running balance", r"^balance$", r"balance"),
        },
    },
}


def _columns(headers: List[str], kind: str) -> Dict[str, Optional[str]]:
    return {name: _guess(headers, tuple(c["patterns"]), exclude=tuple(c["exclude"]))
            for name, c in COLUMN_HINTS[kind]["columns"].items()}


def _table(content: bytes, filename: str, keywords: Tuple[str, ...]):
    grid = read_grid(content, filename)
    h = find_header(grid, keywords)
    headers = _headers(grid[h])
    rows = [dict(zip(headers, r)) for r in grid[h + 1:] if any(c for c in r)]
    if not rows:
        raise UploadError("Found a header row but no data under it.")
    return headers, rows


def _entity(row: dict, col: Optional[str]) -> str:
    if not col:
        return SINGLE_ENTITY
    return (row.get(col) or "").strip() or SINGLE_ENTITY


def normalise_type(raw: str, code: str = "", name: str = "") -> str:
    t = (raw or "").lower()
    n = (name or "").lower()
    if t:
        if "bank" in t or t == "cash":
            return "bank"
        if "receivable" in t:
            return "receivable"
        if "payable" in t:
            return "payable"
        if "cost of" in t or "cogs" in t or "direct cost" in t:
            return "cogs"
        if "other income" in t:
            return "other_income"
        if "income" in t or "revenue" in t or "sales" in t:
            return "income"
        if "other expense" in t:
            return "other_expense"
        if "expense" in t:
            return "expense"
        if "equity" in t:
            return "equity"
        if "liabilit" in t:
            return "liability"
        if "asset" in t or "inventory" in t:
            return "asset"
    if re.search(r"\b(bank|cash at|cheque|operating account)\b", n):
        return "bank"
    digit = (code or "").strip()[:1]
    return {"1": "asset", "2": "liability", "3": "equity", "4": "income", "5": "cogs",
            "6": "expense", "7": "expense", "8": "other_income", "9": "other_expense"}.get(digit, "expense")


# --- general ledger -----------------------------------------------------------------------

GL_KEYWORDS = tuple(COLUMN_HINTS["gl"]["keywords"])


def read_gl(content: bytes, filename: str, quarter: str) -> Tuple[dict, List[dict], dict]:
    start, end, months = quarter_bounds(quarter)
    headers, rows = _table(content, filename, GL_KEYWORDS)
    col = _columns(headers, "gl")
    issues: List[dict] = []
    if not col["date"] or not (col["account"] or col["code"]):
        raise _missing("The general ledger needs a Date column and an Account (or Account Code) column.", headers)
    if not (col["debit"] and col["credit"]) and not col["amount"]:
        raise _missing("The general ledger needs Debit and Credit columns, or one Amount column.", headers)
    if not (col["debit"] and col["credit"]):
        issues.append(_issue("warning", f"Read '{col['amount']}' as debit-positive (credits negative)."))
    if not col["entity"]:
        issues.append(_issue("info", "No entity column: everything is treated as one entity."))
    if not col["type"]:
        issues.append(_issue("warning", "No account type column: types were guessed from account codes and names."))

    dates, note = parse_dates([r.get(col["date"], "") for r in rows], start, end + timedelta(days=31))
    if note:
        issues.append(_issue("info", note))
    used = {c for c in col.values() if c}
    lines, skipped = [], 0
    for i, (r, d) in enumerate(zip(rows, dates)):
        if d is None:
            skipped += 1
            continue
        code = (r.get(col["code"]) or "").strip() if col["code"] else ""
        name = (r.get(col["account"]) or "").strip() if col["account"] else code
        atype = normalise_type(r.get(col["type"], "") if col["type"] else "", code, name)
        if col["debit"] and col["credit"]:
            dr = parse_money(r.get(col["debit"])) or 0.0
            cr = parse_money(r.get(col["credit"])) or 0.0
        else:
            amt = parse_money(r.get(col["amount"])) or 0.0
            dr, cr = (amt, 0.0) if amt >= 0 else (0.0, -amt)
        natural = (cr - dr) if atype in CREDIT_NATURAL else (dr - cr)
        ent = _entity(r, col["entity"])
        doc = (r.get(col["doc"]) or "").strip() if col["doc"] else ""
        line_id = f"GL{i + 1:05d}"
        lines.append({
            "line_id": line_id,
            "txn_id": f"{ent}|{doc}" if doc else f"{ent}|{line_id}",
            "date": d.isoformat(),
            "month": d.strftime("%Y-%m"),
            "entity": ent,
            "account_code": code,
            "account_name": name or code,
            "account_key": code or _norm(name),
            "account_type": atype,
            "section": PNL_TYPES.get(atype),
            "txn_type": (r.get(col["txn_type"]) or "").strip() if col["txn_type"] else "",
            "doc": doc,
            "counterparty": (r.get(col["counterparty"]) or "").strip() if col["counterparty"] else "",
            "memo": (r.get(col["memo"]) or "").strip() if col["memo"] else "",
            "amount": round(natural, 2),
            "extra": {h: r.get(h, "") for h in headers if h not in used and r.get(h)},
        })
    if skipped:
        issues.append(_issue("warning", f"{skipped} rows had no readable date and were left out."))
    if not any(l["month"] in months for l in lines):
        raise UploadError(f"No ledger rows are dated in {quarter} ({start:%d %b %Y} to {end:%d %b %Y}). "
                          "Check the quarter you picked, or that the Date column holds real dates.")
    entities = sorted({l["entity"] for l in lines})
    preview = {"columns": {k: v for k, v in col.items()}, "rows_read": len(lines), "entities": entities,
               "extra_columns": [h for h in headers if h not in used]}
    return {"lines": lines, "entities": entities}, issues, preview


# --- bank statement -------------------------------------------------------------------------

BANK_KEYWORDS = tuple(COLUMN_HINTS["bank"]["keywords"])


def read_bank(content: bytes, filename: str, quarter: str) -> Tuple[dict, List[dict], dict]:
    start, end, _ = quarter_bounds(quarter)
    headers, rows = _table(content, filename, BANK_KEYWORDS)
    col = _columns(headers, "bank")
    if not col["date"] or not ((col["debit"] and col["credit"]) or col["amount"]):
        raise _missing("The bank statement needs a Date column and either Debit and Credit columns or one Amount column.", headers)
    issues: List[dict] = []
    dates, note = parse_dates([r.get(col["date"], "") for r in rows], start, end)
    if note:
        issues.append(_issue("info", note))
    ent_col = col["entity"]
    lines: List[dict] = []
    balances: Dict[str, dict] = defaultdict(lambda: {"opening": None, "closing": None})
    for i, (r, d) in enumerate(zip(rows, dates)):
        if d is None:
            continue
        ent = _entity(r, ent_col)
        if col["debit"] and col["credit"]:
            dr, cr = parse_money(r.get(col["debit"])), parse_money(r.get(col["credit"]))
            amount = None if dr is None and cr is None else (cr or 0.0) - (dr or 0.0)
        else:
            amount = parse_money(r.get(col["amount"]))
        bal = parse_money(r.get(col["balance"])) if col["balance"] else None
        b = balances[ent]
        if not amount:
            if bal is not None and b["opening"] is None:
                b["opening"] = bal
            continue
        if b["opening"] is None and bal is not None:
            b["opening"] = round(bal - amount, 2)
        if bal is not None:
            b["closing"] = bal
        lines.append({"id": f"BK{i + 1:05d}", "date": d.isoformat(), "entity": ent,
                      "description": (r.get(col["description"]) or "").strip() if col["description"] else "",
                      "amount": round(amount, 2)})
    if not lines:
        raise UploadError("No bank lines with an amount were found.")
    if not col["balance"]:
        issues.append(_issue("warning", "No balance column: the reconciliation can match lines but can't check the closing balance."))
    preview = {"columns": col, "rows_read": len(lines), "entities": sorted({l["entity"] for l in lines})}
    return {"lines": lines, "balances": dict(balances)}, issues, preview


# --- budget -------------------------------------------------------------------------------

BUDGET_KEYWORDS = ("account", "budget", "entity", "code")


def read_budget(content: bytes, filename: str, quarter: str) -> Tuple[dict, List[dict], dict]:
    _, _, months = quarter_bounds(quarter)
    year = int(months[0][:4])
    headers, rows = _table(content, filename, BUDGET_KEYWORDS)
    month_cols = {h: header_month(h, year) for h in headers}
    month_cols = {h: m for h, m in month_cols.items() if m in months}
    col = {
        "entity": _guess(headers, (r"^entity$", r"subsidiary", r"company")),
        "code": _guess(headers, (r"account (code|number|no)", r"^(gl )?code$")),
        "account": _guess(headers, (r"^account( name)?$", r"account name", r"line item", r"category", r"^name$"),
                          exclude=(r"code|number|type",), taken=tuple(month_cols)),
        "month": _guess(headers, (r"^month$", r"period"), taken=tuple(month_cols)),
        "amount": _guess(headers, (r"^budget$", r"budget", r"^amount$", r"amount"), taken=tuple(month_cols)),
    }
    if not (col["account"] or col["code"]):
        raise _missing("The budget needs an Account Name (or Account Code) column.", headers)
    if not month_cols and not (col["month"] and col["amount"]):
        raise _missing(f"The budget needs one column per month of the quarter (for example {', '.join(_month_labels(months))}), "
                       "or Month and Amount columns.", headers)
    out: Dict[Tuple[str, str, str], float] = defaultdict(float)
    names: Dict[str, str] = {}
    for r in rows:
        code = (r.get(col["code"]) or "").strip() if col["code"] else ""
        name = (r.get(col["account"]) or "").strip() if col["account"] else code
        if not (code or name) or _norm(name) in ("total", "net profit", "gross margin"):
            continue
        key = code or _norm(name)
        names[key] = name or code
        ent = _entity(r, col["entity"])
        if month_cols:
            for h, m in month_cols.items():
                v = parse_money(r.get(h))
                if v:
                    out[(ent, key, m)] += v
        else:
            m = header_month(r.get(col["month"], ""), year)
            v = parse_money(r.get(col["amount"]))
            if m in months and v:
                out[(ent, key, m)] += v
    issues = [] if out else [_issue("error", f"No budget amounts were found for {', '.join(_month_labels(months))}.")]
    preview = {"columns": {**col, "months": list(month_cols)}, "rows_read": len(out)}
    return {"amounts": {f"{e}||{k}||{m}": round(v, 2) for (e, k, m), v in out.items()}, "names": names}, issues, preview


# --- reported figures -----------------------------------------------------------------------

REPORTED_KEYWORDS = ("revenue", "month", "profit", "entity", "cash")
FIGURE_PATTERNS = {
    "Revenue": (r"^revenue$", r"revenue", r"^sales$", r"turnover"),
    "COGS": (r"^cogs$", r"cost of (sales|goods)", r"cogs", r"direct cost"),
    "Gross margin": (r"gross (margin|profit)",),
    "Operating expenses": (r"operating exp", r"^opex$", r"overheads", r"expenses"),
    "Net profit": (r"net (profit|income)", r"^profit$", r"net result"),
    "Closing cash": (r"closing cash", r"cash", r"bank balance"),
}


def read_reported(content: bytes, filename: str, quarter: str) -> Tuple[dict, List[dict], dict]:
    _, _, months = quarter_bounds(quarter)
    year = int(months[0][:4])
    headers, rows = _table(content, filename, REPORTED_KEYWORDS)
    col = {"entity": _guess(headers, (r"^entity$", r"subsidiary", r"company")),
           "month": _guess(headers, (r"^month$", r"period", r"date"))}
    taken = tuple(c for c in col.values() if c)
    figs = {}
    for fig, pats in FIGURE_PATTERNS.items():
        h = _guess(headers, pats, exclude=(r"gross",) if fig in ("Revenue", "Net profit") else (), taken=taken)
        if h:
            figs[fig] = h
            taken += (h,)
    if not col["month"] or not figs:
        raise _missing("The reported figures need a Month column and at least one figure column such as Revenue or Net profit.", headers)
    out: Dict[str, Dict[str, float]] = {}
    group: Dict[str, Dict[str, float]] = {}
    for r in rows:
        m = header_month(r.get(col["month"], ""), year)
        if m not in months:
            continue
        ent = _entity(r, col["entity"])
        target = group if ent.lower() in GROUP_NAMES else out
        key = m if target is group else f"{ent}||{m}"
        target[key] = {fig: v for fig, h in figs.items() if (v := parse_money(r.get(h))) is not None}
    issues = [] if out or group else [_issue("error", f"No reported figures were found for {', '.join(_month_labels(months))}. "
                                               "The Month column should hold months like 'Oct 2026'.")]
    missing = [f for f in FIGURES if f not in figs]
    if missing:
        issues.append(_issue("info", f"Not in the file, so not compared: {', '.join(missing)}."))
    preview = {"columns": {**col, **figs}, "rows_read": len(out) + len(group)}
    return {"by_entity": out, "group": group, "figures": list(figs)}, issues, preview


READERS = {"gl": read_gl, "bank": read_bank, "budget": read_budget, "reported": read_reported}

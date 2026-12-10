"""Read a customer's own bank statement and budget files for a close.

Both arrive as CSV or Excel files in whatever shape the bank or planning tool
exports. Each reader:

1. finds the header row (exports often start with a few lines of preamble),
2. guesses which column is which, and accepts the user's corrections,
3. parses dates and money the way banks and spreadsheets write them,
4. returns the parsed input in the same shape as the generated demo inputs in
   `inputs.py`, plus a list of issues. An `error` issue means the file can't
   be used as mapped; a `warning` is something the user should know about.

Nothing here touches the database. The API previews a file with these
readers, and saves the result on the close period once the user confirms.
"""
from __future__ import annotations

import csv
import hashlib
import io
import re
from collections import defaultdict
from datetime import date, datetime
from typing import Dict, List, Optional, Tuple

import pandas as pd

MAX_ROWS = 50_000
HEADER_SCAN_ROWS = 30
SAMPLE_ROWS = 8

MONTHS = {m: i for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], start=1)}
MONTHS.update({"sept": 9})

# P&L sections, as the ledger contract names them, for ledger account types.
ACCOUNT_TYPE_SECTIONS = {
    "income": "Income",
    "other income": "Other income",
    "cost of goods sold": "Cost of goods sold",
    "expense": "Expenses",
    "other expense": "Other expenses",
}
INCOME_SECTIONS = {"Income", "Other income"}

# Headings a budget sheet may put above a block of rows, per P&L section.
SECTION_HEADINGS = {
    "Income": ("income", "revenue", "revenues", "sales", "operating income", "turnover"),
    "Other income": ("other income",),
    "Cost of goods sold": ("cost of goods sold", "cogs", "cost of sales", "direct costs"),
    "Expenses": ("expenses", "expense", "operating expenses", "opex", "overheads"),
    "Other expenses": ("other expenses", "other expense"),
}


class UploadError(ValueError):
    """The file can't be read at all (wrong type, empty, unreadable)."""


def _issue(level: str, message: str) -> dict:
    return {"level": level, "message": message}


def _r2(x: float) -> float:
    return round(float(x) + 0.0, 2)


# --- reading the file -----------------------------------------------------------------

def _cell(v) -> str:
    if v is None:
        return ""
    if isinstance(v, float) and pd.isna(v):
        return ""
    if isinstance(v, (datetime, pd.Timestamp)):
        return v.date().isoformat() if not (v.hour or v.minute or v.second) else v.isoformat()
    if isinstance(v, date):
        return v.isoformat()
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return str(v).strip()


def _decode(content: bytes) -> str:
    for enc in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            return content.decode(enc)
        except UnicodeDecodeError:
            continue
    raise UploadError("The file isn't readable text. Save it as CSV (UTF-8) or Excel and try again.")


def read_grid(content: bytes, filename: str) -> List[List[str]]:
    """Every row of the file's first sheet as a list of strings."""
    if not content:
        raise UploadError("The file is empty.")
    lower = (filename or "").lower()
    if lower.endswith((".xlsx", ".xlsm", ".xls")):
        try:
            df = pd.read_excel(io.BytesIO(content), header=None, dtype=object)
        except Exception:
            raise UploadError("Sidwell couldn't open that Excel file. Check it opens in Excel, or save it as CSV.")
        grid = [[_cell(v) for v in row] for row in df.itertuples(index=False)]
    elif lower.endswith((".csv", ".txt")):
        text = _decode(content)
        try:
            dialect = csv.Sniffer().sniff(text[:20_000], delimiters=",;\t|")
            delimiter = dialect.delimiter
        except csv.Error:
            delimiter = ","
        grid = [[c.strip() for c in row] for row in csv.reader(io.StringIO(text), delimiter=delimiter)]
    else:
        raise UploadError("Upload a .csv or .xlsx file.")

    # Blank rows stay in, so row numbers in messages match the file.
    while grid and not any(c for c in grid[-1]):
        grid.pop()
    if not grid:
        raise UploadError("The file has no rows.")
    if len(grid) > MAX_ROWS:
        raise UploadError(f"The file has {len(grid):,} rows. Sidwell reads up to {MAX_ROWS:,}; split it by month.")
    width = max(len(r) for r in grid)
    return [r + [""] * (width - len(r)) for r in grid]


def find_header(grid: List[List[str]], keywords: Tuple[str, ...]) -> int:
    """The index of the header row: the first of the opening rows with at least
    two filled cells that names one of `keywords`, else the first row with at
    least two filled cells."""
    first_wide = None
    for i, row in enumerate(grid[:HEADER_SCAN_ROWS]):
        filled = [c for c in row if c]
        if len(filled) < 2:
            continue
        if first_wide is None:
            first_wide = i
        if any(k in c.lower() for c in filled for k in keywords) and not any(parse_money(c) is not None for c in filled):
            return i
    return first_wide if first_wide is not None else 0


def _headers(row: List[str]) -> List[str]:
    """Header names, made unique and never blank so the UI can offer them."""
    out, seen = [], defaultdict(int)
    for i, h in enumerate(row):
        name = h or f"Column {i + 1}"
        seen[name] += 1
        out.append(name if seen[name] == 1 else f"{name} ({seen[name]})")
    return out


def _guess(headers: List[str], patterns: Tuple[str, ...], exclude: Tuple[str, ...] = (),
           taken: Tuple[Optional[str], ...] = ()) -> Optional[str]:
    """The first header matching the earliest pattern (patterns are in order of preference)."""
    for pattern in patterns:
        for h in headers:
            low = h.lower()
            if h in taken or any(re.search(x, low) for x in exclude):
                continue
            if re.search(pattern, low):
                return h
    return None


# --- parsing values --------------------------------------------------------------------

_MONEY_JUNK = re.compile(r"[\s$€£¥₹]|usd|eur|gbp|inr|aud|nzd|cad|\b(?:a|au|nz|us|c)(?=\$)", re.I)


def parse_money(s: str) -> Optional[float]:
    """'1,234.56', '(1,234.56)', '-$1,234.56', '1,234.56-', '1.234,56', '250.00 CR' -> float.
    Returns None for anything that isn't a number."""
    if s is None:
        return None
    t = str(s).strip()
    if not t:
        return None
    negative = False
    if t.startswith("(") and t.endswith(")"):
        negative, t = True, t[1:-1]
    low = t.lower()
    if low.endswith(("dr", "cr")) and len(t) > 2:
        negative ^= low.endswith("dr")
        t = t[:-2]
    t = _MONEY_JUNK.sub("", t)
    if t.endswith("-"):
        negative, t = not negative, t[:-1]
    if t.startswith("-"):
        negative, t = not negative, t[1:]
    elif t.startswith("+"):
        t = t[1:]
    if re.fullmatch(r"\d{1,3}(\.\d{3})+,\d{1,2}|\d+,\d{1,2}", t):  # 1.234,56 or 12,5
        t = t.replace(".", "").replace(",", ".")
    else:
        t = t.replace(",", "")
    if not re.fullmatch(r"\d+(\.\d+)?|\.\d+", t):
        return None
    value = float(t)
    return -value if negative else value


DATE_FORMATS = (
    ("%Y-%m-%d", None), ("%Y/%m/%d", None), ("%Y%m%d", None),
    ("%m/%d/%Y", "month"), ("%d/%m/%Y", "day"), ("%m/%d/%y", "month"), ("%d/%m/%y", "day"),
    ("%m-%d-%Y", "month"), ("%d-%m-%Y", "day"), ("%d.%m.%Y", "day"), ("%d.%m.%y", "day"),
    ("%d %b %Y", None), ("%d-%b-%Y", None), ("%d-%b-%y", None), ("%d %B %Y", None),
    ("%b %d, %Y", None), ("%B %d, %Y", None), ("%b %d %Y", None),
    ("%Y-%m-%dT%H:%M:%S", None), ("%Y-%m-%d %H:%M:%S", None),
)


def _try(fmt: str, s: str) -> Optional[date]:
    try:
        return datetime.strptime(s, fmt).date()
    except ValueError:
        return None


def parse_dates(values: List[str], start: date, end: date) -> Tuple[List[Optional[date]], Optional[str]]:
    """Parse a column of dates with one format for the whole column. When the
    day and month could be either way round (03/04/2026), the reading that puts
    more dates inside the period wins, then month-first. Returns the dates and,
    when that choice was made, a sentence saying so."""
    filled = [v.strip() for v in values if v and v.strip()]
    if not filled:
        return [None] * len(values), None
    candidates = []
    for fmt, order in DATE_FORMATS:
        parsed = [_try(fmt, v) for v in filled]
        hits = sum(1 for d in parsed if d)
        if hits:
            in_period = sum(1 for d in parsed if d and start <= d <= end)
            candidates.append((hits, in_period, order == "month", fmt, order))
    if not candidates:
        return [None] * len(values), None
    candidates.sort(reverse=True)
    best = candidates[0]
    note = None
    rival = next((c for c in candidates[1:] if c[0] == best[0] and c[4] and best[4] and c[4] != best[4]), None)
    if rival:
        note = (f"Dates like {filled[0]} could be day-first or month-first; Sidwell read them "
                f"{'month-first (US)' if best[4] == 'month' else 'day-first'} because that puts more of them in the month.")
    fmt = best[3]
    return [_try(fmt, v.strip()) if v and v.strip() else None for v in values], note


# --- bank statement --------------------------------------------------------------------

BANK_KEYWORDS = ("date", "amount", "description", "debit", "credit", "balance", "withdrawal", "deposit")


def guess_bank_mapping(headers: List[str]) -> dict:
    date_col = _guess(headers, (r"^(transaction|posting|posted|trans\.?) ?date$", r"^date$", r"posted", r"date"),
                      exclude=(r"value date",))
    date_col = date_col or _guess(headers, (r"date",))
    taken = (date_col,)
    balance = _guess(headers, (r"running balance", r"^balance$", r"balance"), taken=taken)
    taken += (balance,)
    amount = _guess(headers, (r"^amount$", r"amount", r"^value$"), exclude=(r"balance",), taken=taken)
    debit = credit = None
    if not amount:
        debit = _guess(headers, (r"withdrawal", r"debit", r"money out", r"paid out", r"outflow", r"payment"),
                       exclude=(r"balance",), taken=taken)
        credit = _guess(headers, (r"deposit", r"credit", r"money in", r"paid in", r"inflow", r"receipt"),
                        exclude=(r"balance",), taken=taken + (debit,))
    taken += (amount, debit, credit)
    description = _guess(headers, (r"description", r"details", r"narrative", r"memo", r"payee", r"particulars",
                                   r"name", r"reference", r"transaction", r"type"), taken=taken)
    return {"date": date_col, "description": description, "amount": amount, "debit": debit,
            "credit": credit, "balance": balance, "invert": False}


def _running_order(rows: List[dict]) -> Optional[str]:
    """'ascending' or 'descending' when the balance column runs consistently
    with the amounts in file order, else None."""
    rows = [r for r in rows if r["balance"] is not None]
    if len(rows) < 2:
        return None
    asc = sum(1 for a, b in zip(rows, rows[1:]) if abs(a["balance"] + b["amount"] - b["balance"]) < 0.005)
    desc = sum(1 for a, b in zip(rows, rows[1:]) if abs(b["balance"] + a["amount"] - a["balance"]) < 0.005)
    pairs = len(rows) - 1
    if asc >= desc and asc >= pairs * 0.8:
        return "ascending"
    if desc > asc and desc >= pairs * 0.8:
        return "descending"
    return None


def parse_bank_statement(content: bytes, filename: str, start: date, end: date,
                         mapping: Optional[dict] = None, closing_balance: Optional[float] = None) -> dict:
    """Read a bank statement export for the month `start`..`end`.

    Returns {"columns", "mapping", "statement" (lines, opening/closing balance,
    or None when unusable), "sample", "summary", "issues", "needs"}."""
    grid = read_grid(content, filename)
    h = find_header(grid, BANK_KEYWORDS)
    headers = _headers(grid[h])
    body = grid[h + 1:]
    guessed = guess_bank_mapping(headers)
    m = {**guessed, **{k: v for k, v in (mapping or {}).items() if k in guessed}}
    for k in ("date", "description", "amount", "debit", "credit", "balance"):
        if m.get(k) and m[k] not in headers:
            m[k] = None
    issues: List[dict] = []
    needs: List[str] = []
    col = {name: i for i, name in enumerate(headers)}

    if not m["date"]:
        issues.append(_issue("error", "Pick the column that holds the transaction date."))
    if not (m["amount"] or m["debit"] or m["credit"]):
        issues.append(_issue("error", "Pick the amount column, or the money-out and money-in columns."))
    result = {"columns": headers, "header_row": h + 1, "mapping": m, "statement": None, "sample": [],
              "summary": None, "issues": issues, "needs": needs}
    if issues:
        return result

    def get(row, key):
        return row[col[m[key]]] if m.get(key) else ""

    dates, date_note = parse_dates([get(r, "date") for r in body], start, end)
    if date_note:
        issues.append(_issue("warning", date_note))

    rows, unreadable = [], []
    for i, (r, d) in enumerate(zip(body, dates)):
        if m["amount"]:
            amount = parse_money(get(r, "amount"))
        else:
            out_, in_ = parse_money(get(r, "debit")), parse_money(get(r, "credit"))
            amount = None if out_ is None and in_ is None else (abs(in_ or 0.0) - abs(out_ or 0.0))
        if d is None and amount is None:
            continue  # a blank, subtotal or footer row
        if d is None or amount is None:
            unreadable.append(h + 2 + i)
            continue
        if m.get("invert"):
            amount = -amount
        rows.append({"date": d, "description": get(r, "description") or "(no description)",
                     "amount": _r2(amount), "balance": parse_money(get(r, "balance")) if m["balance"] else None,
                     "row": h + 2 + i})

    if unreadable:
        shown = ", ".join(str(n) for n in unreadable[:5]) + ("…" if len(unreadable) > 5 else "")
        issues.append(_issue("warning", f"{len(unreadable)} row{'s' if len(unreadable) != 1 else ''} had a date "
                                         f"or amount Sidwell couldn't read and {'were' if len(unreadable) != 1 else 'was'} "
                                         f"left out (file row {shown})."))
    if not rows:
        issues.append(_issue("error", "No rows had both a date and an amount. Check the column choices."))
        return result

    in_period = [r for r in rows if start <= r["date"] <= end]
    outside = len(rows) - len(in_period)
    month_name = start.strftime("%B %Y")
    if not in_period:
        first, last = min(r["date"] for r in rows), max(r["date"] for r in rows)
        issues.append(_issue("error", f"None of the {len(rows)} transactions are in {month_name}: the file runs "
                                      f"{first:%d %b %Y} to {last:%d %b %Y}."))
        return result
    if outside:
        issues.append(_issue("warning", f"{outside} transaction{'s' if outside != 1 else ''} outside {month_name} "
                                        f"{'were' if outside != 1 else 'was'} left out."))

    total = _r2(sum(r["amount"] for r in in_period))
    opening = closing = None
    order = _running_order(rows) if m["balance"] else None
    last = None
    if order:
        last = in_period[-1] if order == "ascending" else in_period[0]
        if last["balance"] is None:
            last = None
    if closing_balance is not None:
        closing = _r2(closing_balance)
        opening = _r2(closing - total)
        if last:
            if abs(last["balance"] - closing) >= 0.005:
                issues.append(_issue("warning", f"The closing balance you entered ({closing:,.2f}) differs from the "
                                                f"file's last balance in the month ({last['balance']:,.2f})."))
    elif last:
        closing = _r2(last["balance"])
        opening = _r2(closing - total)
    else:
        if m["balance"] and not order:
            issues.append(_issue("warning", "The balance column doesn't run consistently with the amounts, so Sidwell "
                                            "can't take the closing balance from it."))
        needs.append("closing_balance")
        issues.append(_issue("error", f"Enter the statement's closing balance for {month_name}; "
                                      "the reconciliation compares it with the books."))

    in_period.sort(key=lambda r: (r["date"], r["row"]))
    lines = [{"id": f"B{i:04d}", "date": r["date"].isoformat(), "description": r["description"][:300],
              "amount": r["amount"]} for i, r in enumerate(in_period, start=1)]
    deposits = _r2(sum(l["amount"] for l in lines if l["amount"] > 0))
    withdrawals = _r2(sum(l["amount"] for l in lines if l["amount"] < 0))
    result["summary"] = {
        "lines": len(lines), "deposits": deposits, "withdrawals": withdrawals,
        "first_date": lines[0]["date"], "last_date": lines[-1]["date"],
        "opening_balance": opening, "closing_balance": closing,
        "balance_from": ("entered" if closing_balance is not None else "file" if closing is not None else None),
    }
    result["sample"] = lines[:SAMPLE_ROWS]
    if closing is not None:
        result["statement"] = {"opening_balance": opening, "closing_balance": closing, "lines": lines}
    return result


# --- budget ----------------------------------------------------------------------------

BUDGET_KEYWORDS = ("account", "budget", "amount", "plan", "category", "line item", "gl")


def header_month(header: str, default_year: int) -> Optional[str]:
    """'2026-10', '10/2026', 'Oct 2026', 'Oct-26', 'October', 'Budget Oct 2026' -> '2026-10'."""
    low = header.lower().strip()
    m = re.search(r"\b(20\d\d)[-/.](\d{1,2})(?:[-/.]\d{1,2})?\b", low)
    if m and 1 <= int(m.group(2)) <= 12:
        return f"{m.group(1)}-{int(m.group(2)):02d}"
    m = re.search(r"\b(\d{1,2})[-/.](20\d\d)\b", low)
    if m and 1 <= int(m.group(1)) <= 12:
        return f"{m.group(2)}-{int(m.group(1)):02d}"
    m = re.search(r"\b(jan|feb|mar|apr|may|jun|jul|aug|sept|sep|oct|nov|dec)[a-z]*\.?(?:[\s\-'/]+(\d{2,4}))?\b", low)
    if m:
        year = m.group(2)
        if year is None:
            y = default_year
        elif len(year) == 2:
            y = 2000 + int(year)
        elif len(year) == 4:
            y = int(year)
        else:
            return None
        return f"{y}-{MONTHS[m.group(1)]:02d}"
    return None


BUDGET_AMOUNT = (r"^budget$", r"budget", r"^amount$", r"amount", r"plan", r"total", r"value")
SIGNOFF_AMOUNT = (r"^actual$", r"actual", r"final", r"signed", r"reported", r"^amount$", r"amount", r"balance",
                  r"total", r"value")


def guess_budget_mapping(headers: List[str], month: str, amount_patterns: Tuple[str, ...] = BUDGET_AMOUNT,
                         with_comment: bool = False) -> Tuple[dict, List[str]]:
    """The account and amount columns. Returns the mapping and the months found
    in the headers (a wide budget has one column per month)."""
    year = int(month[:4])
    months = {h: header_month(h, year) for h in headers}
    month_cols = [h for h, mo in months.items() if mo]
    account = _guess(headers, (r"^account( name)?$", r"account name", r"^account", r"gl account", r"line item",
                               r"category", r"^name$", r"description", r"account"),
                     exclude=(r"number|code|^no\.?$|^id$|type",), taken=tuple(month_cols))
    account_id = _guess(headers, (r"^account ?id$", r"^id$", r"^account (number|no\.?|code|#)$", r"^(gl )?(code|number)$"),
                        taken=tuple(month_cols) + (account,))
    amount = None
    if month_cols:
        amount = next((h for h in month_cols if months[h] == month), None)
    else:
        amount = _guess(headers, amount_patterns, exclude=(r"comment|commentary|explanation|note",),
                        taken=(account, account_id))
    out = {"account": account, "account_id": account_id, "amount": amount}
    if with_comment:
        out["comment"] = _guess(headers, (r"comment", r"commentary", r"explanation", r"reason", r"note", r"why"),
                                taken=(account, account_id, amount))
    return out, sorted({mo for mo in months.values() if mo})


def _norm(s: str) -> str:
    s = (s or "").lower().replace("&", "and")
    s = re.sub(r"^\s*\d[\d.\-]*\s*[·:\-–]?\s*", "", s)  # leading account number: "6000 · Advertising"
    return re.sub(r"[^a-z0-9]+", " ", s).strip()


def _path_key(path: str) -> str:
    return ":".join(_norm(seg) for seg in (path or "").split(":"))


def ledger_pnl_accounts(accounts: List[dict], pnl: List[dict]) -> Dict[str, dict]:
    """P&L accounts by id, with the names a budget might use for each."""
    out: Dict[str, dict] = {}
    for r in pnl:
        out.setdefault(r["account_id"], {"account_id": r["account_id"], "account_name": r["account_name"],
                                         "section": r["section"], "names": set()})
    for a in accounts:
        section = ACCOUNT_TYPE_SECTIONS.get((a.get("account_type") or "").lower())
        if a["id"] not in out:
            if not section:
                continue
            out[a["id"]] = {"account_id": a["id"], "account_name": a.get("name"), "section": section, "names": set()}
        if a.get("fully_qualified_name"):
            out[a["id"]]["path"] = a["fully_qualified_name"]
        for n in (a.get("name"), a.get("fully_qualified_name")):
            if n:
                out[a["id"]]["names"].add(_norm(n))
                out[a["id"]]["names"].add(_norm(n.split(":")[-1]))
    for v in out.values():
        v.setdefault("path", v["account_name"])
        v["names"].add(_norm(v["account_name"]))
        v["names"].add(_norm((v["account_name"] or "").split(":")[-1]))
        v["names"].discard("")
        v["path_key"] = _path_key(v["path"])
        v["parents"] = {_norm(seg) for seg in (v["path"] or "").split(":")[:-1]}
        # What a heading above the row could say: a parent account, or the section.
        v["context"] = set(v["parents"])
        v["context"].update(SECTION_HEADINGS.get(v["section"], ()))
        v["context"].discard("")
    return out


def _match_account(text: str, ledger: Dict[str, dict], by_name: Dict[str, List[str]],
                   headings: Tuple[str, ...] = (), full_names: bool = False) -> Tuple[Optional[str], List[str]]:
    """The ledger account a budget row names, and (when it can't be told apart)
    the accounts it could be. A name shared by several accounts is settled by
    the headings above the row: a parent account's name or the P&L section.
    `full_names` says the file writes sub-accounts as "Parent:Child", so a bare
    name there means the top-level account."""
    raw = (text or "").strip()
    if raw in ledger:
        return raw, []
    if ":" in raw or full_names:
        exact = [aid for aid, a in ledger.items() if a["path_key"] == _path_key(raw)]
        if len(exact) == 1:
            return exact[0], []
    for key in (_norm(raw), _norm(raw.split(":")[-1])):
        ids = by_name.get(key, [])
        if len(ids) == 1:
            return ids[0], []
        if len(ids) > 1:
            for heading in reversed(headings):  # nearest heading first
                fits = [aid for aid in ids if heading in ledger[aid]["context"]]
                if len(fits) == 1:
                    return fits[0], []
                if fits:
                    ids = fits
            # Under a heading, the one whose parents are all open as headings
            # (the top-level account when no parent heading is open). With no
            # headings at all there's nothing to go on, so it stays ambiguous.
            covered = [aid for aid in ids if ledger[aid]["parents"] <= set(headings)]
            if headings and len(covered) == 1:
                return covered[0], []
            return None, ids
    return None, []


def parse_budget(content: bytes, filename: str, month: str, accounts: List[dict], pnl: List[dict],
                 mapping: Optional[dict] = None, *, signoff: bool = False) -> dict:
    """Read a budget for `month` and match its rows to the ledger's P&L accounts.

    Returns {"columns", "mapping", "months", "budget" (lines, or None when
    unusable), "sample", "unmatched", "summary", "issues"}."""
    grid = read_grid(content, filename)
    h = find_header(grid, BUDGET_KEYWORDS)
    headers = _headers(grid[h])
    body = grid[h + 1:]
    guessed, months = guess_budget_mapping(headers, month, SIGNOFF_AMOUNT if signoff else BUDGET_AMOUNT,
                                           with_comment=signoff)
    m = {**guessed, **{k: v for k, v in (mapping or {}).items() if k in guessed}}
    for k in ("account", "account_id", "amount", "comment"):
        if m.get(k) and m[k] not in headers:
            m[k] = None
    issues: List[dict] = []
    month_name = date.fromisoformat(f"{month}-01").strftime("%B %Y")
    result = {"columns": headers, "header_row": h + 1, "mapping": m, "months": months, "budget": None,
              "sample": [], "unmatched": [], "summary": None, "issues": issues}

    if not m["account"]:
        issues.append(_issue("error", "Pick the column that names the account."))
    if not m["amount"]:
        if months:
            first = date.fromisoformat(f"{months[0]}-01").strftime("%b %Y")
            last = date.fromisoformat(f"{months[-1]}-01").strftime("%b %Y")
            issues.append(_issue("error", f"The budget has month columns from {first} to {last}, but none for "
                                          f"{month_name}. Pick the column to use."))
        else:
            issues.append(_issue("error", f"Pick the column that holds the {month_name} "
                                          f"{'signed-off actual' if signoff else 'budget'}."))
    if issues:
        return result

    ledger = ledger_pnl_accounts(accounts, pnl)
    by_name: Dict[str, List[str]] = defaultdict(list)
    for aid, a in ledger.items():
        for n in a["names"]:
            by_name[n].append(aid)
    ai, mi = headers.index(m["account"]), headers.index(m["amount"])
    ii = headers.index(m["account_id"]) if m.get("account_id") else None
    ci = headers.index(m["comment"]) if m.get("comment") else None
    comments: Dict[str, List[str]] = defaultdict(list)

    totals: Dict[str, float] = defaultdict(float)
    rows_for: Dict[str, int] = defaultdict(int)
    unmatched, skipped_totals, unreadable = [], 0, []
    headings: Tuple[str, ...] = ()  # the section / parent headings above the current row, outermost first
    full_names = any(":" in r[ai] for r in body)
    for i, r in enumerate(body):
        name, raw_amount = r[ai].strip(), r[mi].strip()
        amount = parse_money(raw_amount)
        if not name:
            continue
        total = re.match(r"^(total|net|gross)\b(\s+for\b)?\s*(.*)$", name, re.I)
        if total:
            skipped_totals += 1
            ended = _norm(total.group(3))
            if ended in headings:  # "Total Job Materials" closes that heading
                headings = headings[:headings.index(ended)]
            continue
        if amount is None:
            if raw_amount:
                unreadable.append(h + 2 + i)
            else:
                headings = headings + (_norm(name),)
            continue
        candidates: List[str] = []
        if ii is not None and r[ii].strip() in ledger:
            aid = r[ii].strip()
        else:
            aid, candidates = _match_account(name, ledger, by_name, headings, full_names)
        if not aid:
            unmatched.append({"row": h + 2 + i, "account": name, "amount": _r2(amount),
                              "reason": "ambiguous" if candidates else "not_found",
                              "candidates": [ledger[c]["path"] for c in candidates]})
            continue
        totals[aid] += amount
        rows_for[aid] += 1
        if ci is not None and r[ci].strip():
            comments[aid].append(r[ci].strip())

    # Some planning tools show expenses (or income) as negatives; the ledger
    # contract keeps both positive. Flip a side when most of its lines disagree
    # with the ledger's own signs.
    actual_sign: Dict[str, int] = {}
    for p in pnl:
        if p["amount"]:
            actual_sign[p["account_id"]] = 1 if p["amount"] > 0 else -1
    for label, is_income in (("income", True), ("expense", False)):
        side = [aid for aid in totals if (ledger[aid]["section"] in INCOME_SECTIONS) == is_income and totals[aid]]
        compared = [aid for aid in side if aid in actual_sign]
        disagree = [aid for aid in compared if (1 if totals[aid] > 0 else -1) != actual_sign[aid]]
        if compared and len(disagree) > len(compared) / 2:
            for aid in side:
                totals[aid] = -totals[aid]
            issues.append(_issue("warning", f"Most {label} lines were the opposite sign to the ledger's, so Sidwell "
                                            f"flipped the sign of every {label} line."))

    lines = [{"account_id": aid, "account_name": ledger[aid]["account_name"], "section": ledger[aid]["section"],
              "amount": _r2(totals[aid])} for aid in sorted(totals, key=lambda a: (ledger[a]["section"], ledger[a]["account_name"] or ""))]
    if signoff:
        for l in lines:
            l["comment"] = " ".join(comments.get(l["account_id"], []))[:2000] or None
    merged = [aid for aid, n in rows_for.items() if n > 1]
    if merged:
        names = ", ".join(ledger[a]["account_name"] for a in merged[:3]) + ("…" if len(merged) > 3 else "")
        issues.append(_issue("warning", f"Several budget rows matched the same account and were added together: {names}."))
    ambiguous = [u for u in unmatched if u["reason"] == "ambiguous"]
    missing = [u for u in unmatched if u["reason"] == "not_found"]
    if ambiguous:
        eg = ambiguous[0]
        n = len(ambiguous)
        issues.append(_issue("warning", f"{n} row{'s' if n != 1 else ''} name{'' if n != 1 else 's'} an account that "
                                        f"exists more than once in the ledger and {'are' if n != 1 else 'is'} left out: "
                                        f"“{eg['account']}” could be {' or '.join(eg['candidates'][:3])}. "
                                        "Write the full name, put a section heading above the rows, or use the template."))
    if missing:
        n = len(missing)
        issues.append(_issue("warning", f"{n} row{'s' if n != 1 else ''} didn't match a P&L account in the ledger and "
                                        f"{'are' if n != 1 else 'is'} left out. Rename them to the ledger's account "
                                        "names, or use the template."))
    if unreadable:
        issues.append(_issue("warning", f"{len(unreadable)} amount{'s' if len(unreadable) != 1 else ''} couldn't be "
                                        f"read (file row {', '.join(str(n) for n in unreadable[:5])})."))
    if not lines:
        issues.append(_issue("error", "No budget rows matched the ledger's P&L accounts. Check the account column, "
                                      "or download the template."))
        result["unmatched"] = unmatched
        return result

    by_section: Dict[str, float] = defaultdict(float)
    for l in lines:
        by_section[l["section"]] += l["amount"]
    result.update({
        "budget": {"lines": lines},
        "sample": lines[:SAMPLE_ROWS],
        "unmatched": unmatched,
        "summary": {"lines": len(lines), "matched_accounts": len(lines), "ledger_accounts": len(ledger),
                    "unmatched_rows": len(unmatched), "skipped_total_rows": skipped_totals,
                    "by_section": {k: _r2(v) for k, v in sorted(by_section.items())}},
    })
    return result


def file_fingerprint(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()

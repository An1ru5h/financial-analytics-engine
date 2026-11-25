"""Read a customer's own ledger exports: a trial balance, a general-ledger
detail file and (optionally) the chart of accounts, from any ERP (NetSuite,
Business Central, Sage, Xero, QuickBooks...).

This is how a firm tries Sidwell before any connector exists for its ERP: it
exports reports it already produces every month and uploads them. The readers
here follow the same pattern as the bank and budget readers
(app/close/uploads.py): find the header row, guess the columns, accept the
user's corrections, and report everything that couldn't be read rather than
guessing.

Real exports differ in ways that matter, and each is handled here:
- account names as paths ("Utilities:Gas and Electric", "1000 Cash : 1010
  Checking") and codes after the name ("Sales (200)", Xero);
- section headings that say what the accounts below them are ("Revenue",
  "Current Assets"), and totals that close them;
- grouped GL reports with the account as a heading, nested for sub-accounts,
  with opening and closing balance rows;
- a trial balance with both net-change and balance columns (Business
  Central) or period and year-to-date columns (Xero): the balance is used;
- one Amount column signed in each account's own direction (QuickBooks'
  General Ledger report) rather than debit-positive.

Most trial balance exports carry no account type. The chart of accounts
export (every ERP has one) supplies them; without it types come from section
headings, then names and numbers, and the user is told which were guessed.
"""
from __future__ import annotations

import re
from collections import defaultdict
from datetime import date
from typing import Dict, List, Optional, Tuple

from app.close.uploads import (
    _guess, _headers, _issue, _norm, _r2, find_header, parse_dates, parse_money, read_grid,
)
from app.connectors.posting_ledger import (
    CREDIT_NORMAL, PNL_SECTION, TYPE_CLASS, name_guess, normalise_type, number_is_strong, refine_type,
    type_from_number,
)

TB_KEYWORDS = ("account", "debit", "credit", "balance", "n/c")
GL_KEYWORDS = ("date", "account", "debit", "credit", "amount", "memo")
COA_KEYWORDS = ("account", "type", "number", "name", "code", "category")
SAMPLE = 8
CHART_MONTH = ""  # the chart of accounts isn't for a month; one per ledger

_TOTAL = re.compile(r"^\s*(totals?|net income|net profit|grand total)\b", re.I)
_TOTAL_NAME = re.compile(r"^\s*totals?\s*(for\b|[-–:])?\s*", re.I)
_NUM_NAME = re.compile(r"^\s*(\d[\w.\-]*)\s*(?:[-·:–]\s*|\s+)(.+?)\s*$")
_TRAILING_CODE = re.compile(r"^(.+?)\s*\((\w[\w.\-]*)\)\s*$")
_BALANCE_ROW = re.compile(
    r"^\s*((opening|beginning|closing|ending|starting) balance|balance (forward|b/f|brought forward)"
    r"|(brought|carried) forward|[bc]/f)\s*$", re.I)
_FOOTER = re.compile(r"\b(accrual|cash) basis\b|\b\d{1,2}:\d{2}\s*(am|pm)\b", re.I)
_NUMBER_HEADERS = (r"^\*?(account )?(number|no\.?|#|code)$", r"^n/?c$", r"acct ?(no|num|#)",
                   r"account (number|code|no\.?)", r"nominal( code)?$", r"^g/?l (account )?no\.?$")
_BALANCE_WORDS = re.compile(r"ytd|year[- ]to[- ]date|balance|closing|ending|at date|cumulative|to date")
_MOVEMENT_WORDS = re.compile(r"net change|change|movement|activity|period|opening|beginning|prior|budget|variance"
                             r"|last year|month")


def _leaf(text: str) -> str:
    """The last segment of an account path: "Cash : Checking" -> "Checking"."""
    parts = [p.strip() for p in (text or "").split(":") if p.strip()]
    return parts[-1] if parts else (text or "").strip()


def _split_number(text: str) -> Tuple[Optional[str], str]:
    """'1000 - Checking' -> ('1000', 'Checking'); 'Sales (200)' -> ('200', 'Sales');
    '1000 Cash : 1010 Checking' -> ('1010', 'Checking'); 'Checking' -> (None, 'Checking').
    A path without numbers keeps its full name ("Utilities:Water")."""
    text = (text or "").strip()
    leaf = _leaf(text)
    m = _TRAILING_CODE.match(leaf)
    if m and re.search(r"\d", m.group(2)):
        return m.group(2), m.group(1).strip()
    m = _NUM_NAME.match(leaf)
    if m and re.search(r"[A-Za-z]", m.group(2)):
        return m.group(1), m.group(2)
    return None, text


def _pick_amount(headers: List[str], word: str, other: Optional[str], taken=()) -> Optional[str]:
    """The best column for `word` (debit, credit or balance): a balance or
    year-to-date column beats a net-change or period one."""
    best, best_score = None, None
    for h in headers:
        low = h.lower()
        if h in taken or word not in low or (other and other in low):
            continue
        score = (2 if _BALANCE_WORDS.search(low) else 0) - (2 if _MOVEMENT_WORDS.search(low) else 0)
        if best_score is None or score > best_score:
            best, best_score = h, score
    return best


def _text_column(grid: List[List[str]], h: int, headers: List[str], skip) -> Optional[str]:
    """The first column whose values are mostly text: for exports that leave
    the account column's header blank (QuickBooks)."""
    body = [r for r in grid[h + 1:h + 41] if any(r)]
    for i, name in enumerate(headers):
        if name in skip:
            continue
        values = [r[i] for r in body if i < len(r) and r[i]]
        if len(values) >= 2 and sum(1 for v in values if parse_money(v) is None) >= 0.8 * len(values):
            return name
    return None


class _Headings:
    """Headings above groups of rows, nested: a heading opens a group and a
    "Total ..." row closes it (and anything opened inside it)."""

    def __init__(self):
        self.stack: List[str] = []

    def open(self, label: str):
        self.stack.append(label.strip())

    def close(self, total_label: str):
        name = _norm(_TOTAL_NAME.sub("", total_label or ""))
        for i in range(len(self.stack) - 1, -1, -1):
            if _norm(self.stack[i]) == name or _norm(_split_number(self.stack[i])[1]) == name:
                del self.stack[i:]
                return
        if self.stack:
            self.stack.pop()

    def path(self) -> str:
        return ":".join(_split_number(s)[1] for s in self.stack)

    def section_type(self) -> Optional[str]:
        """The innermost heading that names an account type ("Revenue", "Current Assets")."""
        for label in reversed(self.stack):
            t = normalise_type(_split_number(label)[1])
            if t:
                return t
        return None


def _is_balance_row(cells: List[str]) -> bool:
    return any(_BALANCE_ROW.match(c) for c in cells[:4])


# --- chart of accounts ------------------------------------------------------------------

def guess_chart_mapping(headers: List[str], grid: List[List[str]], h: int) -> dict:
    number = _guess(headers, _NUMBER_HEADERS)
    name = _guess(headers, (r"^\*?(account )?name$", r"account name", r"^\*?account$", r"^title$", r"account title",
                            r"description"), exclude=(r"number|code|^no\.?$|type|category",), taken=(number,))
    # Several columns can look like "type" (Business Central's "Account Type" says
    # Posting or Heading; its "Account Category" says Assets or Income): use the one
    # whose values read as account types.
    body = [r for r in grid[h + 1:h + 201] if any(r)]
    best, best_hits = None, 0
    for i, col in enumerate(headers):
        if col in (number, name) or not re.search(r"type|category|class|group", col.lower()):
            continue
        hits = sum(1 for r in body if i < len(r) and normalise_type(r[i]))
        if hits > best_hits:
            best, best_hits = col, hits
    return {"number": number, "name": name, "type": best}


def parse_chart_of_accounts(content: bytes, filename: str, mapping: Optional[dict] = None) -> dict:
    """Read a chart of accounts export: each account's number and/or name and
    its type. Returns {"columns", "header_row", "mapping", "accounts" (or None),
    "sample", "summary", "issues"}; each account is {number, name, account_type,
    raw_type}."""
    grid = read_grid(content, filename)
    h = find_header(grid, COA_KEYWORDS)
    headers = _headers(grid[h])
    guessed = guess_chart_mapping(headers, grid, h)
    m = {**guessed, **{k: v for k, v in (mapping or {}).items() if k in guessed}}
    for k, v in list(m.items()):
        if v and v not in headers:
            m[k] = None
    issues: List[dict] = []
    result = {"columns": headers, "header_row": h + 1, "mapping": m, "accounts": None, "sample": [],
              "summary": None, "issues": issues}
    if not (m["name"] or m["number"]):
        issues.append(_issue("error", "Pick the column that names the account, or its number."))
    if not m["type"]:
        issues.append(_issue("error", "Pick the column that holds each account's type (Bank, Income, Expense...)."))
    if issues:
        return result
    col = {c: i for i, c in enumerate(headers)}

    def get(row, key):
        i = col[m[key]] if m.get(key) else None
        return row[i].strip() if i is not None and i < len(row) else ""

    accounts, unread = [], []
    for r in grid[h + 1:]:
        name_cell, number_cell, raw = get(r, "name"), get(r, "number"), get(r, "type")
        if not (name_cell or number_cell):
            continue
        number, name = (number_cell or None), name_cell
        if not number:
            number, name = _split_number(name_cell)
        atype = normalise_type(raw)
        if not atype:
            if raw:
                unread.append(f"{name or number} ({raw})")
            continue
        accounts.append({"number": number, "name": name or number, "account_type": refine_type(atype, name),
                         "raw_type": raw})
    if not accounts:
        issues.append(_issue("error", "No accounts with a type Sidwell recognises were found. Check the type column."))
        return result
    if unread:
        shown = ", ".join(unread[:4]) + ("…" if len(unread) > 4 else "")
        issues.append(_issue("warning", f"{len(unread)} row{'s' if len(unread) != 1 else ''} had a type that isn't a "
                                        f"posting account type and {'were' if len(unread) != 1 else 'was'} left out "
                                        f"({shown}). Headings, totals and statistical accounts are normal here."))
    by_type: Dict[str, int] = defaultdict(int)
    for a in accounts:
        by_type[a["account_type"]] += 1
    result.update(accounts=accounts, sample=accounts[:SAMPLE], summary={
        "accounts": len(accounts), "by_type": dict(sorted(by_type.items())),
        "bank_accounts": [a["name"] for a in accounts if a["account_type"] == "Bank"],
    })
    return result


def apply_chart(accounts: List[dict], chart: Optional[List[dict]]) -> Tuple[List[dict], int]:
    """Give each account without a type from its own file the chart of
    accounts' type. Returns new account dicts and how many were typed this way.
    Accounts are matched by number, then full name, then last path segment."""
    if not chart:
        return accounts, 0
    by_number = {c["number"]: c for c in chart if c.get("number")}
    by_name: Dict[str, List[dict]] = defaultdict(list)
    for c in chart:
        for key in {_norm(c.get("name") or ""), _norm(_leaf(c.get("name") or ""))}:
            if key:
                by_name[key].append(c)
    out, applied = [], 0
    for a in accounts:
        a = dict(a)
        if a.get("type_source") != "file":
            hit = by_number.get(a.get("number") or "")
            if not hit:
                for key in (_norm(a.get("name") or ""), _norm(_leaf(a.get("name") or ""))):
                    if key and len(by_name.get(key, [])) == 1:
                        hit = by_name[key][0]
                        break
            if hit:
                a["account_type"], a["type_source"] = hit["account_type"], "chart"
                applied += 1
        out.append(a)
    return out, applied


# --- trial balance ------------------------------------------------------------------

def guess_tb_mapping(headers: List[str]) -> dict:
    number = _guess(headers, _NUMBER_HEADERS)
    type_ = _guess(headers, (r"^(account )?type$", r"account type", r"type", r"category", r"class"),
                   taken=(number,))
    name = _guess(headers, (r"^account( name)?$", r"account name", r"^name$", r"account", r"description"),
                  exclude=(r"number|code|^no\.?$|type",), taken=(number, type_))
    debit = _pick_amount(headers, "debit", "credit")
    credit = _pick_amount(headers, "credit", "debit")
    balance = None
    if not (debit or credit):
        balance = _pick_amount(headers, "balance", None) or _pick_amount(headers, "amount", None) \
            or _pick_amount(headers, "total", None)
    return {"number": number, "name": name, "type": type_, "debit": debit, "credit": credit, "balance": balance}


def _guess_types(accounts: List[dict]) -> Tuple[int, bool]:
    """Type the accounts the file and its headings left untyped, from names and
    numbers. A numbering scheme is trusted only when it mostly agrees with the
    names (Xero's 200 is Sales, not a liability). Returns (guessed, numbers_used)."""
    todo = [a for a in accounts if not a["account_type"]]
    names = [name_guess(a["_full"]) for a in todo]
    pairs = [(n, type_from_number(a["number"], a["_full"])) for a, (n, _) in zip(todo, names)]
    both = [(n, k) for n, k in pairs if n and k]
    agree = sum(1 for n, k in both if TYPE_CLASS.get(n) == TYPE_CLASS.get(k))
    trust_numbers = not both or len(both) < 3 or agree >= 0.6 * len(both)
    guessed = 0
    for a, (by_name, by_number), (_, name_strong) in zip(todo, pairs, names):
        if not trust_numbers:
            by_number = None
        if by_name and by_number and TYPE_CLASS.get(by_name) != TYPE_CLASS.get(by_number):
            # They disagree: a specific phrase ("Depreciation") beats a loose number
            # range (Sage's 8000s are overheads), a firm range (1-5) beats an everyday
            # word ("Consulting fees" in the 4000s is income); otherwise the number.
            atype = by_name if name_strong and not number_is_strong(a["number"]) else by_number
        else:
            atype = by_name or by_number
        if atype:
            a["account_type"], a["type_source"] = atype, "guessed"
            guessed += 1
    return guessed, trust_numbers and any(k for _, k in pairs)


def parse_trial_balance(content: bytes, filename: str, mapping: Optional[dict] = None,
                        chart: Optional[List[dict]] = None) -> dict:
    """Read a trial balance at one month end.

    Returns {"columns", "header_row", "mapping", "accounts" (or None), "sample",
    "summary", "issues"}; each account is {id, number, name, account_type,
    balance (debit minus credit), type_source: file | chart | section | guessed
    | unknown}."""
    grid = read_grid(content, filename)
    h = find_header(grid, TB_KEYWORDS)
    headers = _headers(grid[h])
    guessed_map = guess_tb_mapping(headers)
    m = {**guessed_map, **{k: v for k, v in (mapping or {}).items() if k in guessed_map}}
    for k, v in list(m.items()):
        if v and v not in headers:
            m[k] = None
    if not (m["name"] or m["number"]) and not (mapping or {}).get("name"):
        m["name"] = _text_column(grid, h, headers, skip={v for v in m.values() if v})
    issues: List[dict] = []
    result = {"columns": headers, "header_row": h + 1, "mapping": m, "accounts": None, "sample": [],
              "summary": None, "issues": issues}
    if not (m["name"] or m["number"]):
        issues.append(_issue("error", "Pick the column that names the account."))
    if not (m["debit"] or m["credit"] or m["balance"]):
        issues.append(_issue("error", "Pick the debit and credit columns, or a single balance column."))
    if issues:
        return result
    col = {c: i for i, c in enumerate(headers)}

    def get(row, key):
        i = col[m[key]] if m.get(key) else None
        return row[i].strip() if i is not None and i < len(row) else ""

    accounts, seen, skipped = [], set(), 0
    headings = _Headings()
    for r in grid[h + 1:]:
        name_cell, number_cell = get(r, "name"), get(r, "number")
        label = name_cell or number_cell
        if not label:
            continue
        if _TOTAL.match(name_cell or "") or _TOTAL.match(number_cell or ""):
            skipped += 1
            headings.close(name_cell or number_cell)
            continue
        if m["balance"]:
            bal = parse_money(get(r, "balance"))
        else:
            dr, cr = parse_money(get(r, "debit")), parse_money(get(r, "credit"))
            bal = None if dr is None and cr is None else abs(dr or 0.0) - abs(cr or 0.0)
        if bal is None:
            if not _FOOTER.search(label):
                headings.open(name_cell if not number_cell else f"{number_cell} {name_cell}")
            continue
        number, name = (number_cell or None), name_cell
        if not number:
            number, name = _split_number(name_cell)
        aid = number or name
        if aid in seen:
            issues.append(_issue("warning", f"Account {aid} appears more than once; the rows were added together."))
            next(a for a in accounts if a["id"] == aid)["balance"] += bal
            continue
        seen.add(aid)
        full = ":".join(p for p in (headings.path(), name_cell or name) if p)
        atype, source = (normalise_type(get(r, "type")), "file") if m["type"] else (None, None)
        if not atype:
            section = headings.section_type()
            atype, source = (refine_type(section, name_cell or name), "section") if section else (None, "unknown")
        accounts.append({"id": aid, "number": number, "name": name or aid, "account_type": atype,
                         "balance": bal, "type_source": source, "_full": full})

    if not accounts:
        issues.append(_issue("error", "No account rows with amounts were found. Check the column choices."))
        return result
    accounts, charted = apply_chart(accounts, chart)
    guessed, numbers_used = _guess_types(accounts)
    unknown = [a["name"] for a in accounts if not a["account_type"]]
    for a in accounts:
        a["balance"] = _r2(a["balance"])
        a.pop("_full", None)
        if not a["account_type"]:
            a["type_source"] = "unknown"
    total = _r2(sum(a["balance"] for a in accounts))
    if abs(total) >= 0.01:
        issues.append(_issue("warning", f"The trial balance doesn't balance: debits minus credits is {total:,.2f}. "
                                        "The close will report it as a break."))
    sections = sum(1 for a in accounts if a["type_source"] == "section")
    if guessed:
        how = "names and numbers" if numbers_used else "names"
        issues.append(_issue("warning", f"The type of {guessed} account{'s' if guessed != 1 else ''} was guessed from "
                                        f"{'their' if guessed != 1 else 'its'} {how}, because the file has no account "
                                        "type column. Upload your chart of accounts (an export of each account with "
                                        "its type) so every type comes from your ERP."))
    if sections and not guessed:
        issues.append(_issue("info", f"The type of {sections} account{'s' if sections != 1 else ''} came from the "
                                     "section headings in the file (Revenue, Assets...)."))
    if unknown:
        shown = ", ".join(unknown[:4]) + ("…" if len(unknown) > 4 else "")
        issues.append(_issue("warning", f"{len(unknown)} account{'s' if len(unknown) != 1 else ''} have no type Sidwell "
                                        f"can tell ({shown}); they stay out of the P&L and the bank match until the "
                                        "chart of accounts gives them one."))
    if not any(a["account_type"] == "Bank" for a in accounts):
        issues.append(_issue("warning", "No bank account was found, so there is nothing to reconcile the bank "
                                        "statement against. Mark the bank account's type as Bank."))
    by_type: Dict[str, int] = defaultdict(int)
    by_source: Dict[str, int] = defaultdict(int)
    for a in accounts:
        by_type[a["account_type"] or "Unknown"] += 1
        by_source[a["type_source"]] += 1
    result.update(accounts=accounts, sample=accounts[:SAMPLE], summary={
        "accounts": len(accounts), "difference": total, "by_type": dict(sorted(by_type.items())),
        "type_sources": dict(by_source), "typed_from_chart": charted,
        "pnl_accounts": sum(1 for a in accounts if a["account_type"] in PNL_SECTION),
        "bank_accounts": [a["name"] for a in accounts if a["account_type"] == "Bank"],
        "skipped_total_rows": skipped,
    })
    return result


# --- general ledger detail ----------------------------------------------------------------

def guess_gl_mapping(headers: List[str]) -> dict:
    date_col = _guess(headers, (r"^(transaction |posting |trans\.? )?date$", r"date"))
    taken: Tuple = (date_col,)
    number = _guess(headers, _NUMBER_HEADERS, taken=taken)
    taken += (number,)
    account = _guess(headers, (r"^account( name)?$", r"account name", r"^account", r"gl account", r"g/l account"),
                     exclude=(r"number|code|^no\.?$|\bno\.?$|type",), taken=taken)
    taken += (account,)
    debit = _guess(headers, (r"^debit", r"debit"), exclude=(r"credit",), taken=taken)
    credit = _guess(headers, (r"^credit", r"credit"), exclude=(r"debit",), taken=taken)
    taken += (debit, credit)
    amount = None if (debit or credit) else _guess(headers, (r"^amount$", r"amount", r"value"), exclude=(r"balance",),
                                                     taken=taken)
    taken += (amount,)
    txn_type = _guess(headers, (r"^(transaction )?type$", r"transaction type", r"type", r"^source$"), taken=taken)
    taken += (txn_type,)
    txn_id = _guess(headers, (r"internal id", r"transaction id", r"^id$", r"txn ?id"), taken=taken)
    taken += (txn_id,)
    doc = _guess(headers, (r"document number", r"doc(ument)? ?(no|num|#)", r"^num(ber)?$", r"^no\.?$", r"reference",
                           r"^ref", r"invoice"), taken=taken)
    taken += (doc,)
    name = _guess(headers, (r"^name$", r"customer|vendor|payee|entity|counterparty"), taken=taken)
    taken += (name,)
    memo = _guess(headers, (r"memo", r"description", r"narrative", r"details"), taken=taken)
    return {"date": date_col, "number": number, "account": account, "debit": debit, "credit": credit,
            "amount": amount, "txn_type": txn_type, "txn_id": txn_id, "doc_number": doc, "name": name, "memo": memo,
            "amount_sign": None}


def _account_index(accounts: List[dict]) -> Dict[str, List[str]]:
    idx: Dict[str, List[str]] = defaultdict(list)
    for a in accounts:
        name = a.get("name") or ""
        keys = {a["id"], a.get("number") or "", _norm(name), _norm(_leaf(name)),
                _norm(f"{a.get('number') or ''} {name}")}
        for k in keys:
            if k and a["id"] not in idx[k]:
                idx[k].append(a["id"])
    return idx


def _match(text: str, number: str, idx: Dict[str, List[str]]) -> Optional[str]:
    """An account number beats a name: "56 Automobile" is account 56 even if
    another account is called Automobile (some ERPs print the parent's name)."""
    n, nm = _split_number(text)
    for key in (number, n, text, _norm(nm), _norm(text), _norm(_leaf(text))):
        if key and len(idx.get(key, [])) == 1:
            return idx[key][0]
    return None


def parse_gl_detail(content: bytes, filename: str, accounts: List[dict], mapping: Optional[dict] = None) -> dict:
    """Read a general-ledger detail export: one row per posting line.

    Exports that print the account as a heading above its lines (QuickBooks,
    Xero and Sage style, nested for sub-accounts) are read too. Lines are
    matched to the trial balance's accounts; lines for accounts it doesn't list
    are kept and reported. A single Amount column is read debit-positive, or in
    each account's own direction when that's the reading that balances.

    Returns {"columns", "header_row", "mapping", "lines" (or None), "months",
    "new_accounts", "sample", "summary", "issues"}."""
    grid = read_grid(content, filename)
    h = find_header(grid, GL_KEYWORDS)
    headers = _headers(grid[h])
    guessed = guess_gl_mapping(headers)
    m = {**guessed, **{k: v for k, v in (mapping or {}).items() if k in guessed}}
    for k, v in list(m.items()):
        if v and k != "amount_sign" and v not in headers:
            m[k] = None
    if m["amount_sign"] not in (None, "debit", "natural"):
        m["amount_sign"] = None
    issues: List[dict] = []
    result = {"columns": headers, "header_row": h + 1, "mapping": m, "lines": None, "months": [],
              "new_accounts": [], "sample": [], "summary": None, "issues": issues}
    if not m["date"]:
        issues.append(_issue("error", "Pick the column that holds the posting date."))
    if not (m["debit"] or m["credit"] or m["amount"]):
        issues.append(_issue("error", "Pick the debit and credit columns, or a single amount column."))
    if issues:
        return result
    col = {c: i for i, c in enumerate(headers)}
    body = grid[h + 1:]

    def get(row, key):
        i = col[m[key]] if m.get(key) else None
        return row[i].strip() if i is not None and i < len(row) else ""

    dates, note = parse_dates([get(r, "date") for r in body], date(1990, 1, 1), date(2100, 12, 31))
    if note:
        issues.append(_issue("warning", note))
    idx = _account_index(accounts)
    ids = {a["id"] for a in accounts}
    types = {a["id"]: a.get("account_type") for a in accounts}
    known_new: Dict[str, dict] = {}
    headings = _Headings()
    lines, unreadable, unmatched_rows, zero_rows, balance_rows = [], [], 0, 0, 0

    def heading_account() -> Optional[str]:
        if not headings.stack:
            return None
        label = headings.stack[-1]
        if label in ids:
            return label
        return _match(label, "", idx) or _match(headings.path(), "", idx) or label

    for i, (r, d) in enumerate(zip(body, dates)):
        row_no = h + 2 + i
        cells = [c.strip() for c in r if c and c.strip()]
        if not cells:
            continue
        if _BALANCE_ROW.match(cells[0]) or (d is None and _is_balance_row(cells)):
            balance_rows += 1  # opening / closing balance: not a posting (a dated line whose memo says so is)
            continue
        acct_text, acct_no = get(r, "account"), get(r, "number")
        first = acct_text or cells[0]
        if d is None and _TOTAL.match(first):
            headings.close(first)
            continue
        if m["amount"]:
            amt = parse_money(get(r, "amount"))
            debit, credit = (None, None) if amt is None else ((amt, 0.0) if amt >= 0 else (0.0, -amt))
        else:
            debit, credit = parse_money(get(r, "debit")), parse_money(get(r, "credit"))
        has_amount = debit is not None or credit is not None
        if d is None and not has_amount:
            # A heading row: in grouped exports it names the account for the lines below.
            if not _FOOTER.search(first):
                headings.open(first)
            continue
        if d is not None and not has_amount and not any(
                get(r, k) for k in ("amount", "debit", "credit") if m.get(k)):
            zero_rows += 1  # a dated line with both amounts blank: a zero posting, nothing to carry
            continue
        if d is None or not has_amount:
            unreadable.append(row_no)
            continue
        aid = _match(acct_text, acct_no, idx) if (acct_text or acct_no) else None
        if aid is None and not (acct_text or acct_no):
            heading = heading_account()
            if heading in ids:
                aid = heading
            elif heading:
                acct_text = heading
        if aid is None:
            label = (acct_no + " " + acct_text).strip() or "Unnamed account"
            number, name = (acct_no or None, acct_text) if acct_no else _split_number(acct_text)
            aid = number or name or label
            if aid not in known_new:
                known_new[aid] = {"id": aid, "number": number, "name": name or aid, "account_type": None,
                                  "balance": 0.0, "type_source": "unknown"}
            unmatched_rows += 1
        lines.append({
            "account_id": aid, "txn_date": d.isoformat(), "txn_type": get(r, "txn_type") or None,
            "txn_id": get(r, "txn_id") or get(r, "doc_number") or f"row-{row_no}",
            "doc_number": get(r, "doc_number") or None, "counterparty": get(r, "name") or None,
            "memo": (get(r, "memo") or None) and get(r, "memo")[:300],
            "debit": _r2(abs(debit or 0.0)), "credit": _r2(abs(credit or 0.0)),
        })

    # One Amount column: QuickBooks' GL report signs each line in its account's own
    # direction (income and liabilities positive when credited). Read it whichever way
    # makes debits equal credits, unless the user said which.
    sign = m["amount_sign"]
    if m["amount"] and lines:
        net = [l["debit"] - l["credit"] for l in lines]
        debit_positive = _r2(sum(net))
        natural = _r2(sum(-x if types.get(l["account_id"]) in CREDIT_NORMAL else x for l, x in zip(lines, net)))
        if sign is None:
            has_credit_normal = any(types.get(l["account_id"]) in CREDIT_NORMAL for l in lines)
            sign = "natural" if abs(debit_positive) >= 0.01 and abs(natural) < 0.01 and has_credit_normal else "debit"
            if sign == "natural":
                issues.append(_issue("info", "The Amount column is signed in each account's own direction (income and "
                                             "liabilities positive when credited, as QuickBooks' General Ledger report "
                                             "does). Sidwell read it that way because that's the reading where debits "
                                             "equal credits."))
        if sign == "natural":
            for l in lines:
                if types.get(l["account_id"]) in CREDIT_NORMAL:
                    l["debit"], l["credit"] = l["credit"], l["debit"]
        result["mapping"]["amount_sign"] = sign

    for l in lines:  # name the accounts the trial balance doesn't list, so the ledger can show them
        if l["account_id"] in known_new:
            l["account_name"] = known_new[l["account_id"]]["name"]
    if unreadable:
        shown = ", ".join(str(n) for n in unreadable[:5]) + ("…" if len(unreadable) > 5 else "")
        issues.append(_issue("warning", f"{len(unreadable)} row{'s' if len(unreadable) != 1 else ''} had a date or "
                                        f"amount Sidwell couldn't read and {'were' if len(unreadable) != 1 else 'was'} "
                                        f"left out (file row {shown})."))
    if not lines:
        issues.append(_issue("error", "No posting lines with a date and an amount were found. Check the columns."))
        return result
    if known_new:
        names = ", ".join(a["name"] for a in list(known_new.values())[:4]) + ("…" if len(known_new) > 4 else "")
        issues.append(_issue("warning", f"{unmatched_rows} line{'s' if unmatched_rows != 1 else ''} post to "
                                        f"{len(known_new)} account{'s' if len(known_new) != 1 else ''} that aren't on "
                                        f"the trial balance ({names}). They're kept, but stay out of the P&L until "
                                        "a trial balance lists them with a type."))
    dr, cr = _r2(sum(l["debit"] for l in lines)), _r2(sum(l["credit"] for l in lines))
    by_month: Dict[str, List[dict]] = defaultdict(list)
    for l in lines:
        by_month[l["txn_date"][:7]].append(l)
    for month, ls in sorted(by_month.items()):
        diff = _r2(sum(l["debit"] - l["credit"] for l in ls))
        if abs(diff) >= 0.01:
            issues.append(_issue("warning", f"{month}: debits and credits differ by {diff:,.2f}, so the export may "
                                            "be missing lines (filtered by account or cut off at a row limit)."))
    result.update(lines=lines, months=sorted(by_month), new_accounts=list(known_new.values()),
                  sample=lines[:SAMPLE], summary={
                      "lines": len(lines), "debits": dr, "credits": cr,
                      "first_date": min(l["txn_date"] for l in lines), "last_date": max(l["txn_date"] for l in lines),
                      "lines_by_month": {k: len(v) for k, v in sorted(by_month.items())},
                      "zero_amount_rows_skipped": zero_rows, "balance_rows_skipped": balance_rows,
                      "amount_sign": sign if m["amount"] else None,
                  })
    return result


TB_TEMPLATE = (
    "Account number,Account name,Account type,Debit,Credit\n"
    "1000,Operating bank account,Bank,125000.00,\n"
    "1200,Accounts receivable,Accounts Receivable,48000.00,\n"
    "2000,Accounts payable,Accounts Payable,,31000.00\n"
    "3000,Retained earnings,Equity,,90000.00\n"
    "4000,Revenue,Income,,210000.00\n"
    "5000,Cost of sales,Cost of Goods Sold,96000.00,\n"
    "6100,Rent,Expense,62000.00,\n"
)
GL_TEMPLATE = (
    "Date,Account number,Account name,Transaction type,Document number,Name,Memo,Debit,Credit\n"
    "2026-10-03,6100,Rent,Bill,B-1041,Landlord LLC,October rent,6200.00,\n"
    "2026-10-03,2000,Accounts payable,Bill,B-1041,Landlord LLC,October rent,,6200.00\n"
)
CHART_TEMPLATE = (
    "Account number,Account name,Account type\n"
    "1000,Operating bank account,Bank\n"
    "1200,Accounts receivable,Accounts Receivable\n"
    "1500,Equipment,Fixed Asset\n"
    "2000,Accounts payable,Accounts Payable\n"
    "2100,Sales tax payable,Other Current Liability\n"
    "3000,Retained earnings,Equity\n"
    "4000,Revenue,Income\n"
    "5000,Cost of sales,Cost of Goods Sold\n"
    "6100,Rent,Expense\n"
)

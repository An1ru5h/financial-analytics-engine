"""A ledger built from posting lines and account balances.

QuickBooks hands Sidwell finished reports. Most other sources don't: a
NetSuite account gives raw accounting lines, and a customer's export gives a
trial balance and a general-ledger detail file. This module turns those raw
inputs into the standard ledger tables (app/connectors/ledger.py), so every
such source closes exactly like QuickBooks does.

A source supplies three things:
- the chart of accounts, each with an account type (normalised here),
- the posting lines for a date range (debit and credit per line),
- the account balances at a date (debit-minus-credit, from inception).

Signs follow what QuickBooks' own reports show, which the close relies on:
GL amounts are in each account's natural direction (an expense or an asset
goes up with a debit, income or a liability with a credit), P&L amounts are
positive in the normal case, and the trial balance's `balance` is debit minus
credit.
"""
from __future__ import annotations

import re
from collections import defaultdict
from datetime import date, timedelta
from typing import Dict, Iterable, List, Optional, Tuple

import polars as pl

from app.connectors.base import ColumnInfo, TableInfo
from app.connectors.ledger import LEDGER_SCHEMAS, LEDGER_TABLES, LedgerSource, default_period, month_bounds

# Canonical account types (QuickBooks' names, which the close's mapping and
# bank detection already read), and every alias a source or file might use.
BANK = "Bank"
TYPES = (
    "Bank", "Accounts Receivable", "Other Current Asset", "Fixed Asset", "Other Asset",
    "Accounts Payable", "Credit Card", "Other Current Liability", "Long Term Liability", "Equity",
    "Income", "Cost of Goods Sold", "Expense", "Other Income", "Other Expense",
)
_ALIASES = {
    # NetSuite account type ids
    "bank": "Bank", "acctrec": "Accounts Receivable", "othcurrasset": "Other Current Asset",
    "fixedasset": "Fixed Asset", "othasset": "Other Asset", "acctpay": "Accounts Payable",
    "credcard": "Credit Card", "othcurrliab": "Other Current Liability", "longtermliab": "Long Term Liability",
    "equity": "Equity", "income": "Income", "cogs": "Cost of Goods Sold", "expense": "Expense",
    "othincome": "Other Income", "othexpense": "Other Expense", "deferrevenue": "Other Current Liability",
    "deferexpense": "Other Current Asset", "unbilledrec": "Accounts Receivable",
    # Plain words people use in exports
    "cash": "Bank", "cash and cash equivalents": "Bank", "accounts receivable": "Accounts Receivable",
    "receivable": "Accounts Receivable", "other current asset": "Other Current Asset",
    "current asset": "Other Current Asset", "asset": "Other Asset", "fixed asset": "Fixed Asset",
    "other asset": "Other Asset", "accounts payable": "Accounts Payable", "payable": "Accounts Payable",
    "credit card": "Credit Card", "other current liability": "Other Current Liability",
    "current liability": "Other Current Liability", "liability": "Other Current Liability",
    "long term liability": "Long Term Liability", "long-term liability": "Long Term Liability",
    "revenue": "Income", "sales": "Income", "cost of goods sold": "Cost of Goods Sold",
    "cost of sales": "Cost of Goods Sold", "expenses": "Expense", "operating expense": "Expense",
    "operating expenses": "Expense", "other income": "Other Income", "other expense": "Other Expense",
    "other expenses": "Other Expense",
    # Xero, Business Central and Sage names for the same things
    "inventory": "Other Current Asset", "prepayment": "Other Current Asset", "non-current asset": "Other Asset",
    "noncurrent asset": "Other Asset", "non current asset": "Other Asset", "non-current liability": "Long Term Liability",
    "noncurrent liability": "Long Term Liability", "non current liability": "Long Term Liability",
    "direct cost": "Cost of Goods Sold", "direct costs": "Cost of Goods Sold", "cost of revenue": "Cost of Goods Sold",
    "overhead": "Expense", "overheads": "Expense", "depreciation": "Expense", "trading income": "Income",
    "turnover": "Income", "deferred revenue": "Other Current Liability", "deferred expense": "Other Current Asset",
    "unbilled receivable": "Accounts Receivable", "current assets": "Other Current Asset", "assets": "Other Asset",
    "liabilities": "Other Current Liability", "capital": "Equity", "capital and reserves": "Equity",
    "a/r": "Accounts Receivable", "a/p": "Accounts Payable",
}
NON_POSTING = {"nonposting", "non posting", "non-posting", "stat", "statistical"}

PNL_SECTION = {
    "Income": "Income", "Other Income": "Other income", "Cost of Goods Sold": "Cost of goods sold",
    "Expense": "Expenses", "Other Expense": "Other expenses",
}
CREDIT_NORMAL = {"Income", "Other Income", "Accounts Payable", "Credit Card", "Other Current Liability",
                 "Long Term Liability", "Equity"}


def normalise_type(raw: Optional[str]) -> Optional[str]:
    """A source's account type -> one of TYPES, or None when unknown or non-posting."""
    if not raw:
        return None
    key = re.sub(r"\s+", " ", str(raw).strip().lower()).strip(" :*")
    key = re.sub(r"\s*\((a/r|a/p)\)\s*$", "", key)  # QuickBooks: "Accounts receivable (A/R)"
    key = re.sub(r"^(less|plus)\s+", "", key)  # "Less Cost of Sales"
    if key in NON_POSTING:
        return None
    for k in (key, " ".join(_singular(w) for w in key.split())):
        if k in _ALIASES:
            return _ALIASES[k]
        for t in TYPES:
            if k == t.lower():
                return t
    return None


def _singular(word: str) -> str:
    if word.endswith("ies"):
        return word[:-3] + "y"
    if word.endswith("s") and not word.endswith(("ss", "us")):
        return word[:-1]
    return word


# What kind of thing an account is, for comparing two guesses.
TYPE_CLASS = {
    "Bank": "asset", "Accounts Receivable": "asset", "Other Current Asset": "asset", "Fixed Asset": "asset",
    "Other Asset": "asset", "Accounts Payable": "liability", "Credit Card": "liability",
    "Other Current Liability": "liability", "Long Term Liability": "liability", "Equity": "equity",
    "Income": "income", "Other Income": "income", "Cost of Goods Sold": "cogs", "Expense": "expense",
    "Other Expense": "expense",
}
GENERIC_TYPES = {"Other Asset", "Other Current Asset", "Other Current Liability"}

# Ordered: the first rule that matches wins, so the specific phrases come before
# the single words they contain ("Bank charges" is an expense, not a bank;
# "Sales tax payable" a liability, not income).
_NAME_RULES = (
    (r"accumulated (depreciation|amorti[sz]ation)", "Fixed Asset"),
    (r"accounts? payable|trade creditors|creditors control|\ba/p\b", "Accounts Payable"),
    (r"\b(loans?|mortgage|notes? payable|long[- ]term debt|bonds payable)\b", "Long Term Liability"),
    (r"payable|accrued|accruals?\b|deferred (revenue|income)|unearned|customer deposits|payroll liabilit"
     r"|\b(vat|gst|hst)\b|sales tax|withholding|tax(es)? (liabilit|owed|due)", "Other Current Liability"),
    (r"accounts? receivable|trade debtors|debtors control|\ba/r\b", "Accounts Receivable"),
    (r"cost of (goods|sales|revenue)|\bcogs\b", "Cost of Goods Sold"),
    (r"bank (fees|charges|service)|interest expense|commission|depreciation|amorti[sz]ation|\bexpenses?\b"
     r"|bad debts?", "Expense"),
    (r"other income|interest (income|earned|received)|gain on|dividends? (income|received)", "Other Income"),
    (r"\b(income|revenues?|sales|turnover|fees earned)\b", "Income"),
    (r"\b(bank|checking|chequing|cheque|savings|petty cash|cash)\b(?! (discount|back))", "Bank"),
    (r"credit card|\bamex\b|\bvisa\b|mastercard", "Credit Card"),
    (r"retained earnings|opening balance equity|owner'?s? (equity|capital|draw)|share capital|common stock"
     r"|capital stock|drawings|dividends? paid|members'? equity|partners'? (equity|capital)|\bequity\b",
     "Equity"),
    (r"prepaid|prepayments?|inventory|stock on hand|undeposited|deposits? paid|other receivables?", "Other Current Asset"),
    (r"equipment|furniture|vehicles?|machinery|computers? hardware|buildings?|leasehold|plant|fixtures|\bland\b"
     r"|fixed assets?", "Fixed Asset"),
    (r"purchases|direct (costs?|labou?r)|materials|freight in|subcontract", "Cost of Goods Sold"),
    (r"rent|utilities|insurance|salar|wages|payroll|benefits|advertising|marketing|travel|meals|entertainment"
     r"|office|supplies|software|subscriptions?|professional fees|legal|accounting|repairs|maintenance"
     r"|telephone|internet|postage|dues|training|licen[cs]es|charitable|contractors|fees|taxes", "Expense"),
)


def name_guess(name: Optional[str]) -> Tuple[Optional[str], bool]:
    """(type, strong) from the account's name. Every rule but the last is a
    specific phrase ("Sales tax payable", "Depreciation") and counts as strong;
    the last is a list of everyday expense words ("fees", "office") and is weak."""
    low = (name or "").lower()
    if low:
        for i, (pattern, atype) in enumerate(_NAME_RULES):
            if re.search(pattern, low):
                return atype, i < len(_NAME_RULES) - 1
    return None, False


def type_from_name(name: Optional[str]) -> Optional[str]:
    """A best guess from the account's name ("Rent Expense", "Sales tax
    payable"). Used only when an export has no type column and no chart of
    accounts was given, and always reported to the user as a guess."""
    return name_guess(name)[0]


def number_is_strong(number: Optional[str]) -> bool:
    """Leading digits 1-5 (assets to cost of sales) mean the same in nearly every
    chart; 6-9 vary (Sage's 8000s are overheads, others' are other income)."""
    return bool(re.match(r"\s*[1-5]", str(number or "")))


def refine_type(atype: Optional[str], name: Optional[str]) -> Optional[str]:
    """Narrow a broad type ("Assets", "Current Liabilities") using the name, so
    a bank account under an Assets heading is a Bank. Never changes the class."""
    if atype not in GENERIC_TYPES:
        return atype
    guess = type_from_name(name)
    if guess and guess != atype and TYPE_CLASS.get(guess) == TYPE_CLASS[atype]:
        return guess
    return atype


def type_from_number(number: Optional[str], name: Optional[str]) -> Optional[str]:
    """A best guess from the common numbering convention (1 assets, 2
    liabilities, 3 equity, 4 income, 5 cost of sales, 6-7 expenses, 8 other
    income, 9 other expense). Used only when an export has no type column, and
    always reported to the user as a guess."""
    if name and re.search(r"\b(bank|checking|cheque|savings|cash)\b", name, re.I):
        return BANK
    m = re.match(r"\s*(\d)", str(number or ""))
    if not m:
        return None
    return {"1": "Other Current Asset", "2": "Other Current Liability", "3": "Equity", "4": "Income",
            "5": "Cost of Goods Sold", "6": "Expense", "7": "Expense", "8": "Other Income",
            "9": "Other Expense"}[m.group(1)]


def natural_amount(account_type: Optional[str], debit: float, credit: float) -> float:
    return (credit - debit) if account_type in CREDIT_NORMAL else (debit - credit)


def month_of(iso_date: str) -> str:
    return iso_date[:7]


def _r2(x: float) -> float:
    return round(float(x) + 0.0, 2)


class PostingLedger(LedgerSource):
    """Serve the standard ledger tables from accounts, posting lines and
    balances. Subclasses implement the three `_fetch_*` methods."""

    entity: str = ""
    currency: Optional[str] = None
    TABLES = ("accounts",) + LEDGER_TABLES

    # --- what a source provides ----------------------------------------------
    def _fetch_accounts(self) -> List[dict]:
        """[{id, name, number, account_type (raw), full_name}]"""
        raise NotImplementedError

    def _fetch_postings(self, start: date, end: date) -> List[dict]:
        """[{account_id, txn_date (YYYY-MM-DD), txn_type, txn_id, doc_number,
        counterparty, memo, debit, credit}] posted in [start, end]."""
        raise NotImplementedError

    def _fetch_balances(self, as_of: date) -> Dict[str, float]:
        """{account_id: debit-minus-credit balance at the end of `as_of`}."""
        raise NotImplementedError

    # --- accounts ----------------------------------------------------------------
    def accounts(self) -> List[dict]:
        if getattr(self, "_accounts_cache", None) is None:
            out = []
            for a in self._fetch_accounts():
                atype = normalise_type(a.get("account_type"))
                out.append({
                    "id": str(a["id"]), "name": a.get("name") or str(a["id"]),
                    "number": a.get("number"), "account_type": atype,
                    "fully_qualified_name": a.get("full_name") or a.get("name"),
                })
            self._accounts_cache = out
        return self._accounts_cache

    def _by_id(self) -> Dict[str, dict]:
        return {a["id"]: a for a in self.accounts()}

    # --- the ledger contract -----------------------------------------------------------
    def ledger_gl_detail(self, start: date, end: date) -> List[dict]:
        accts = self._by_id()
        rows = []
        for p in sorted(self._fetch_postings(start, end), key=lambda p: (p["txn_date"], str(p.get("txn_id") or ""))):
            a = accts.get(str(p["account_id"]), {})
            rows.append({
                "entity": self.entity, "account_id": str(p["account_id"]),
                "account_name": a.get("name") or str(p["account_id"]), "txn_date": p["txn_date"],
                "txn_type": p.get("txn_type"), "txn_id": None if p.get("txn_id") is None else str(p["txn_id"]),
                "doc_number": p.get("doc_number"), "counterparty": p.get("counterparty"), "memo": p.get("memo"),
                "split_account": None,
                "amount": _r2(natural_amount(a.get("account_type"), p.get("debit") or 0.0, p.get("credit") or 0.0)),
                "currency": self.currency,
            })
        return rows

    def ledger_pnl_by_month(self, start: date, end: date) -> List[dict]:
        accts = self._by_id()
        totals: Dict[Tuple[str, str], float] = defaultdict(float)
        for p in self._fetch_postings(start, end):
            a = accts.get(str(p["account_id"]))
            if not a or a["account_type"] not in PNL_SECTION:
                continue
            # A source that posts by accounting period (NetSuite) gives the
            # period; a transaction dated 31 Oct can belong to November.
            totals[(p.get("period") or month_of(p["txn_date"]), a["id"])] += natural_amount(
                a["account_type"], p.get("debit") or 0.0, p.get("credit") or 0.0)
        rows = []
        for (month, aid), amount in sorted(totals.items()):
            a = accts[aid]
            first, last = month_bounds(date.fromisoformat(f"{month}-01"))
            rows.append({
                "entity": self.entity, "month": month, "month_start": first.isoformat(), "month_end": last.isoformat(),
                "section": PNL_SECTION[a["account_type"]], "account_id": aid, "account_name": a["name"],
                "amount": _r2(amount), "currency": self.currency,
            })
        self._reported_net_income = self._independent_net_income(start, end)
        return rows

    def _independent_net_income(self, start: date, end: date) -> Dict[str, float]:
        """Net income per month from a source other than the posting lines,
        when the source has one. None here."""
        return {}

    def ledger_trial_balance(self, start: date, end: date) -> List[dict]:
        accts = self._by_id()
        rows = []
        for aid, bal in sorted(self._fetch_balances(end).items()):
            if abs(bal) < 0.005:
                continue
            a = accts.get(aid, {})
            rows.append({
                "entity": self.entity, "period_start": start.isoformat(), "period_end": end.isoformat(),
                "account_id": aid, "account_name": a.get("name") or aid,
                "debit": _r2(bal) if bal > 0 else 0.0, "credit": _r2(-bal) if bal < 0 else 0.0,
                "balance": _r2(bal), "currency": self.currency,
            })
        return rows

    def derived_checks(self, month: str) -> Dict[str, str]:
        """Tie-outs that compare a table with itself for this source (so they
        can't fail and prove nothing), with the reason, keyed by check id. The
        close shows them as information, not as a pass."""
        return {}

    # --- SourceConnector plumbing ------------------------------------------------------
    def list_tables(self) -> List[TableInfo]:
        return [TableInfo(name=t, kind="table") for t in self.TABLES]

    def introspect(self, table: str) -> List[ColumnInfo]:
        if table == "accounts":
            cols = [("id", "string"), ("name", "string"), ("number", "string"), ("account_type", "string"),
                    ("fully_qualified_name", "string")]
        elif table in LEDGER_SCHEMAS:
            cols = LEDGER_SCHEMAS[table]
        else:
            raise ValueError(f"Unknown table {table!r}. Must be one of {self.TABLES}.")
        return [ColumnInfo(name=n, raw_type=t, normalized_type=t) for n, t in cols]

    def read_table(self, table: str, columns: Optional[List[str]] = None, limit: Optional[int] = None) -> pl.DataFrame:
        if table == "accounts":
            rows = self.accounts()
        elif table in LEDGER_TABLES:
            start, end = default_period(table)
            rows = {"trial_balance": self.ledger_trial_balance, "pnl_by_month": self.ledger_pnl_by_month,
                    "gl_detail": self.ledger_gl_detail}[table](start, end)
        else:
            raise ValueError(f"Unknown table {table!r}. Must be one of {self.TABLES}.")
        if limit:
            rows = rows[: int(limit)]
        if columns:
            rows = [{c: r.get(c) for c in columns} for r in rows]
        return pl.DataFrame(rows, infer_schema_length=None) if rows else pl.DataFrame()


def months_between(start: date, end: date) -> List[str]:
    out, cur = [], start.replace(day=1)
    while cur <= end:
        out.append(cur.isoformat()[:7])
        cur = (cur + timedelta(days=32)).replace(day=1)
    return out


def sum_balances(lines: Iterable[dict], by_account: Optional[Dict[str, float]] = None, sign: int = 1) -> Dict[str, float]:
    out = dict(by_account or {})
    for p in lines:
        aid = str(p["account_id"])
        out[aid] = out.get(aid, 0.0) + sign * ((p.get("debit") or 0.0) - (p.get("credit") or 0.0))
    return out

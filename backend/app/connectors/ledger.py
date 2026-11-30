"""The standard ledger contract.

Every accounting source Sidwell closes on -- QuickBooks today, an ERP such as
NetSuite or Business Central later, or a trial-balance/GL file export --
provides the same four period-aware tables with the same columns. The close
pipeline (periods, snapshots, mappings, tie-out, variances) only ever reads
these shapes, so adding a source means writing one connector, never touching
close logic.

Conventions shared by every implementation:
- Dates are ISO strings (YYYY-MM-DD); months are YYYY-MM.
- `entity` names the legal entity / company the row belongs to. Single-company
  sources (QuickBooks) use the company name.
- `currency` is the ISO code the amounts are stated in, as the source reports it.
- Amounts are numbers as the source reports them -- no sign flipping, no FX.
  `balance` on the trial balance is debit minus credit.
- Rows are leaf accounts / postings only: no section headers, subtotals or totals.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from datetime import date, timedelta
from typing import Dict, List, Optional, Tuple

LEDGER_TABLES = ("trial_balance", "pnl_by_month", "gl_detail")

LEDGER_SCHEMAS: Dict[str, List[tuple]] = {
    "trial_balance": [
        ("entity", "string"),
        ("period_start", "date"),
        ("period_end", "date"),
        ("account_id", "string"),
        ("account_name", "string"),
        ("debit", "number"),
        ("credit", "number"),
        ("balance", "number"),
        ("currency", "string"),
    ],
    "pnl_by_month": [
        ("entity", "string"),
        ("month", "string"),
        ("month_start", "date"),
        ("month_end", "date"),
        ("section", "string"),
        ("account_id", "string"),
        ("account_name", "string"),
        ("amount", "number"),
        ("currency", "string"),
    ],
    "gl_detail": [
        ("entity", "string"),
        ("account_id", "string"),
        ("account_name", "string"),
        ("txn_date", "date"),
        ("txn_type", "string"),
        ("txn_id", "string"),
        ("doc_number", "string"),
        ("counterparty", "string"),
        ("memo", "string"),
        ("split_account", "string"),
        ("amount", "number"),
        ("currency", "string"),
    ],
}


class LedgerSource(ABC):
    """Mixin for connectors that can serve the standard ledger tables for any
    date range. Connectors expose the same tables through read_table() with a
    default range (see default_period) so they can be previewed and added as
    datasets; the close pipeline calls these methods with explicit dates."""

    @abstractmethod
    def ledger_trial_balance(self, start: date, end: date) -> List[dict]: ...

    @abstractmethod
    def ledger_pnl_by_month(self, start: date, end: date) -> List[dict]: ...

    @abstractmethod
    def ledger_gl_detail(self, start: date, end: date) -> List[dict]: ...

    def reported_net_income(self) -> Dict[str, float]:
        """Net income per month (YYYY-MM) as the source itself reported it
        on the last ledger_pnl_by_month() call -- an independent total the
        close tie-out compares Sidwell's own sum against. Empty when the
        source doesn't report one."""
        return dict(getattr(self, "_reported_net_income", {}) or {})


def month_bounds(d: date) -> Tuple[date, date]:
    """First and last day of the month containing d."""
    first = d.replace(day=1)
    next_first = (first + timedelta(days=32)).replace(day=1)
    return first, next_first - timedelta(days=1)


def default_period(table: str, today: Optional[date] = None) -> Tuple[date, date]:
    """The range read_table() uses when no period is given: the last full
    calendar month for the trial balance and GL detail, the trailing twelve
    full months for the monthly P&L."""
    today = today or date.today()
    last_month_end = today.replace(day=1) - timedelta(days=1)
    last_month_start = last_month_end.replace(day=1)
    if table == "pnl_by_month":
        start = last_month_start
        for _ in range(11):
            start = (start - timedelta(days=1)).replace(day=1)
        return start, last_month_end
    return last_month_start, last_month_end


def validate_range(start: date, end: date) -> None:
    if start > end:
        raise ValueError(f"Period start {start.isoformat()} is after its end {end.isoformat()}.")

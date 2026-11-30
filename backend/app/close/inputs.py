"""Inputs the ledger doesn't have: a bank statement (bank portal stand-in)
and a budget (planning tool stand-in).

A real customer supplies both. For a sandbox ledger the PoC generates them,
deterministically, and labels them as generated everywhere they appear. The
bank statement is built from the ledger's own cash postings with a few
deliberate differences, listed in its `notes`, so the reconciliation has
real work to do. The matching code never reads those notes.
"""
from __future__ import annotations

import hashlib
from collections import defaultdict
from datetime import date, timedelta
from statistics import mean
from typing import Dict, List, Optional


def _r2(x: float) -> float:
    return round(float(x) + 0.0, 2)


def _stable_unit(*parts: str) -> float:
    """A stable number in [0, 1) from the given strings."""
    digest = hashlib.sha256(":".join(parts).encode()).hexdigest()
    return int(digest[:8], 16) / 0x100000000


def generate_demo_budget(pnl_rows: List[dict], month: str) -> dict:
    """A budget for `month` per P&L account: the account's average monthly
    actual over the months before `month` (or `month` itself if it has no
    history), scaled by a stable per-account factor between 0.80 and 1.20,
    so some lines land over budget and some under."""
    by_account: Dict[str, Dict[str, float]] = defaultdict(lambda: defaultdict(float))
    meta: Dict[str, dict] = {}
    for r in pnl_rows:
        if r["month"] > month:
            continue
        by_account[r["account_id"]][r["month"]] += r["amount"]
        meta[r["account_id"]] = {"account_name": r["account_name"], "section": r["section"]}

    lines = []
    for account_id, months in sorted(by_account.items()):
        history = [v for m, v in months.items() if m < month and v]
        base = mean(history) if history else months.get(month, 0.0)
        if not base:
            continue
        factor = 0.80 + 0.40 * _stable_unit(account_id, month)
        raw = base * factor
        amount = round(raw / 10) * 10 if abs(raw) >= 50 else _r2(raw)
        lines.append({"account_id": account_id, **meta[account_id], "amount": float(amount)})

    return {
        "label": "Demo budget (generated)",
        "generated": True,
        "month": month,
        "basis": (
            "Generated for the sandbox: each account's average monthly actual before this month, "
            "scaled by a fixed factor between 0.80 and 1.20. Not a real plan; replace with your budget."
        ),
        "lines": lines,
    }


_DEPOSIT_LAG_DAYS = 1
_PAYMENT_LAG_DAYS = 2
_CHECK_LAG_DAYS = 3


def generate_demo_bank_statement(
    bank_postings: List[dict],
    account_id: str,
    account_name: str,
    period_start: date,
    period_end: date,
    book_closing_balance: float,
) -> dict:
    """A bank statement for one bank account and one month, built from the
    ledger's postings to that account:

    - each posting clears 1–3 days after its ledger date (within the month);
    - the last cheque paid in the month hasn't cleared yet (outstanding);
    - the bank charged a service fee the books don't have yet;
    - an unidentified ACH credit arrived that nobody recorded.
    """
    postings = sorted(bank_postings, key=lambda p: (p["txn_date"], str(p.get("txn_id") or "")))
    cheques = [
        p for p in postings
        if (p.get("amount") or 0) < 0 and "check" in (p.get("txn_type") or "").lower()
    ]
    payments = [p for p in postings if (p.get("amount") or 0) < 0]
    held = (cheques or payments or [None])[-1]

    lines = []
    for p in postings:
        if p is held:
            continue
        amount = p.get("amount") or 0.0
        txn_type = p.get("txn_type") or ""
        lag = _DEPOSIT_LAG_DAYS if amount > 0 else (_CHECK_LAG_DAYS if "check" in txn_type.lower() else _PAYMENT_LAG_DAYS)
        cleared = min(date.fromisoformat(p["txn_date"]) + timedelta(days=lag), period_end)
        description = " ".join(
            part for part in (txn_type.upper(), p.get("doc_number") or "", p.get("counterparty") or "") if part
        )
        lines.append({"date": cleared.isoformat(), "description": description, "amount": _r2(amount)})

    lines.append({"date": period_end.isoformat(), "description": "MONTHLY SERVICE FEE", "amount": -15.0})
    ach_day = min(period_start + timedelta(days=23), period_end)
    lines.append({"date": ach_day.isoformat(), "description": "ACH CREDIT REF 88213 UNIDENTIFIED", "amount": 620.0})

    lines.sort(key=lambda line: (line["date"], line["description"]))
    for i, line in enumerate(lines, start=1):
        line["id"] = f"B{i:04d}"

    opening = _r2(book_closing_balance - sum(p.get("amount") or 0.0 for p in postings))
    closing = _r2(opening + sum(line["amount"] for line in lines))
    notes = [
        "Generated from the ledger's own postings to this account; each clears 1–3 days after its ledger date.",
        "Planted for the demo: one cheque not yet cleared, a $15.00 bank fee and a $620.00 unidentified ACH credit.",
    ]
    if held is not None:
        notes[1] = (
            f"Planted for the demo: {held.get('txn_type')} {held.get('doc_number') or ''} "
            f"to {held.get('counterparty') or 'a payee'} ({held.get('amount'):,.2f}) not yet cleared, "
            "a $15.00 bank fee and a $620.00 unidentified ACH credit."
        ).replace("  ", " ")
    return {
        "label": "Demo bank statement (generated)",
        "generated": True,
        "account_id": account_id,
        "account_name": account_name,
        "period_start": period_start.isoformat(),
        "period_end": period_end.isoformat(),
        "opening_balance": opening,
        "closing_balance": closing,
        "lines": lines,
        "notes": notes,
    }


def pick_bank_account(accounts: List[dict], gl_rows: List[dict]) -> Optional[dict]:
    """The bank-type account with the most postings in the period."""
    banks = {a["id"]: a for a in accounts if (a.get("account_type") or "").lower() == "bank"}
    if not banks:
        return None
    counts: Dict[str, int] = defaultdict(int)
    for r in gl_rows:
        if r["account_id"] in banks:
            counts[r["account_id"]] += 1
    best = max(banks, key=lambda aid: (counts.get(aid, 0), aid))
    return banks[best] if counts.get(best) else None

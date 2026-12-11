"""Exception rules. Each has an id, a name, settings a user can change, and a
function returning flags that cite the exact transactions behind them."""
from __future__ import annotations

import copy
import re
from collections import defaultdict
from datetime import date, timedelta
from typing import Dict, List

from app.close.checks import r2, reconcile_bank

RULES: Dict[str, dict] = {
    "receipt_without_bill": {
        "letter": "A", "name": "Stock received with no bill",
        "description": "A goods receipt with no bill from the same supplier, for the same amount, within N days.",
        "params": {"days": {"label": "Days to wait for the bill", "value": 14, "min": 1, "max": 120},
                   "amount_tolerance_pct": {"label": "Amount tolerance (%)", "value": 1.0, "min": 0, "max": 20}},
    },
    "duplicate_invoice": {
        "letter": "B", "name": "Duplicate invoice",
        "description": "Two invoices to the same customer for the same amount within N days of each other.",
        "params": {"window_days": {"label": "Days apart", "value": 3, "min": 0, "max": 31}},
    },
    "bank_ledger_unmatched": {
        "letter": "C", "name": "Bank and ledger don't match",
        "description": "A bank line with no ledger entry of the same amount, or a ledger cash entry not on the "
                       "statement. A match is the same amount, cleared 0 to N days after the ledger date.",
        "params": {"window_days": {"label": "Clearing window (days)", "value": 5, "min": 0, "max": 30}},
    },
    "cutoff_late_invoice": {
        "letter": "D", "name": "Invoice in the wrong period",
        "description": "An invoice dated in the N days after quarter end whose description refers to a date "
                       "inside the quarter.",
        "params": {"days_after": {"label": "Days after quarter end to check", "value": 10, "min": 1, "max": 60}},
    },
    "materiality": {
        "letter": "M", "name": "Materiality",
        "description": "A variance is material when it is at least the larger of the amount and the % of budget "
                       "(or of the prior month).",
        "params": {"amount": {"label": "Amount (A$)", "value": 5000.0, "min": 0, "max": 1_000_000},
                   "pct": {"label": "% of budget", "value": 10.0, "min": 0, "max": 100}},
    },
    "tieout_tolerance": {
        "letter": "T", "name": "Tie-out tolerance",
        "description": "Reported and calculated figures match when they differ by no more than this.",
        "params": {"amount": {"label": "Tolerance (A$)", "value": 1.0, "min": 0, "max": 100_000}},
    },
}

RECEIPT = re.compile(r"item receipt|goods receipt|receipt of goods|\bgrn\b", re.I)
BILL = re.compile(r"^(bill|supplier invoice|purchase invoice|purchase|expense)$", re.I)
INVOICE = re.compile(r"^(invoice|sales invoice|tax invoice)$", re.I)
OPENING = re.compile(r"opening", re.I)
MONTH_ABBR = {m: i for i, m in enumerate(["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct",
                                          "nov", "dec"], start=1)}


def default_params() -> Dict[str, Dict[str, float]]:
    return {rid: {k: p["value"] for k, p in r["params"].items()} for rid, r in RULES.items()}


def catalogue(params: Dict[str, Dict[str, float]]) -> List[dict]:
    out = []
    for rid, r in RULES.items():
        item = copy.deepcopy(r)
        item["id"] = rid
        for k in item["params"]:
            item["params"][k]["value"] = params[rid][k]
        out.append(item)
    return out


def transactions(gl_lines: List[dict]) -> Dict[str, dict]:
    """txn_id -> one row per transaction: its date, type, counterparty and size."""
    out: Dict[str, dict] = {}
    for l in gl_lines:
        t = out.get(l["txn_id"])
        if t is None:
            t = out[l["txn_id"]] = {"txn_id": l["txn_id"], "entity": l["entity"], "date": l["date"],
                                    "month": l["month"], "doc": l["doc"], "txn_type": l["txn_type"],
                                    "counterparty": l["counterparty"], "memo": l["memo"], "amount": 0.0,
                                    "line_ids": [], "accounts": set(), "income_account": None}
        t["line_ids"].append(l["line_id"])
        t["amount"] = max(t["amount"], abs(l["amount"]))
        t["accounts"].add(l["account_name"])
        if l["section"] == "Revenue":
            t["income_account"] = l["account_key"]
    return out


def _money(x: float) -> str:
    return f"A${abs(x):,.2f}"


def _ref(t: dict) -> str:
    return t.get("doc") or t["txn_id"]


def _flag(rule_id: str, entity: str, month: str, title: str, detail: str, amount: float,
          txn_ids: List[str], severity: str = "issue", checks: List[str] = (), settings: dict = None,
          **extra) -> dict:
    """One finding. `why` says which rule fired, with the settings in force for
    this run (a snapshot, not the current ones), and each check that led to it,
    with the values involved, so a reviewer can follow the reasoning and change
    the rule if it's wrong."""
    r = RULES[rule_id]
    return {"id": f"{r['letter']}-{entity}-{'-'.join(txn_ids) if txn_ids else extra.get('bank_ids', [''])[0]}",
            "rule_id": rule_id, "rule": r["name"], "letter": r["letter"],
            "entity": entity, "month": month, "title": title, "detail": detail, "amount": r2(amount),
            "txn_ids": txn_ids, "severity": severity, "bank_ids": extra.get("bank_ids", []),
            "account_key": extra.get("account_key"),
            "why": {"rule": {"id": rule_id, "letter": r["letter"], "name": r["name"], "description": r["description"]},
                    "settings": [{"key": k, "label": p["label"], "value": (settings or {}).get(k, p["value"])}
                                 for k, p in r["params"].items()],
                    "checks": list(checks)}}


def receipt_without_bill(txns: Dict[str, dict], params: dict, quarter_end: date) -> List[dict]:
    n, tol = int(params["days"]), float(params["amount_tolerance_pct"]) / 100
    receipts = sorted((t for t in txns.values() if RECEIPT.search(t["txn_type"] or "")), key=lambda t: t["date"])
    bills = [t for t in txns.values() if BILL.match((t["txn_type"] or "").strip())]
    used, flags = set(), []
    for r in receipts:
        rd = date.fromisoformat(r["date"])
        if rd + timedelta(days=n) > quarter_end:
            continue  # not overdue yet at quarter end
        best = None
        for b in bills:
            if b["txn_id"] in used or b["entity"] != r["entity"] or b["counterparty"] != r["counterparty"]:
                continue
            days = (date.fromisoformat(b["date"]) - rd).days
            if 0 <= days <= n and abs(b["amount"] - r["amount"]) <= tol * r["amount"] + 0.005:
                if best is None or days < best[1]:
                    best = (b, days)
        if best:
            used.add(best[0]["txn_id"])
            continue
        lo, hi = r["amount"] * (1 - tol), r["amount"] * (1 + tol)
        due = rd + timedelta(days=n)
        checks = [
            f"Goods receipt {_ref(r)} on {r['date']} for {_money(r['amount'])} from {r['counterparty'] or 'an unnamed supplier'}.",
            f"Looked for a bill or expense from {r['counterparty'] or 'that supplier'} in {r['entity']} for "
            f"{_money(lo)} to {_money(hi)} ({tol * 100:g}% either way), dated {r['date']} to {due.isoformat()}.",
        ]
        same = [b for b in bills if b["entity"] == r["entity"] and b["counterparty"] == r["counterparty"]]
        if not same:
            checks.append(f"There are no bills from {r['counterparty'] or 'that supplier'} anywhere in the ledger.")
        else:
            near = min(same, key=lambda b: (abs((date.fromisoformat(b["date"]) - rd).days),
                                            abs(b["amount"] - r["amount"])))
            gap = (date.fromisoformat(near["date"]) - rd).days
            why_not = (f"it is dated {abs(gap)} days {'before' if gap < 0 else 'after'} the receipt" if not 0 <= gap <= n
                       else "it was already matched to another receipt" if near["txn_id"] in used
                       else f"its amount differs by {abs(near['amount'] - r['amount']) / max(r['amount'], 0.01) * 100:.1f}%")
            checks.append(f"None matched. The closest, {_ref(near)} on {near['date']} for {_money(near['amount'])}, "
                          f"doesn't count because {why_not}.")
        checks.append(f"The {n} days ran out on {due.isoformat()}, on or before quarter end ({quarter_end.isoformat()}), "
                      "so the bill is overdue rather than not yet due.")
        flags.append(_flag(
            "receipt_without_bill", r["entity"], r["month"],
            f"{r['counterparty'] or 'Supplier'}: stock received {r['date']} with no bill after {n} days",
            f"{r['doc'] or r['txn_id']} for A${r['amount']:,.2f} was received on {r['date']}. No bill from the same "
            f"supplier within {tol * 100:g}% of that amount was entered in the {n} days after. Stock is on the "
            f"books with no cost or payable to match it.",
            r["amount"], [r["txn_id"]], checks=checks, settings=params))
    return flags


def duplicate_invoice(txns: Dict[str, dict], params: dict) -> List[dict]:
    window = int(params["window_days"])
    groups = defaultdict(list)
    for t in txns.values():
        if INVOICE.match((t["txn_type"] or "").strip()) and t["counterparty"]:
            groups[(t["entity"], t["counterparty"])].append(t)
    flags = []
    for (ent, cp), items in groups.items():
        items.sort(key=lambda t: (t["date"], t["doc"]))
        for i, a in enumerate(items):
            for b in items[i + 1:]:
                gap = (date.fromisoformat(b["date"]) - date.fromisoformat(a["date"])).days
                if gap > window:
                    break
                if abs(a["amount"] - b["amount"]) < 0.005:
                    same_memo = a["memo"] and a["memo"] == b["memo"]
                    flags.append(_flag(
                        "duplicate_invoice", ent, b["month"],
                        f"{cp}: invoiced A${b['amount']:,.2f} twice, {gap} day{'s' if gap != 1 else ''} apart",
                        f"{a['doc'] or a['txn_id']} ({a['date']}) and {b['doc'] or b['txn_id']} ({b['date']}) are for "
                        f"the same customer and amount{' with the same description' if same_memo else ''}. If the "
                        f"second is a re-run, revenue and receivables are overstated by A${b['amount']:,.2f}.",
                        b["amount"], [a["txn_id"], b["txn_id"]], account_key=b["income_account"], settings=params,
                        checks=[f"Invoice {_ref(a)} on {a['date']} to {cp} for {_money(a['amount'])}.",
                                f"Invoice {_ref(b)} on {b['date']} to the same customer for the same amount"
                                f"{', with the same description' if same_memo else ''}.",
                                f"They are {gap} day{'s' if gap != 1 else ''} apart; the rule flags pairs up to "
                                f"{window} days apart."]))
    return flags


def bank_ledger_unmatched(gl_lines: List[dict], bank: dict, params: dict, start: date, end: date) -> tuple:
    window = int(params["window_days"])
    flags, recs = [], {}
    if not bank:
        return flags, recs
    for ent in sorted({l["entity"] for l in bank["lines"]}):
        postings = [{"txn_date": l["date"], "txn_id": l["txn_id"], "amount": l["amount"], "line_id": l["line_id"],
                     "counterparty": l["counterparty"], "txn_type": l["txn_type"]}
                    for l in gl_lines if l["entity"] == ent and l["account_type"] == "bank"
                    and start.isoformat() <= l["date"] <= end.isoformat() and not OPENING.search(l["txn_type"] or "")]
        book_closing = sum(l["amount"] for l in gl_lines if l["entity"] == ent and l["account_type"] == "bank"
                           and l["date"] <= end.isoformat())
        lines = [b for b in bank["lines"] if b["entity"] == ent and start.isoformat() <= b["date"] <= end.isoformat()]
        bal = bank["balances"].get(ent) or {}
        closing = bal.get("closing")
        statement = {"account_id": ent, "account_name": f"{ent} bank", "lines": lines,
                     "closing_balance": closing if closing is not None else 0.0}
        rec = reconcile_bank(postings, statement, book_closing, window_days=window)
        rec["has_closing_balance"] = closing is not None
        recs[ent] = {k: rec[k] for k in ("book_balance", "bank_balance", "outstanding_total", "not_in_books_total",
                                         "adjusted_book_balance", "unexplained_difference", "reconciled",
                                         "match_rule", "has_closing_balance")}
        recs[ent]["matched"] = len(rec["matched"])
        for b in rec["unmatched_bank"]:
            flags.append(_flag(
                "bank_ledger_unmatched", ent, b["date"][:7],
                f"Bank {'debit' if b['amount'] < 0 else 'credit'} of A${abs(b['amount']):,.2f} on {b['date']} "
                f"has no ledger entry",
                f"'{b['description']}' is on the {ent} statement. No ledger cash entry for the same amount was "
                f"dated 0-{window} days before it, so the books are missing it.",
                abs(b["amount"]), [], bank_ids=[b["id"]], settings=params,
                checks=[f"Bank line {b['id']} on {b['date']}: '{b['description']}', {_money(b['amount'])} "
                        f"{'out' if b['amount'] < 0 else 'in'}.",
                        f"Looked for a ledger cash entry in {ent} for the same amount, dated 0 to {window} days "
                        "before it. None found."]))
        for p in rec["unmatched_ledger"]:
            late = (end - date.fromisoformat(p["txn_date"])).days <= window
            flags.append(_flag(
                "bank_ledger_unmatched", ent, p["txn_date"][:7],
                f"Ledger cash entry of A${abs(p['amount']):,.2f} on {p['txn_date']} isn't on the statement",
                ("Dated in the last days of the quarter, so it may simply not have cleared yet." if late else
                 f"No bank line for the same amount 0-{window} days later."),
                abs(p["amount"]), [p["txn_id"]], severity="timing" if late else "issue", settings=params,
                checks=[f"Ledger cash entry {p['txn_id'].split('|', 1)[-1]} on {p['txn_date']} for {_money(p['amount'])}.",
                        f"Looked for a bank line of the same amount dated 0 to {window} days later. None found.",
                        (f"It is within {window} days of quarter end ({end.isoformat()}), so it is treated as "
                         "timing, not an issue." if late else
                         f"It is more than {window} days before quarter end, so it should have cleared.")]))
    return flags, recs


_DATE_REF = re.compile(
    r"\b(?:(\d{1,2})(?:st|nd|rd|th)?\s+)?(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?\s+(20\d\d)\b"
    r"|\b(\d{1,2})/(\d{1,2})/(20\d\d)\b", re.I)


def _referenced_months(text: str) -> List[str]:
    out = []
    for m in _DATE_REF.finditer(text or ""):
        if m.group(2):
            out.append(f"{m.group(3)}-{MONTH_ABBR[m.group(2).lower()[:3]]:02d}")
        else:
            out.append(f"{m.group(6)}-{int(m.group(5)):02d}")
    return out


def cutoff_late_invoice(txns: Dict[str, dict], params: dict, end: date, months: List[str]) -> List[dict]:
    n = int(params["days_after"])
    flags = []
    for t in txns.values():
        if not INVOICE.match((t["txn_type"] or "").strip()):
            continue
        d = date.fromisoformat(t["date"])
        if not (end < d <= end + timedelta(days=n)):
            continue
        refs = [m for m in _referenced_months(t["memo"]) if m in months]
        if not refs:
            continue
        flags.append(_flag(
            "cutoff_late_invoice", t["entity"], refs[0],
            f"{t['counterparty'] or 'Customer'}: A${t['amount']:,.2f} invoiced {t['date']} for {refs[0]}",
            f"{t['doc'] or t['txn_id']} is dated after quarter end, but its description ('{t['memo']}') puts the "
            f"sale in {refs[0]}. Revenue for that month is understated by A${t['amount']:,.2f} in the ledger.",
            t["amount"], [t["txn_id"]], account_key=t["income_account"], settings=params,
            checks=[f"Invoice {_ref(t)} is dated {t['date']}, {(d - end).days} days after quarter end "
                    f"({end.isoformat()}); the rule checks the first {n} days.",
                    f"Its description '{t['memo']}' refers to {refs[0]}, which is inside the quarter."]))
    return flags

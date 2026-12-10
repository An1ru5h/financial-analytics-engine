"""The fixed-code half of the close: mapping, tie-outs, bank reconciliation
and variances. Pure functions over standard ledger rows
(app/connectors/ledger.py); no AI, no I/O."""
from __future__ import annotations

from collections import defaultdict
from datetime import date
from typing import Dict, List, Optional

TOLERANCE = 0.01  # one cent

# P&L sections as the ledger reports them -> reporting line, and the sign that
# turns a reported amount into its effect on net income.
SECTION_LINES = {
    "Income": "Revenue",
    "Other income": "Other income",
    "Cost of goods sold": "Cost of sales",
    "Expenses": "Operating expenses",
    "Other expenses": "Other expenses",
}
SECTION_SIGN = {"Income": 1, "Other income": 1, "Cost of goods sold": -1, "Expenses": -1, "Other expenses": -1}

# Ledger account types -> reporting line, for accounts the P&L report didn't
# place in a section.
ACCOUNT_TYPE_LINES = {
    "income": "Revenue",
    "other income": "Other income",
    "cost of goods sold": "Cost of sales",
    "expense": "Operating expenses",
    "other expense": "Other expenses",
}


def r2(x: float) -> float:
    return round(float(x) + 0.0, 2)


def same(a: float, b: float, tol: float = TOLERANCE) -> bool:
    return abs((a or 0.0) - (b or 0.0)) < tol


# --- mapping ------------------------------------------------------------------

def auto_mapping(accounts: List[dict], pnl_rows: List[dict]) -> dict:
    """Mapping v1: every P&L account onto a reporting line, from the section
    the ledger's P&L puts it in, else from its account type."""
    lines: Dict[str, dict] = {}
    for r in pnl_rows:
        line = SECTION_LINES.get(r.get("section"))
        if line and r["account_id"] not in lines:
            lines[r["account_id"]] = {
                "account_name": r["account_name"],
                "line": line,
                "basis": f"P&L section '{r['section']}'",
            }
    for a in accounts:
        line = ACCOUNT_TYPE_LINES.get((a.get("account_type") or "").lower())
        if line and a["id"] not in lines:
            lines[a["id"]] = {"account_name": a.get("name"), "line": line, "basis": f"account type '{a.get('account_type')}'"}
    return {
        "version": "v1",
        "label": "v1 · generated from the ledger's P&L sections and account types",
        "lines": lines,
    }


# --- tie-outs -------------------------------------------------------------------

def _check(check_id: str, name: str, expected: float, actual: float, detail: str,
           sources: List[str], breaks: Optional[List[dict]] = None, status: Optional[str] = None) -> dict:
    ok = same(expected, actual) and not breaks
    return {
        "id": check_id,
        "name": name,
        "status": status or ("pass" if ok else "fail"),
        "expected": r2(expected),
        "actual": r2(actual),
        "difference": r2(actual - expected),
        "detail": detail,
        "sources": sources,
        "breaks": breaks or [],
    }


def tie_out_checks(
    month: str,
    tb: List[dict],
    tb_prior: List[dict],
    pnl_rows: List[dict],
    reported_net_income: Dict[str, float],
    gl: List[dict],
    mapping: dict,
    bank_account_id: Optional[str],
) -> List[dict]:
    checks = []

    debits = sum(r["debit"] or 0.0 for r in tb)
    credits = sum(r["credit"] or 0.0 for r in tb)
    checks.append(_check(
        "tb_balances", "Trial balance balances (debits = credits)", debits, credits,
        f"{len(tb)} accounts on the trial balance at month end.", ["Trial balance"],
    ))

    month_rows = [r for r in pnl_rows if r["month"] == month]
    gl_by_account: Dict[str, float] = defaultdict(float)
    for p in gl:
        gl_by_account[p["account_id"]] += p["amount"] or 0.0
    breaks = []
    for r in month_rows:
        posted = gl_by_account.get(r["account_id"], 0.0)
        if not same(abs(posted), abs(r["amount"])):
            breaks.append({"account_id": r["account_id"], "account_name": r["account_name"],
                           "pnl": r2(r["amount"]), "gl": r2(posted), "difference": r2(abs(posted) - abs(r["amount"]))})
    pnl_abs = sum(abs(r["amount"]) for r in month_rows)
    gl_abs = sum(abs(gl_by_account.get(r["account_id"], 0.0)) for r in month_rows)
    checks.append(_check(
        "pnl_vs_gl", "P&L agrees to GL postings, account by account", pnl_abs, gl_abs,
        f"{len(month_rows) - len(breaks)} of {len(month_rows)} P&L accounts agree to the sum of their GL postings.",
        ["P&L by month", "GL detail"], breaks,
    ))

    ours = sum(SECTION_SIGN.get(r["section"], 0) * r["amount"] for r in month_rows
               if r["account_id"] in mapping["lines"])
    if month in reported_net_income:
        checks.append(_check(
            "net_income", "Mapped P&L lines add up to the ledger's reported net income",
            reported_net_income[month], ours,
            "Sidwell's net income from the mapped lines vs the net income the ledger reports for the month.",
            ["P&L by month", f"Mapping {mapping['version']}"],
        ))

    active = {r["account_id"]: r["account_name"] for r in month_rows if r["amount"]}
    unmapped = [{"account_id": a, "account_name": n} for a, n in active.items() if a not in mapping["lines"]]
    checks.append(_check(
        "mapping_complete", "Every P&L account with activity is mapped",
        len(active), len(active) - len(unmapped),
        f"{len(active) - len(unmapped)} of {len(active)} active P&L accounts mapped with mapping {mapping['version']}.",
        [f"Mapping {mapping['version']}"], unmapped,
    ))

    if bank_account_id:
        def balance(rows):
            return next((r["balance"] for r in rows if r["account_id"] == bank_account_id), 0.0)
        opening, closing = balance(tb_prior), balance(tb)
        movement = sum(p["amount"] or 0.0 for p in gl if p["account_id"] == bank_account_id)
        name = next((r["account_name"] for r in tb if r["account_id"] == bank_account_id), bank_account_id)
        checks.append(_check(
            "bank_rollforward", f"{name}: opening balance + postings = closing balance",
            closing, opening + movement,
            f"Prior month-end balance {opening:,.2f} plus {movement:,.2f} of postings this month vs month-end balance {closing:,.2f}.",
            ["Trial balance (prior month)", "GL detail", "Trial balance"],
        ))
    return checks


# --- bank reconciliation --------------------------------------------------------

MATCH_WINDOW_DAYS = 5


def reconcile_bank(ledger_postings: List[dict], statement: dict, book_closing: float,
                   window_days: int = MATCH_WINDOW_DAYS) -> dict:
    """Match each ledger posting to one bank line with the same amount, dated
    0–window_days days after it (closest first). What's left on either side is
    an outstanding item or something the books don't have yet."""
    bank_lines = sorted(statement["lines"], key=lambda b: (b["date"], b["id"]))
    used = set()
    matched, unmatched_ledger = [], []
    for p in sorted(ledger_postings, key=lambda p: (p["txn_date"], str(p.get("txn_id") or ""))):
        pdate = date.fromisoformat(p["txn_date"])
        best = None
        for b in bank_lines:
            if b["id"] in used or not same(b["amount"], p["amount"] or 0.0):
                continue
            days = (date.fromisoformat(b["date"]) - pdate).days
            if 0 <= days <= window_days and (best is None or days < best[1]):
                best = (b, days)
        if best:
            used.add(best[0]["id"])
            matched.append({"ledger": p, "bank": best[0], "days_to_clear": best[1]})
        else:
            unmatched_ledger.append(p)
    unmatched_bank = [b for b in bank_lines if b["id"] not in used]

    outstanding = sum(p["amount"] or 0.0 for p in unmatched_ledger)
    not_in_books = sum(b["amount"] for b in unmatched_bank)
    adjusted_book = book_closing - outstanding + not_in_books
    unexplained = statement["closing_balance"] - adjusted_book
    return {
        "account_id": statement["account_id"],
        "account_name": statement["account_name"],
        "book_balance": r2(book_closing),
        "bank_balance": r2(statement["closing_balance"]),
        "outstanding_total": r2(outstanding),
        "not_in_books_total": r2(not_in_books),
        "adjusted_book_balance": r2(adjusted_book),
        "unexplained_difference": r2(unexplained),
        "reconciled": same(unexplained, 0.0),
        "matched": matched,
        "unmatched_ledger": unmatched_ledger,
        "unmatched_bank": unmatched_bank,
        "match_rule": f"Same amount, bank date 0–{window_days} days after the ledger date, closest first.",
    }


# --- variances --------------------------------------------------------------------

def materiality_threshold(budget: float, mat_abs: float, mat_pct: float) -> float:
    return max(mat_abs, mat_pct * abs(budget))


def compute_variances(pnl_rows: List[dict], month: str, prior_month: str, budget: dict,
                      mapping: dict, mat_abs: float, mat_pct: float) -> List[dict]:
    actual: Dict[str, float] = defaultdict(float)
    prior: Dict[str, float] = defaultdict(float)
    meta: Dict[str, dict] = {}
    for r in pnl_rows:
        if r["month"] == month:
            actual[r["account_id"]] += r["amount"]
        elif r["month"] == prior_month:
            prior[r["account_id"]] += r["amount"]
        else:
            continue
        meta.setdefault(r["account_id"], {"account_name": r["account_name"], "section": r["section"]})
    budgeted: Dict[str, float] = {}
    for b in budget.get("lines", []):
        budgeted[b["account_id"]] = b["amount"]
        meta.setdefault(b["account_id"], {"account_name": b["account_name"], "section": b["section"]})

    out = []
    for account_id, m in meta.items():
        a, b, p = actual.get(account_id, 0.0), budgeted.get(account_id, 0.0), prior.get(account_id, 0.0)
        if not (a or b or p):
            continue
        variance = a - b
        sign = SECTION_SIGN.get(m["section"], -1)
        threshold = materiality_threshold(b, mat_abs, mat_pct)
        out.append({
            "account_id": account_id,
            "account_name": m["account_name"],
            "section": m["section"],
            "reporting_line": (mapping["lines"].get(account_id) or {}).get("line"),
            "actual": r2(a),
            "budget": r2(b),
            "prior": r2(p),
            "variance": r2(variance),
            "variance_pct": (variance / abs(b)) if b else None,
            "favourable": variance * sign >= 0,
            "material": abs(variance) >= threshold,
            "threshold": r2(threshold),
        })
    out.sort(key=lambda v: (not v["material"], -abs(v["variance"])))
    return out

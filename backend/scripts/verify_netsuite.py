"""Check Sidwell's NetSuite connector against a real NetSuite account.

The connector is tested against a simulated NetSuite only. Run this once
against a real account (a design partner's sandbox is ideal) before a pilot
relies on it. It reads, never writes, and prints each check as PASS, WARN or
FAIL with what to do about it.

Credentials come from environment variables (never the command line, which
lands in shell history), or a file of KEY=value lines given with --env-file:

    NETSUITE_ACCOUNT_ID       e.g. 1234567_SB1
    NETSUITE_CONSUMER_KEY     from the integration record
    NETSUITE_CONSUMER_SECRET
    NETSUITE_TOKEN_ID         from the access token (a read-only role)
    NETSUITE_TOKEN_SECRET
    NETSUITE_SUBSIDIARY_ID    optional: one subsidiary of a OneWorld account
    NETSUITE_BOOK_ID          optional: an accounting book other than primary

Usage, from v1/backend:

    venv/Scripts/python scripts/verify_netsuite.py --month 2026-10 --env-file netsuite.env \\
        --compare-tb "TrialBalance.csv" --compare-pnl "IncomeStatement.csv" --out netsuite-check.json

--compare-tb and --compare-pnl take NetSuite's own Trial Balance (at the month
end) and Income Statement (for the month) exported to CSV or Excel, and check
Sidwell's numbers against them account by account. They're optional, but they
are the check that proves the connector right; the others prove it consistent.

Exit code 0 when nothing failed. The report file has no secrets in it.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from collections import defaultdict
from datetime import date, timedelta
from typing import Dict, List, Optional

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.close import ledger_files as LF  # noqa: E402
from app.connectors.ledger import month_bounds  # noqa: E402
from app.connectors.netsuite_connector import NetSuiteConnector, NetSuiteError, _d  # noqa: E402
from app.connectors.posting_ledger import PNL_SECTION, normalise_type  # noqa: E402

ENV = {
    "account_id": "NETSUITE_ACCOUNT_ID", "consumer_key": "NETSUITE_CONSUMER_KEY",
    "consumer_secret": "NETSUITE_CONSUMER_SECRET", "token_id": "NETSUITE_TOKEN_ID",
    "token_secret": "NETSUITE_TOKEN_SECRET", "subsidiary_id": "NETSUITE_SUBSIDIARY_ID",
    "accounting_book_id": "NETSUITE_BOOK_ID",
}
REQUIRED = ("account_id", "consumer_key", "consumer_secret", "token_id", "token_secret")
TOL = 0.005


class Report:
    def __init__(self):
        self.checks: List[dict] = []

    def add(self, name: str, status: str, detail: str, **data):
        self.checks.append({"check": name, "status": status, "detail": detail, **data})
        print(f"[{status}] {name}: {detail}")

    @property
    def failed(self) -> bool:
        return any(c["status"] == "FAIL" for c in self.checks)


def _r2(x: float) -> float:
    return round(float(x) + 0.0, 2)


def _by_number(accounts: List[dict]) -> Dict[str, dict]:
    return {str(a["number"]): a for a in accounts if a.get("number")}


def _compare(report: Report, name: str, ours: Dict[str, float], theirs: Dict[str, float], labels: Dict[str, str],
             what: str):
    matched = [n for n in theirs if n in ours]
    differ = [(n, ours[n], theirs[n]) for n in matched if abs(ours[n] - theirs[n]) > TOL]
    missing = sorted(set(theirs) - set(ours))
    extra = sorted(n for n in set(ours) - set(theirs) if abs(ours[n]) > TOL)
    detail = f"{len(matched) - len(differ)} of {len(theirs)} {what} agree to the cent"
    if differ:
        detail += "; differ: " + ", ".join(f"{n} {labels.get(n, '')} (Sidwell {a:,.2f}, NetSuite {b:,.2f})"
                                           for n, a, b in differ[:5])
    if missing:
        detail += f"; in NetSuite's report but not read by Sidwell: {', '.join(missing[:5])}"
    if extra:
        detail += f"; read by Sidwell but not in the report: {', '.join(extra[:5])}"
    report.add(name, "FAIL" if differ or missing else ("WARN" if extra else "PASS"), detail,
               differ=[{"number": n, "sidwell": a, "netsuite": b} for n, a, b in differ], missing=missing, extra=extra)


def run_checks(conn: NetSuiteConnector, month: str, compare_tb: Optional[str] = None,
               compare_pnl: Optional[str] = None) -> Report:
    report = Report()
    first, last = month_bounds(date.fromisoformat(f"{month}-01"))
    prior_last = first - timedelta(days=1)
    started = time.perf_counter()

    # 1. Credentials and role
    result = conn.test_connection()
    report.add("Connect", "PASS" if result.ok else "FAIL", result.message)
    if not result.ok:
        return report

    # 2. Posting periods line up with the calendar month the close reads
    periods = conn.query(
        "SELECT id, periodname, TO_CHAR(startdate, 'YYYY-MM-DD') AS startdate, "
        "TO_CHAR(enddate, 'YYYY-MM-DD') AS enddate, isadjust, closed FROM accountingperiod "
        f"WHERE startdate <= {_d(last)} AND enddate >= {_d(first)} AND isquarter = 'F' AND isyear = 'F'")
    exact = [p for p in periods if p.get("startdate") == first.isoformat() and p.get("enddate") == last.isoformat()]
    names = ", ".join(f"{p.get('periodname')} ({p.get('startdate')} to {p.get('enddate')})" for p in periods) or "none"
    if exact:
        closed = exact[0].get("closed") in ("T", True)
        report.add("Posting period", "PASS" if closed else "WARN",
                   f"{exact[0].get('periodname')} matches the calendar month"
                   + ("" if closed else "; it isn't closed in NetSuite yet, so numbers can still change"))
    else:
        report.add("Posting period", "FAIL",
                   f"No posting period matches {first:%B %Y} exactly (found: {names}). The connector reads by calendar "
                   "month, so a 4-4-5 or other non-calendar fiscal calendar needs a change before it can close.")

    # 3. Chart of accounts: every posting account has a type Sidwell understands
    raw = conn._fetch_accounts()
    unknown = [f"{a.get('number') or a['id']} {a.get('name')} ({a.get('account_type')})" for a in raw
               if a.get("account_type") and not normalise_type(a["account_type"])
               and str(a["account_type"]).lower() not in ("nonposting", "stat", "statistical")]
    report.add("Account types", "WARN" if unknown else "PASS",
               f"{len(raw)} accounts read" + (f"; types Sidwell doesn't know: {', '.join(unknown[:5])}" if unknown else ""))
    accounts = conn.accounts()
    by_id = {a["id"]: a for a in accounts}

    # 4. The month's posting lines: every transaction balances, every account is known
    lines = conn._fetch_postings(first, last)
    per_txn: Dict[str, float] = defaultdict(float)
    for l in lines:
        per_txn[str(l.get("txn_id"))] += (l.get("debit") or 0.0) - (l.get("credit") or 0.0)
    unbalanced = [t for t, v in per_txn.items() if abs(v) > TOL]
    orphans = sorted({l["account_id"] for l in lines if l["account_id"] not in by_id})
    status = "FAIL" if unbalanced or orphans or not lines else "PASS"
    detail = f"{len(lines)} lines in {len(per_txn)} transactions"
    if not lines:
        detail += "; none at all: check the role can see transactions, and the subsidiary and book settings"
    if unbalanced:
        detail += (f"; {len(unbalanced)} transactions don't balance (e.g. {', '.join(unbalanced[:5])}): with more "
                   "than one accounting book, set NETSUITE_BOOK_ID")
    if orphans:
        detail += f"; lines post to accounts the role can't see: {', '.join(orphans[:5])}"
    report.add("Posting lines", status, detail, lines=len(lines), transactions=len(per_txn))

    # 5. The trial balance balances
    tb = conn.ledger_trial_balance(first, last)
    diff = _r2(sum((r.get("debit") or 0.0) - (r.get("credit") or 0.0) for r in tb))
    report.add("Trial balance balances", "PASS" if abs(diff) <= TOL else "FAIL",
               f"{len(tb)} accounts; debits minus credits {diff:,.2f}")

    # 6. Balances at the two month ends differ by exactly the month's lines
    end, prior = conn._fetch_balances(last), conn._fetch_balances(prior_last)
    moved: Dict[str, float] = defaultdict(float)
    for l in lines:
        moved[l["account_id"]] += (l.get("debit") or 0.0) - (l.get("credit") or 0.0)
    breaks = [(a, _r2(end.get(a, 0.0) - prior.get(a, 0.0)), _r2(moved.get(a, 0.0)))
              for a in set(end) | set(prior) | set(moved)
              if abs((end.get(a, 0.0) - prior.get(a, 0.0)) - moved.get(a, 0.0)) > TOL]
    report.add("Roll-forward", "FAIL" if breaks else "PASS",
               "every account's change in balance equals its posting lines" if not breaks else
               "change in balance and posting lines differ for " + ", ".join(
                   f"{by_id.get(a, {}).get('name', a)} ({b:,.2f} vs {m:,.2f})" for a, b, m in breaks[:5]))

    # 7. Against NetSuite's own Trial Balance report (balance sheet accounts)
    numbers = _by_number(accounts)
    if compare_tb:
        with open(compare_tb, "rb") as f:
            parsed = LF.parse_trial_balance(f.read(), compare_tb)
        if not parsed.get("accounts"):
            report.add("Matches NetSuite's trial balance", "FAIL", "Couldn't read the file: " +
                       "; ".join(i["message"] for i in parsed["issues"]))
        else:
            # Income, expense and equity balances differ by design: NetSuite's report shows the
            # fiscal year to date and rolls earlier years into retained earnings; the posting
            # lines run from inception. The close only uses balance sheet accounts from the TB.
            bs = {n for n, a in numbers.items() if a["account_type"] not in PNL_SECTION and a["account_type"] != "Equity"}
            ours = {n: _r2(end.get(numbers[n]["id"], 0.0)) for n in bs}
            theirs = {a["number"]: a["balance"] for a in parsed["accounts"] if a.get("number") in bs}
            _compare(report, "Matches NetSuite's trial balance", ours, theirs,
                     {n: numbers[n]["name"] for n in numbers}, "balance sheet accounts")

    # 8. Against NetSuite's own Income Statement for the month
    if compare_pnl:
        with open(compare_pnl, "rb") as f:
            parsed = LF.parse_trial_balance(f.read(), compare_pnl)  # one amount per account row
        if not parsed.get("accounts"):
            report.add("Matches NetSuite's income statement", "FAIL", "Couldn't read the file: " +
                       "; ".join(i["message"] for i in parsed["issues"]))
        else:
            pnl = conn.ledger_pnl_by_month(first, last)
            id_to_number = {a["id"]: str(a["number"]) for a in accounts if a.get("number")}
            ours = {id_to_number[r["account_id"]]: r["amount"] for r in pnl
                    if r["month"] == month and r["account_id"] in id_to_number}
            # The statement shows income and expenses positive (contra accounts negative), as
            # the close does, so the figures compare as they are.
            theirs = {a["number"]: a["balance"] for a in parsed["accounts"]
                      if a.get("number") in numbers and numbers[a["number"]]["account_type"] in PNL_SECTION}
            _compare(report, "Matches NetSuite's income statement", ours, theirs,
                     {n: numbers[n]["name"] for n in numbers}, "income and expense accounts")

    elapsed = time.perf_counter() - started
    report.add("Time", "PASS" if elapsed < 120 else "WARN", f"{elapsed:.1f}s for the whole check")
    return report


def _load_env_file(path: str) -> Dict[str, str]:
    out = {}
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                out[k.strip()] = v.strip().strip('"').strip("'")
    return out


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Check the NetSuite connector against a real NetSuite account.")
    ap.add_argument("--month", required=True, help="the month to check, YYYY-MM (a closed month is best)")
    ap.add_argument("--env-file", help="a file of NETSUITE_*=value lines (else the environment is used)")
    ap.add_argument("--compare-tb", help="NetSuite's Trial Balance report at the month end, as CSV or Excel")
    ap.add_argument("--compare-pnl", help="NetSuite's Income Statement for the month, as CSV or Excel")
    ap.add_argument("--out", help="write the report as JSON here (no secrets)")
    args = ap.parse_args(argv)

    source = _load_env_file(args.env_file) if args.env_file else os.environ
    creds = {k: (source.get(env) or "").strip() or None for k, env in ENV.items()}
    missing = [ENV[k] for k in REQUIRED if not creds[k]]
    if missing:
        print("Set these first: " + ", ".join(missing), file=sys.stderr)
        return 2
    try:
        conn = NetSuiteConnector(**creds)
        report = run_checks(conn, args.month, args.compare_tb, args.compare_pnl)
    except NetSuiteError as e:
        print(f"[FAIL] {e}", file=sys.stderr)
        return 1
    if args.out:
        with open(args.out, "w", encoding="utf-8") as f:
            json.dump({"account_id": creds["account_id"], "month": args.month, "subsidiary_id": creds["subsidiary_id"],
                       "accounting_book_id": creds["accounting_book_id"], "checks": report.checks}, f, indent=2)
    print("\nFAILED" if report.failed else "\nAll checks passed.")
    return 1 if report.failed else 0


if __name__ == "__main__":
    sys.exit(main())

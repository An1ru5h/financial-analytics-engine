"""Synthetic demo group: an Australian parent with Indian, UAE and New Zealand
subsidiaries, October 2026. Every entity's books balance in its own currency.

What the demo shows when consolidated:
- AU01 ↔ IN01 balances: 5,000 AUD break, in transit (AU invoiced on 30 Oct,
  India hasn't booked it).
- AU01 ↔ NZ01 balances: 200 AUD break, exchange rate (NZ booked at the
  transaction-date rate).
- AU01 ↔ AE01 balances and every management fee pair: matched.
- Investments eliminated with goodwill (IN01 7,500; NZ01 2,800; AE01 5,000),
  and NZ01 is 80% owned, so 20% of its equity and profit goes to NCI.
"""
from __future__ import annotations

from typing import List, Tuple

from sqlalchemy.orm import Session

from app.consolidation import audit
from app.db import models

MONTH = "2026-10"

# Parent's cost of investment (AUD) and ownership per subsidiary.
OWNERSHIP = {"IN01": (60000.0, 100.0), "NZ01": (150000.0, 80.0), "AE01": (125000.0, 100.0)}

GROUP_CHART = [
    ("1000", "Cash at bank", "Bank", False), ("1200", "Trade receivables", "Accounts Receivable", False),
    ("1500", "Intercompany receivable", "Other Current Asset", True),
    ("1600", "Investment in subsidiaries", "Other Asset", False, "investment"),
    ("2000", "Trade payables", "Accounts Payable", False),
    ("2500", "Intercompany payable", "Other Current Liability", True),
    ("3000", "Share capital", "Equity", False, "share_capital"), ("3100", "Retained earnings", "Equity", False),
    ("4000", "Sales", "Income", False), ("4500", "Intercompany management fee income", "Income", True),
    ("5000", "Cost of sales", "Cost of Goods Sold", False), ("6100", "Rent", "Expense", False),
    ("6200", "Salaries", "Expense", False), ("6500", "Intercompany management fees", "Expense", True),
]

RATES = {  # AUD per 1 unit
    "INR": (0.02, 0.0195, 0.021),
    "NZD": (0.90, 0.91, 0.92),
    "AED": (0.42, 0.41, 0.40),
}

# (code, name, country, currency, accounts [(number, name, type, balance debit+)], parent)
ENTITIES: List[Tuple] = [
    ("AU01", "Acme Holdings Pty Ltd", "AU", "AUD", [
        ("1000", "Cash at bank", "Bank", 465000), ("1200", "Trade debtors", "Accounts Receivable", 200000),
        ("1510", "Intercompany receivable - IN01", "Other Current Asset", 30000),
        ("1520", "Intercompany receivable - NZ01", "Other Current Asset", 20000),
        ("1530", "Intercompany receivable - AE01", "Other Current Asset", 15000),
        ("1600", "Investment in subsidiaries", "Other Asset", 335000),
        ("2000", "Trade creditors", "Accounts Payable", -150000), ("3000", "Share capital", "Equity", -600000),
        ("3100", "Retained earnings", "Equity", -150000), ("4000", "Sales", "Income", -400000),
        ("4510", "Management fee income - IN01", "Income", -18525),
        ("4520", "Management fee income - NZ01", "Income", -15000),
        ("4530", "Management fee income - AE01", "Income", -11475),
        ("5000", "Cost of sales", "Cost of Goods Sold", 180000), ("6100", "Rent", "Expense", 40000),
        ("6200", "Salaries", "Expense", 60000)], None),
    ("IN01", "Acme India Pvt Ltd", "IN", "INR", [
        ("1000", "Bank accounts", "Bank", 3000000), ("1210", "Sundry Debtors", "Accounts Receivable", 2000000),
        ("2510", "Intercompany payable - AU01", "Other Current Liability", -1250000),
        ("2000", "Sundry Creditors", "Accounts Payable", -800000), ("3000", "Share capital", "Equity", -2500000),
        ("3100", "Reserves and surplus", "Equity", -400000), ("4100", "Revenue from operations", "Income", -6000000),
        ("5000", "Cost of materials consumed", "Cost of Goods Sold", 3200000),
        ("6250", "Wages and salaries", "Expense", 1800000),
        ("6510", "Management fees - AU01", "Expense", 950000)], "AU01"),
    ("NZ01", "Acme NZ Limited", "NZ", "NZD", [
        ("1000", "Cash at bank", "Bank", 400000), ("1200", "Accounts receivable", "Accounts Receivable", 150000),
        ("2510", "Intercompany payable - AU01", "Other Current Liability", -22000),
        ("2000", "Accounts payable", "Accounts Payable", -100000), ("3000", "Share capital", "Equity", -200000),
        ("3100", "Retained earnings", "Equity", -80000), ("4000", "Sales", "Income", -500000),
        ("5000", "Cost of sales", "Cost of Goods Sold", 250000), ("6100", "Rent", "Expense", 30000),
        ("6200", "Salaries", "Expense", 55516.48),
        ("6510", "Management fees - AU01", "Expense", 16483.52)], "AU01"),
    ("AE01", "Acme Middle East FZ-LLC", "AE", "AED", [
        ("1000", "Cash at bank", "Bank", 600000), ("1200", "Trade receivables", "Accounts Receivable", 250000),
        ("2510", "Intercompany payable - AU01", "Other Current Liability", -35714.29),
        ("2000", "Trade payables", "Accounts Payable", -150000), ("3000", "Share capital", "Equity", -300000),
        ("3100", "Retained earnings", "Equity", -100000), ("4000", "Sales", "Income", -900000),
        ("5000", "Cost of sales", "Cost of Goods Sold", 400000), ("6100", "Rent", "Expense", 50000),
        ("6200", "Salaries", "Expense", 157726.49),
        ("6510", "Management fees - AU01", "Expense", 27987.80)], "AU01"),
]

# AU's October GL for its India intercompany account: the 30 Oct invoice is the break.
AU_GL = [
    {"account_id": "1510", "txn_date": "2026-10-03", "txn_type": "Invoice", "txn_id": "INV-AU-1003",
     "doc_number": "INV-AU-1003", "counterparty": "Acme India Pvt Ltd", "memo": "Shared services Q3", "debit": 25000.0, "credit": 0.0},
    {"account_id": "4510", "txn_date": "2026-10-03", "txn_type": "Invoice", "txn_id": "INV-AU-1003",
     "doc_number": "INV-AU-1003", "counterparty": "Acme India Pvt Ltd", "memo": "Shared services Q3", "debit": 0.0, "credit": 25000.0},
    {"account_id": "1510", "txn_date": "2026-10-30", "txn_type": "Invoice", "txn_id": "INV-AU-1031",
     "doc_number": "INV-AU-1031", "counterparty": "Acme India Pvt Ltd", "memo": "Software licences recharge", "debit": 5000.0, "credit": 0.0},
    {"account_id": "1200", "txn_date": "2026-10-30", "txn_type": "Invoice", "txn_id": "INV-AU-1031",
     "doc_number": "INV-AU-1031", "counterparty": "Acme India Pvt Ltd", "memo": "Software licences recharge", "debit": 0.0, "credit": 5000.0},
]


def create(db: Session, user: models.User, approve_mappings: bool = True) -> models.ConsolidationGroup:
    """Build the demo group in the user's org. Mappings are suggested by the
    normal suggester; with approve_mappings they're approved as the user (and
    marked as demo approvals) so the group consolidates straight away."""
    from app.api.consolidation import apply_suggestions  # shared with the API

    g = models.ConsolidationGroup(org_id=user.org_id, name="Acme Group (demo)", presentation_currency="AUD",
                                  created_by_user_id=user.id)
    db.add(g)
    db.flush()
    for code, name, atype, ic, *role in GROUP_CHART:
        db.add(models.GroupAccount(org_id=user.org_id, group_id=g.id, code=code, name=name, account_type=atype,
                                   is_intercompany=ic, role=role[0] if role else None))
    for cur, (close, avg, hist) in RATES.items():
        db.add(models.FxRate(org_id=user.org_id, group_id=g.id, month=MONTH, currency=cur, closing_rate=close,
                             average_rate=avg, historical_rate=hist, source="Demo rates", updated_by_user_id=user.id))
    by_code = {}
    for code, name, country, cur, accounts, parent in ENTITIES:
        src = models.DataSource(org_id=user.org_id, name=f"{name} (demo exports)", kind="ledger_file",
                                status="connected", config_json={"currency": cur})
        db.add(src)
        db.flush()
        rows = [{"id": n, "number": n, "name": an, "account_type": t, "balance": float(b), "type_source": "file"}
                for n, an, t, b in accounts]
        db.add(models.LedgerFile(org_id=user.org_id, data_source_id=src.id, kind="trial_balance", month=MONTH,
                                 filename=f"{code}-tb-{MONTH}.csv", sha256="demo", row_count=len(rows), rows_json=rows,
                                 uploaded_by_user_id=user.id))
        if code == "AU01":
            db.add(models.LedgerFile(org_id=user.org_id, data_source_id=src.id, kind="gl_detail", month=MONTH,
                                     filename=f"{code}-gl-{MONTH}.csv", sha256="demo", row_count=len(AU_GL),
                                     rows_json=AU_GL, uploaded_by_user_id=user.id))
        e = models.GroupEntity(org_id=user.org_id, group_id=g.id, code=code, name=name, country=country,
                               functional_currency=cur, ownership_pct=OWNERSHIP.get(code, (None, 100.0))[1], method="full",
                               investment_cost=OWNERSHIP.get(code, (None, 100.0))[0], data_source_id=src.id,
                               parent_entity_id=by_code[parent].id if parent else None)
        db.add(e)
        db.flush()
        by_code[code] = e
    db.flush()
    db.refresh(g)
    for e in by_code.values():
        apply_suggestions(db, e, user)
        if approve_mappings:
            from datetime import datetime
            now = datetime.utcnow()
            for m in db.query(models.AccountMapping).filter_by(entity_id=e.id):
                if m.group_account_id:
                    m.status, m.approved_by_user_id, m.approved_at = "approved", user.id, now
                    m.reason = (m.reason or "") + " [approved as demo data]"
    audit.append(db, user.org_id, "consolidation.demo_created", user.id,
                 {"group_id": g.id, "entities": list(by_code), "month": MONTH})
    db.flush()
    return g

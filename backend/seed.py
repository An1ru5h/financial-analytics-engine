"""Seed the demo database with a scripted P&L narrative.

Scenario: AcmeSaaS, a $60M ARR SaaS company.

Dataset covers Jan–Jun 2025 (prior year) and Jan–Jun 2026 (current year).

Variance story the AI can explain (Q1 2026 vs budget):
  - Engineering / Cloud (AWS): February spike — a new enterprise customer was
    onboarded three weeks ahead of plan.  Infrastructure was provisioned early,
    pushing Cloud spend to ~1.4× budget for the month.
  - Sales: 8% over budget Q1 — the same enterprise deal landing in Q1 pulled
    commissions and travel above plan.
  - Marketing: 15% under budget Q1 — brand campaign delayed to Q2; agency fees
    and media spend not incurred.
  - Revenue: Q1 beats plan by ~6% driven entirely by that enterprise deal.

Each monthly aggregate is split into individual line-item invoices so a
controller can drill from the total down to a specific vendor invoice.

Headcount is tracked separately as a monthly snapshot per department / region,
with the average fully-loaded monthly cost per head.
"""

import os
import sys
from datetime import date

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from app.db.session import SessionLocal, engine, Base
from app.db.models import Transaction, Budget, Headcount


# ---------------------------------------------------------------------------
# Year-start budgets (monthly, USD) — set once, never touched
# Format: {(dept, category, region): monthly_budget}
# ---------------------------------------------------------------------------

_BUDGET_BASE: dict[tuple[str, str, str], float] = {}


def _b(dept: str, category: str, region: str, amount: float) -> None:
    _BUDGET_BASE[(dept, category, region)] = amount


# Engineering
_b("Engineering", "Cloud",       "US",   120_000)
_b("Engineering", "Cloud",       "EMEA",  30_000)
_b("Engineering", "Cloud",       "APAC",  18_000)
_b("Engineering", "Software",    "US",    45_000)
_b("Engineering", "Software",    "EMEA",  12_000)
_b("Engineering", "Software",    "APAC",   8_000)
_b("Engineering", "Payroll",     "US",   310_000)
_b("Engineering", "Payroll",     "EMEA",  90_000)
_b("Engineering", "Payroll",     "APAC",  55_000)
_b("Engineering", "Consulting",  "US",    22_000)
_b("Engineering", "Consulting",  "EMEA",   6_000)
_b("Engineering", "Consulting",  "APAC",   4_000)
_b("Engineering", "Hardware",    "US",    18_000)
_b("Engineering", "Hardware",    "EMEA",   5_000)
_b("Engineering", "Hardware",    "APAC",   3_000)
_b("Engineering", "Travel",      "US",     8_000)
_b("Engineering", "Travel",      "EMEA",   4_000)
_b("Engineering", "Travel",      "APAC",   3_000)

# Sales
_b("Sales", "Payroll",     "US",   280_000)
_b("Sales", "Payroll",     "EMEA",  85_000)
_b("Sales", "Payroll",     "APAC",  50_000)
_b("Sales", "Travel",      "US",    35_000)
_b("Sales", "Travel",      "EMEA",  18_000)
_b("Sales", "Travel",      "APAC",  12_000)
_b("Sales", "Software",    "US",    15_000)
_b("Sales", "Software",    "EMEA",   5_000)
_b("Sales", "Software",    "APAC",   3_000)
_b("Sales", "Consulting",  "US",    10_000)
_b("Sales", "Consulting",  "EMEA",   4_000)
_b("Sales", "Consulting",  "APAC",   2_500)
_b("Sales", "Cloud",       "US",     6_000)
_b("Sales", "Cloud",       "EMEA",   2_000)
_b("Sales", "Cloud",       "APAC",   1_500)
_b("Sales", "Hardware",    "US",     4_000)
_b("Sales", "Hardware",    "EMEA",   1_500)
_b("Sales", "Hardware",    "APAC",   1_000)

# Marketing
_b("Marketing", "Payroll",     "US",   150_000)
_b("Marketing", "Payroll",     "EMEA",  45_000)
_b("Marketing", "Payroll",     "APAC",  28_000)
_b("Marketing", "Software",    "US",    25_000)
_b("Marketing", "Software",    "EMEA",   8_000)
_b("Marketing", "Software",    "APAC",   5_000)
_b("Marketing", "Consulting",  "US",    60_000)
_b("Marketing", "Consulting",  "EMEA",  20_000)
_b("Marketing", "Consulting",  "APAC",  12_000)
_b("Marketing", "Travel",      "US",    12_000)
_b("Marketing", "Travel",      "EMEA",   6_000)
_b("Marketing", "Travel",      "APAC",   4_000)
_b("Marketing", "Cloud",       "US",     8_000)
_b("Marketing", "Cloud",       "EMEA",   2_500)
_b("Marketing", "Cloud",       "APAC",   1_500)
_b("Marketing", "Hardware",    "US",     3_000)
_b("Marketing", "Hardware",    "EMEA",   1_000)
_b("Marketing", "Hardware",    "APAC",     800)

# HR
_b("HR", "Payroll",     "US",   120_000)
_b("HR", "Payroll",     "EMEA",  35_000)
_b("HR", "Payroll",     "APAC",  22_000)
_b("HR", "Software",    "US",    18_000)
_b("HR", "Software",    "EMEA",   5_000)
_b("HR", "Software",    "APAC",   3_500)
_b("HR", "Consulting",  "US",    14_000)
_b("HR", "Consulting",  "EMEA",   4_500)
_b("HR", "Consulting",  "APAC",   3_000)
_b("HR", "Travel",      "US",     6_000)
_b("HR", "Travel",      "EMEA",   2_500)
_b("HR", "Travel",      "APAC",   2_000)
_b("HR", "Cloud",       "US",     3_000)
_b("HR", "Cloud",       "EMEA",   1_000)
_b("HR", "Cloud",       "APAC",     800)
_b("HR", "Hardware",    "US",     2_500)
_b("HR", "Hardware",    "EMEA",     800)
_b("HR", "Hardware",    "APAC",     600)

# Finance
_b("Finance", "Payroll",     "US",   130_000)
_b("Finance", "Payroll",     "EMEA",  38_000)
_b("Finance", "Payroll",     "APAC",  24_000)
_b("Finance", "Software",    "US",    22_000)
_b("Finance", "Software",    "EMEA",   7_000)
_b("Finance", "Software",    "APAC",   4_500)
_b("Finance", "Consulting",  "US",    20_000)
_b("Finance", "Consulting",  "EMEA",   6_500)
_b("Finance", "Consulting",  "APAC",   4_000)
_b("Finance", "Travel",      "US",     7_000)
_b("Finance", "Travel",      "EMEA",   3_000)
_b("Finance", "Travel",      "APAC",   2_500)
_b("Finance", "Cloud",       "US",     5_000)
_b("Finance", "Cloud",       "EMEA",   1_500)
_b("Finance", "Cloud",       "APAC",   1_000)
_b("Finance", "Hardware",    "US",     3_500)
_b("Finance", "Hardware",    "EMEA",   1_200)
_b("Finance", "Hardware",    "APAC",     900)


# ---------------------------------------------------------------------------
# Revenue budgets (monthly, USD)
# ---------------------------------------------------------------------------

_REV_BUDGET_BASE: dict[tuple[str, str], float] = {
    ("Subscriptions", "US"):   2_600_000,
    ("Subscriptions", "EMEA"):   780_000,
    ("Subscriptions", "APAC"):   480_000,
    ("Services",      "US"):     420_000,
    ("Services",      "EMEA"):   130_000,
    ("Services",      "APAC"):    80_000,
    ("Licenses",      "US"):     320_000,
    ("Licenses",      "EMEA"):    96_000,
    ("Licenses",      "APAC"):    60_000,
}


# ---------------------------------------------------------------------------
# Per-month multipliers for 2026 — encode the variance story
# ---------------------------------------------------------------------------

_ACTUAL_MULT: dict[tuple[str, str, int], float] = {
    # Engineering Cloud: February enterprise onboarding spike
    ("Engineering", "Cloud", 1): 1.02,
    ("Engineering", "Cloud", 2): 1.42,   # <-- THE SPIKE
    ("Engineering", "Cloud", 3): 1.18,
    ("Engineering", "Cloud", 4): 1.05,
    ("Engineering", "Cloud", 5): 1.03,
    ("Engineering", "Cloud", 6): 1.01,

    # Sales: over budget Q1
    ("Sales", "Travel",   1): 1.06,
    ("Sales", "Travel",   2): 1.14,
    ("Sales", "Travel",   3): 1.11,
    ("Sales", "Payroll",  1): 1.04,
    ("Sales", "Payroll",  2): 1.09,
    ("Sales", "Payroll",  3): 1.07,

    # Marketing: under budget Q1, catch-up Q2
    ("Marketing", "Consulting", 1): 0.52,
    ("Marketing", "Consulting", 2): 0.48,
    ("Marketing", "Consulting", 3): 0.55,
    ("Marketing", "Consulting", 4): 1.65,
    ("Marketing", "Consulting", 5): 1.55,
    ("Marketing", "Travel",     1): 0.60,
    ("Marketing", "Travel",     2): 0.58,
    ("Marketing", "Travel",     3): 0.65,
    ("Marketing", "Travel",     4): 1.40,
    ("Marketing", "Travel",     5): 1.30,
}

_REV_ACTUAL_MULT: dict[tuple[str, int], float] = {
    ("Subscriptions", 1): 1.03,
    ("Subscriptions", 2): 1.08,
    ("Subscriptions", 3): 1.06,
    ("Services",      2): 1.22,
    ("Services",      3): 1.14,
}

# 2025 prior-year: broadly on-budget (slight growth trend vs 2026 budgets)
_PY_EXPENSE_FACTOR = 0.88   # 2025 total spend ~12% lower than 2026 budgets
_PY_REVENUE_FACTOR = 0.84   # 2025 revenue ~16% lower (growth story)


# ---------------------------------------------------------------------------
# Vendor and invoice split config
# ---------------------------------------------------------------------------

# Primary vendor per (dept, category)
_VENDOR: dict[tuple[str, str], str] = {
    ("Engineering", "Cloud"):       "AWS",
    ("Engineering", "Software"):    "GitHub",
    ("Engineering", "Payroll"):     "Internal",
    ("Engineering", "Consulting"):  "Accenture",
    ("Engineering", "Hardware"):    "Dell",
    ("Engineering", "Travel"):      "Delta Airlines",
    ("Sales",       "Payroll"):     "Internal",
    ("Sales",       "Travel"):      "Delta Airlines",
    ("Sales",       "Software"):    "Salesforce",
    ("Sales",       "Consulting"):  "McKinsey",
    ("Sales",       "Cloud"):       "AWS",
    ("Sales",       "Hardware"):    "Apple",
    ("Marketing",   "Payroll"):     "Internal",
    ("Marketing",   "Software"):    "HubSpot",
    ("Marketing",   "Consulting"):  "WPP Agency",
    ("Marketing",   "Travel"):      "Delta Airlines",
    ("Marketing",   "Cloud"):       "Google",
    ("Marketing",   "Hardware"):    "Apple",
    ("HR",          "Payroll"):     "Internal",
    ("HR",          "Software"):    "Workday",
    ("HR",          "Consulting"):  "Mercer",
    ("HR",          "Travel"):      "Delta Airlines",
    ("HR",          "Cloud"):       "Microsoft",
    ("HR",          "Hardware"):    "Dell",
    ("Finance",     "Payroll"):     "Internal",
    ("Finance",     "Software"):    "NetSuite",
    ("Finance",     "Consulting"):  "Deloitte",
    ("Finance",     "Travel"):      "Delta Airlines",
    ("Finance",     "Cloud"):       "Microsoft",
    ("Finance",     "Hardware"):    "Dell",
}

# Secondary vendor for a portion of spend (adds invoice variety)
_VENDOR2: dict[tuple[str, str], tuple[str, float]] = {
    ("Engineering", "Cloud"):      ("GCP", 0.15),       # 15% of cloud on GCP
    ("Engineering", "Software"):   ("Atlassian", 0.30),
    ("Engineering", "Travel"):     ("United Airlines", 0.25),
    ("Sales",       "Travel"):     ("United Airlines", 0.30),
    ("Sales",       "Software"):   ("HubSpot", 0.20),
    ("Marketing",   "Consulting"): ("Ogilvy", 0.35),
    ("Marketing",   "Travel"):     ("Marriott", 0.40),  # hotels vs flights
    ("Finance",     "Consulting"): ("KPMG", 0.25),
}

# Invoice split: how many invoices to generate for a given (dept, category)
# Payroll = 1 (single payroll run); others split into 2–4 invoices
_INVOICE_SPLITS: dict[tuple[str, str], list[float]] = {}

def _splits(dept: str, cat: str, *weights: float) -> None:
    total = sum(weights)
    _INVOICE_SPLITS[(dept, cat)] = [w / total for w in weights]

# Cloud: AWS invoice mid-month + GCP invoice end-of-month
_splits("Engineering", "Cloud", 0.85, 0.15)
_splits("Engineering", "Software", 0.70, 0.30)
_splits("Engineering", "Consulting", 0.60, 0.40)
_splits("Engineering", "Hardware", 0.65, 0.35)
_splits("Engineering", "Travel", 0.75, 0.25)
_splits("Sales", "Travel", 0.55, 0.25, 0.20)
_splits("Sales", "Software", 0.80, 0.20)
_splits("Sales", "Consulting", 1.0)
_splits("Marketing", "Consulting", 0.65, 0.35)
_splits("Marketing", "Travel", 0.60, 0.40)
_splits("Finance", "Consulting", 0.75, 0.25)
_splits("Finance", "Software", 1.0)

# Default: single invoice
def _get_splits(dept: str, cat: str) -> list[float]:
    return _INVOICE_SPLITS.get((dept, cat), [1.0])


# ---------------------------------------------------------------------------
# Headcount data (monthly snapshot)
# Format: {(dept, region): (headcount_2025, headcount_2026, avg_flc_monthly_usd)}
# ---------------------------------------------------------------------------

_HEADCOUNT: dict[tuple[str, str], tuple[int, int, float]] = {
    ("Engineering", "US"):   (42, 48, 18_500),
    ("Engineering", "EMEA"): (12, 14,  9_800),
    ("Engineering", "APAC"): ( 8,  9,  7_200),
    ("Sales",       "US"):   (28, 32, 14_200),
    ("Sales",       "EMEA"): ( 9, 10,  8_600),
    ("Sales",       "APAC"): ( 6,  7,  6_400),
    ("Marketing",   "US"):   (16, 18, 12_500),
    ("Marketing",   "EMEA"): ( 5,  6,  7_400),
    ("Marketing",   "APAC"): ( 3,  4,  5_800),
    ("HR",          "US"):   (10, 11, 11_200),
    ("HR",          "EMEA"): ( 3,  4,  6_900),
    ("HR",          "APAC"): ( 2,  2,  5_600),
    ("Finance",     "US"):   (12, 13, 12_800),
    ("Finance",     "EMEA"): ( 4,  4,  7_500),
    ("Finance",     "APAC"): ( 3,  3,  6_200),
}

# Engineering hires 2 more in Feb 2026 (the enterprise onboarding drove a hire)
_HEADCOUNT_OVERRIDES: dict[tuple[str, str, int, int], int] = {
    ("Engineering", "US", 2026, 2): 50,
    ("Engineering", "US", 2026, 3): 50,
    ("Engineering", "US", 2026, 4): 50,
    ("Engineering", "US", 2026, 5): 50,
    ("Engineering", "US", 2026, 6): 50,
}


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

_MONTHS_2025 = [
    (2025, 1, 31), (2025, 2, 28), (2025, 3, 31),
    (2025, 4, 30), (2025, 5, 31), (2025, 6, 30),
]
_MONTHS_2026 = [
    (2026, 1, 31), (2026, 2, 28), (2026, 3, 31),
    (2026, 4, 30), (2026, 5, 31), (2026, 6, 30),
]
_DEPARTMENTS = ["Sales", "Engineering", "Marketing", "HR", "Finance"]
_CATEGORIES_EXP = ["Software", "Hardware", "Travel", "Consulting", "Payroll", "Cloud"]
_CATEGORIES_REV = ["Subscriptions", "Services", "Licenses"]
_REGIONS = ["US", "EMEA", "APAC"]


def _actual_mult_2026(dept: str, cat: str, month: int) -> float:
    base = _ACTUAL_MULT.get((dept, cat, month))
    if base is not None:
        return base
    seed_val = (hash(dept + cat) + month) % 100
    return 1.0 + (seed_val - 50) / 50 * 0.03


def _rev_mult_2026(cat: str, month: int) -> float:
    base = _REV_ACTUAL_MULT.get((cat, month))
    if base is not None:
        return base
    seed_val = (hash(cat) + month * 7) % 100
    return 1.0 + (seed_val - 50) / 50 * 0.025


def _py_noise(dept: str, cat: str, region: str, month: int) -> float:
    """Small deterministic seasonal variation for 2025 actuals."""
    seed_val = (hash(dept + cat + region) + month * 13) % 100
    return 1.0 + (seed_val - 50) / 50 * 0.04


def _invoice_dates(year: int, month: int, days: int, n: int) -> list[int]:
    """Spread n invoices across the month deterministically."""
    if n == 1:
        return [min(15, days)]
    step = days // (n + 1)
    return [min(step * (i + 1), days) for i in range(n)]


def _vendor_for_split(dept: str, cat: str, split_idx: int) -> str:
    if split_idx == 0:
        return _VENDOR.get((dept, cat), "Internal")
    v2 = _VENDOR2.get((dept, cat))
    return v2[0] if v2 else _VENDOR.get((dept, cat), "Internal")


# ---------------------------------------------------------------------------
# Seeding
# ---------------------------------------------------------------------------

def seed_data(db_session=None, force_recreate=False):
    if force_recreate:
        Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)

    close_db = False
    if db_session is None:
        db = SessionLocal()
        close_db = True
    else:
        db = db_session

    try:
        # ---- 2026 Expenses ------------------------------------------------
        for year, month, days in _MONTHS_2026:
            for dept in _DEPARTMENTS:
                for cat in _CATEGORIES_EXP:
                    for region in _REGIONS:
                        bgt = _BUDGET_BASE.get((dept, cat, region), 10_000)
                        actual_total = round(bgt * _actual_mult_2026(dept, cat, month), 2)

                        # Budget row (one per month/dept/cat/region)
                        db.add(Budget(
                            period_start=date(year, month, 1),
                            period_end=date(year, month, days),
                            account="Expenses",
                            department=dept,
                            category=cat,
                            region=region,
                            budget_amount=round(bgt, 2),
                            currency="USD",
                        ))

                        # Individual invoice rows
                        splits = _get_splits(dept, cat)
                        inv_dates = _invoice_dates(year, month, days, len(splits))
                        for idx, (weight, inv_day) in enumerate(zip(splits, inv_dates)):
                            inv_amt = round(actual_total * weight, 2)
                            db.add(Transaction(
                                date=date(year, month, inv_day),
                                account="Expenses",
                                department=dept,
                                category=cat,
                                region=region,
                                vendor=_vendor_for_split(dept, cat, idx),
                                amount=inv_amt,
                                currency="USD",
                            ))

        # ---- 2026 Revenue -------------------------------------------------
        for year, month, days in _MONTHS_2026:
            for cat in _CATEGORIES_REV:
                for region in _REGIONS:
                    bgt = _REV_BUDGET_BASE.get((cat, region), 100_000)
                    actual = round(bgt * _rev_mult_2026(cat, month), 2)

                    db.add(Budget(
                        period_start=date(year, month, 1),
                        period_end=date(year, month, days),
                        account="Revenue",
                        department="Sales",
                        category=cat,
                        region=region,
                        budget_amount=round(bgt, 2),
                        currency="USD",
                    ))

                    # Revenue: 2–3 customer invoice rows
                    splits = [0.55, 0.30, 0.15]
                    inv_dates = _invoice_dates(year, month, days, 3)
                    for weight, inv_day in zip(splits, inv_dates):
                        db.add(Transaction(
                            date=date(year, month, inv_day),
                            account="Revenue",
                            department="Sales",
                            category=cat,
                            region=region,
                            vendor="Customer",
                            amount=round(actual * weight, 2),
                            currency="USD",
                        ))

        # ---- 2025 Prior Year Expenses -------------------------------------
        for year, month, days in _MONTHS_2025:
            for dept in _DEPARTMENTS:
                for cat in _CATEGORIES_EXP:
                    for region in _REGIONS:
                        bgt = _BUDGET_BASE.get((dept, cat, region), 10_000)
                        # 2025 budget is the 2026 budget × PY factor
                        py_bgt = round(bgt * _PY_EXPENSE_FACTOR, 2)
                        actual_total = round(py_bgt * _py_noise(dept, cat, region, month), 2)

                        db.add(Budget(
                            period_start=date(year, month, 1),
                            period_end=date(year, month, days),
                            account="Expenses",
                            department=dept,
                            category=cat,
                            region=region,
                            budget_amount=py_bgt,
                            currency="USD",
                        ))

                        splits = _get_splits(dept, cat)
                        inv_dates = _invoice_dates(year, month, days, len(splits))
                        for idx, (weight, inv_day) in enumerate(zip(splits, inv_dates)):
                            db.add(Transaction(
                                date=date(year, month, inv_day),
                                account="Expenses",
                                department=dept,
                                category=cat,
                                region=region,
                                vendor=_vendor_for_split(dept, cat, idx),
                                amount=round(actual_total * weight, 2),
                                currency="USD",
                            ))

        # ---- 2025 Prior Year Revenue --------------------------------------
        for year, month, days in _MONTHS_2025:
            for cat in _CATEGORIES_REV:
                for region in _REGIONS:
                    bgt = _REV_BUDGET_BASE.get((cat, region), 100_000)
                    py_bgt = round(bgt * _PY_REVENUE_FACTOR, 2)
                    seed_val = (hash(cat + region) + month * 11) % 100
                    actual = round(py_bgt * (1.0 + (seed_val - 50) / 50 * 0.03), 2)

                    db.add(Budget(
                        period_start=date(year, month, 1),
                        period_end=date(year, month, days),
                        account="Revenue",
                        department="Sales",
                        category=cat,
                        region=region,
                        budget_amount=py_bgt,
                        currency="USD",
                    ))

                    splits = [0.55, 0.30, 0.15]
                    inv_dates = _invoice_dates(year, month, days, 3)
                    for weight, inv_day in zip(splits, inv_dates):
                        db.add(Transaction(
                            date=date(year, month, inv_day),
                            account="Revenue",
                            department="Sales",
                            category=cat,
                            region=region,
                            vendor="Customer",
                            amount=round(actual * weight, 2),
                            currency="USD",
                        ))

        # ---- Headcount ----------------------------------------------------
        for year, months in [(2025, _MONTHS_2025), (2026, _MONTHS_2026)]:
            for _, month, days in months:
                for dept in _DEPARTMENTS:
                    for region in _REGIONS:
                        hc_data = _HEADCOUNT.get((dept, region))
                        if hc_data is None:
                            continue
                        hc_2025, hc_2026, flc = hc_data
                        base_hc = hc_2025 if year == 2025 else hc_2026
                        hc = _HEADCOUNT_OVERRIDES.get((dept, region, year, month), base_hc)
                        db.add(Headcount(
                            period_start=date(year, month, 1),
                            period_end=date(year, month, days),
                            department=dept,
                            region=region,
                            headcount=hc,
                            avg_fully_loaded_cost=flc,
                        ))

        db.commit()
        print("Seeded AcmeSaaS demo dataset — Jan–Jun 2025 & 2026, line-item invoices, headcount.")
    finally:
        if close_db:
            db.close()


if __name__ == "__main__":
    seed_data(force_recreate=True)

"""The sample company: Coastal Range Group, three Australian entities, Oct-Dec 2026, AUD.

Deterministic (fixed seed), and returned as file bytes so the sample goes
through the same readers as a real upload. Four errors are planted (PLANTED)
and the demo must always find them:

1. Logistics: stock received from a supplier with no bill ever following.
2. Wholesale: an invoice billed twice after a skipped end-of-day run.
3. Retail: a December invoice posted on 5 Jan 2027, which the reported
   December revenue already includes.
4. Retail: a bank debit with no ledger entry.
"""
from __future__ import annotations

import csv
import io
import random
from collections import defaultdict
from datetime import date, timedelta
from typing import Dict, List, Tuple

import pandas as pd

COMPANY = "Coastal Range Group"
QUARTER = "2026-Q4"
MONTHS = ["2026-10", "2026-11", "2026-12"]
QUARTER_END = date(2026, 12, 31)
LAST_BANK_DATE = date(2026, 12, 29)  # every ledger bank posting clears inside the quarter

ENTITIES = {"W": "Wholesale", "R": "Retail", "L": "Logistics"}

CHART = {
    "1000": ("Bank - Operating", "Bank"),
    "1100": ("Accounts Receivable", "Accounts Receivable"),
    "1200": ("Inventory", "Other Current Asset"),
    "2000": ("Accounts Payable", "Accounts Payable"),
    "2100": ("Goods Received Not Invoiced", "Other Current Liability"),
    "3000": ("Opening Balance Equity", "Equity"),
    "4000": ("Sales - Wholesale", "Income"),
    "4100": ("Sales - Retail stores", "Income"),
    "4200": ("Sales - Online", "Income"),
    "4300": ("Sales - Corporate gifting", "Income"),
    "4400": ("Freight & logistics services", "Income"),
    "5000": ("Cost of goods sold", "Cost of Goods Sold"),
    "5100": ("Packaging consumed", "Cost of Goods Sold"),
    "6000": ("Wages & salaries", "Expense"),
    "6100": ("Rent", "Expense"),
    "6200": ("Marketing", "Expense"),
    "6300": ("Software & IT", "Expense"),
    "6400": ("Utilities", "Expense"),
    "6500": ("Fuel", "Expense"),
    "6510": ("Vehicle maintenance", "Expense"),
    "6600": ("Professional fees", "Expense"),
    "6700": ("Bank & merchant fees", "Expense"),
}

PLANTED = {
    "receipt_without_bill": {"entity": "Logistics", "doc": "RCPT-L-1003", "date": "2026-11-04",
                             "amount": 6980.00, "counterparty": "Pallet Republic"},
    "duplicate_invoice": {"entity": "Wholesale", "original_date": "2026-11-14", "duplicate_date": "2026-11-15",
                          "amount": 8460.00, "counterparty": "Ridgeline Outfitters"},
    "late_invoice": {"entity": "Retail", "date": "2027-01-05", "amount": 12750.00, "month": "2026-12",
                     "counterparty": "Coral Coast Events"},
    "bank_without_ledger": {"entity": "Retail", "date": "2026-12-18", "amount": -1845.00},
}

CONTEXT = {
    "business": "Coastal Range Group designs and sells outdoor and camping gear across Australia.",
    "entities": ("Wholesale sells to outdoor retailers and hotels. Retail runs three Sydney stores "
                 "(Bondi, Chatswood, Parramatta), an online shop and corporate gifting. Logistics runs "
                 "the warehouse and delivers for the group and outside customers."),
    "revenue_lines": "Wholesale orders, store sales, online sales, corporate gifting, freight and logistics services.",
    "seasonality": ("December is our peak month in stores because of Christmas trading. The budget assumes "
                    "store sales about 15% up on November, and we buy extra stock for it."),
    "one_offs": ("Black Friday marketing campaign in November (about A$18k, approved after the budget was set). "
                 "A large one-off order from a hotel group in December. A bulk diesel purchase in November "
                 "ahead of peak season."),
    "owners": "Wholesale: Head of Sales. Retail: Retail Operations Manager. Logistics: Operations Director.",
    "materiality": "Flag anything over A$5,000 or 10% of budget.",
}

WHOLESALE_CUSTOMERS = ["Bayside Hardware Co", "Ridgeline Outfitters", "Kestrel Camping Supplies", "Mulgara Sports",
                       "Saltbush General Store", "Tidewater Marine", "Ironbark Adventure Co", "Bluegum Outdoors"]
FREIGHT_CUSTOMERS = ["Bayside Hardware Co", "Saltbush General Store", "Tidewater Marine", "Mulgara Sports",
                     "Kestrel Camping Supplies"]
CORPORATE_CUSTOMERS = ["Wattle Bay Council", "Kestrel Events Pty Ltd", "Coral Coast Events"]
REFUND_PEOPLE = [("Sarah Nguyen", "sarah.nguyen@example.com", "0412 555 019"),
                 ("James Whitaker", "j.whitaker@example.com", "0423 555 871"),
                 ("Priya Raman", "priya.raman@example.com", "0438 555 260"),
                 ("Liam O'Connor", "liam.oconnor@example.com", "0401 555 733"),
                 ("Emma Kowalski", "emma.k@example.com", "0450 555 914"),
                 ("Noah Fitzgerald", "noah.fitz@example.com", "0466 555 402")]
SUPPLIER_DETAILS = {
    "Eastgate Property Trust": "ABN 51 824 753 556",
    "Pallet Republic": "BSB 062-118 Acc 1043 2291",
    "Brightline Media": "ABN 33 615 902 448",
}


def _month_day(month: str, day: int) -> date:
    y, m = map(int, month.split("-"))
    return date(y, m, day)


def _mon(month: str) -> str:
    return _month_day(month, 1).strftime("%b %Y")


class _Books:
    def __init__(self, seed: int = 20261231):
        self.rng = random.Random(seed)
        self.lines: List[dict] = []
        self.bank: List[dict] = []
        self.counters: Dict[Tuple[str, str], int] = defaultdict(lambda: 1000)

    def doc(self, ent: str, prefix: str) -> str:
        self.counters[(ent, prefix)] += 1
        return f"{prefix}-{ent}-{self.counters[(ent, prefix)]}"

    def money(self, lo: float, hi: float) -> float:
        return round(self.rng.uniform(lo, hi), 2)

    def post(self, ent: str, d: date, txn_type: str, doc: str, cp: str, memo: str,
             legs: List[Tuple[str, float, float]], bank_desc: str = "") -> None:
        for code, debit, credit in legs:
            name, atype = CHART[code]
            self.lines.append({
                "Date": d, "Entity": ENTITIES[ent], "Account Code": code, "Account Name": name,
                "Account Type": atype, "Txn Type": txn_type, "Doc Number": doc, "Counterparty": cp,
                "Memo": memo, "Debit": round(debit, 2), "Credit": round(credit, 2),
            })
            if code == "1000" and txn_type != "Opening Balance":
                assert d <= LAST_BANK_DATE or d > QUARTER_END, (doc, d)
                if d <= QUARTER_END:
                    clear = min(d + timedelta(days=self.rng.randint(0, 2)), QUARTER_END)
                    self.bank.append({"Date": clear, "Entity": ENTITIES[ent],
                                      "Description": bank_desc or cp.upper(),
                                      "amount": round(debit - credit, 2)})

    # --- common patterns ---------------------------------------------------------
    def invoice(self, ent, d, cp, memo, amount, income_code, pay_after=None):
        doc = self.doc(ent, "INV")
        self.post(ent, d, "Invoice", doc, cp, memo, [("1100", amount, 0), (income_code, 0, amount)])
        if pay_after is not None:
            paid = d + timedelta(days=pay_after)
            if paid <= LAST_BANK_DATE:
                self.post(ent, paid, "Payment", self.doc(ent, "PMT"), cp, f"Payment for {doc}",
                          [("1000", amount, 0), ("1100", 0, amount)], f"DEPOSIT {cp.upper()}")
        return doc

    def bill(self, ent, d, cp, memo, amount, debit_code, pay_after=None):
        doc = self.doc(ent, "BILL")
        self.post(ent, d, "Bill", doc, cp, memo, [(debit_code, amount, 0), ("2000", 0, amount)])
        if pay_after is not None:
            paid = d + timedelta(days=pay_after)
            if paid <= LAST_BANK_DATE:
                detail = SUPPLIER_DETAILS.get(cp, "")
                self.post(ent, paid, "Bill Payment", self.doc(ent, "BPMT"), cp, f"Payment for {doc}",
                          [("2000", amount, 0), ("1000", 0, amount)],
                          f"PAYMENT TO {cp.upper()} {detail}".strip())
        return doc

    def spend(self, ent, d, cp, memo, amount, debit_code, bank_desc):
        self.post(ent, d, "Expense", self.doc(ent, "EXP"), cp, memo,
                  [(debit_code, amount, 0), ("1000", 0, amount)], bank_desc)

    def takings(self, ent, d, cp, memo, amount, income_code, bank_desc):
        self.post(ent, d, "Sales Receipt", self.doc(ent, "SR"), cp, memo,
                  [("1000", amount, 0), (income_code, 0, amount)], bank_desc)

    def opening(self, ent, amount):
        self.post(ent, date(2026, 10, 1), "Opening Balance", f"OB-{ent}", "", "Opening balance at 1 Oct 2026",
                  [("1000", amount, 0), ("3000", 0, amount)])


def _wholesale(b: _Books) -> None:
    rng = b.rng
    b.opening("W", 240000.00)
    for month in MONTHS:
        days = sorted(rng.sample(range(1, 29), 22))
        for i, day in enumerate(days):
            d = _month_day(month, day)
            if month == "2026-11" and day in (14, 15):
                continue  # the planted pair below owns these two days
            cp = WHOLESALE_CUSTOMERS[i % len(WHOLESALE_CUSTOMERS)]
            b.invoice("W", d, cp, f"Order SO-{5000 + len(b.lines) % 900}", b.money(7000, 10000), "4000",
                      pay_after=rng.randint(14, 35))
        for i in range(8):
            d = _month_day(month, 2 + i * 3)
            cp = ["Pacific Textile Mills", "Granite Peak Manufacturing"][i % 2]
            b.bill("W", d, cp, f"Stock purchase PO-{4100 + i}", b.money(11500, 13000), "5000", pay_after=30)
        for day in (14, 27):
            b.spend("W", _month_day(month, day), "Payroll", "Fortnightly payroll", b.money(20800, 21200), "6000",
                    "PAYROLL BATCH WHOLESALE")
        b.bill("W", _month_day(month, 1), "Eastgate Property Trust",
               f"Showroom rent {_mon(month)} - ABN 51 824 753 556", 9800.00, "6100", pay_after=4)
        b.bill("W", _month_day(month, 3), "Cloudnest Software", "Subscription", 1450.00, "6300", pay_after=7)
        b.bill("W", _month_day(month, 20), "Gridline Energy", "Electricity", b.money(1050, 1150), "6400", pay_after=7)
        b.bill("W", _month_day(month, 10), "Brightline Media", "Trade catalogue ads", 2500.00, "6200", pay_after=14)
    b.bill("W", date(2026, 10, 15), "Hollis & Grant Accountants", "FY26 audit support", 3200.00, "6600", pay_after=21)
    # Planted 2: the 14 Nov end-of-day run was skipped and re-run on the 15th,
    # so the same order was invoiced again under a new number.
    b.invoice("W", date(2026, 11, 14), "Ridgeline Outfitters", "Order SO-5521", 8460.00, "4000", pay_after=19)
    b.invoice("W", date(2026, 11, 15), "Ridgeline Outfitters", "Order SO-5521", 8460.00, "4000")
    # A real one-off (explained through the context profile, not an error).
    b.invoice("W", date(2026, 12, 9), "Harbourview Hotels Group",
              "Bulk order - 120 room kits for hotel refurbishment", 38500.00, "4000", pay_after=14)
    for day in (5, 7, 8):
        b.invoice("W", date(2027, 1, day), WHOLESALE_CUSTOMERS[day % 8], f"Order SO-{6000 + day}",
                  b.money(7000, 10000), "4000")


def _retail(b: _Books) -> None:
    rng = b.rng
    b.opening("R", 185000.00)
    stores = ["Bondi", "Chatswood", "Parramatta"]
    for month in MONTHS:
        lo, hi = (7050, 7800) if month == "2026-12" else (5200, 5800)
        for store in stores:
            for day in range(2, 30, 3):  # 10 settlements a month
                b.takings("R", _month_day(month, day), f"POS settlement - {store}", f"{store} store takings",
                          b.money(lo, hi), "4100", f"EFTPOS SETTLEMENT {store.upper()}")
        for day in (3, 7, 11, 15, 19, 23, 27):
            b.takings("R", _month_day(month, day), "Shopfront Payments", "Online store payout",
                      b.money(2800, 3200), "4200", "SHOPFRONT PAYOUT")
        for k, day in enumerate((9, 21)):
            name, email, phone = REFUND_PEOPLE[(MONTHS.index(month) * 2 + k) % len(REFUND_PEOPLE)]
            amt = b.money(80, 240)
            b.post("R", _month_day(month, day), "Refund", b.doc("R", "RF"), name,
                   f"Refund order #{10230 + day} - {name}, {email}, {phone}",
                   [("4200", amt, 0), ("1000", 0, amt)], f"REFUND {name.upper()}")
        for i, day in enumerate((6, 13, 20)):
            b.invoice("R", _month_day(month, day), CORPORATE_CUSTOMERS[i], f"Corporate gift order CG-{700 + day}",
                      b.money(6000, 9000), "4300", pay_after=rng.randint(14, 30))
        n_bills = 8 if month == "2026-12" else 6
        for i in range(n_bills):
            cp = ["Summit Trail Apparel", "Granite Peak Manufacturing"][i % 2]
            b.bill("R", _month_day(month, 1 + i * 3), cp, f"Store stock PO-{6100 + i}", b.money(16000, 17000),
                   "5000", pay_after=21)
        for day in (14, 24):
            b.spend("R", _month_day(month, day), "Payroll", "Fortnightly payroll", b.money(27800, 28200), "6000",
                    "PAYROLL BATCH RETAIL")
        b.bill("R", _month_day(month, 1), "Eastgate Property Trust",
               f"Store rent {_mon(month)} - ABN 51 824 753 556", 22500.00, "6100", pay_after=4)
        b.bill("R", _month_day(month, 10), "Brightline Media", "Store window and social ads", 4000.00, "6200",
               pay_after=14)
        b.bill("R", _month_day(month, 3), "Cloudnest Software", "POS and ecommerce subscription", 1800.00, "6300",
               pay_after=7)
        b.bill("R", _month_day(month, 18), "Gridline Energy", "Electricity - 3 stores", b.money(2350, 2450), "6400",
               pay_after=7)
        b.spend("R", _month_day(month, 27), "Coastal Merchant Services", "Card merchant fees", b.money(600, 680),
                "6700", "MERCHANT FEES")
    b.bill("R", date(2026, 11, 18), "Brightline Media", "Black Friday campaign - paid social", 9800.00, "6200",
           pay_after=14)
    b.bill("R", date(2026, 11, 22), "Brightline Media", "Black Friday campaign - outdoor posters", 8400.00, "6200",
           pay_after=14)
    # Planted 3: goods delivered in December, invoiced on 5 January.
    b.invoice("R", date(2027, 1, 5), "Coral Coast Events", "Corporate gift hampers delivered 19 Dec 2026",
              12750.00, "4300")
    b.invoice("R", date(2027, 1, 7), "Wattle Bay Council", "Corporate gift order CG-741", b.money(6000, 9000), "4300")
    # Planted 4: on the bank statement, never entered in the ledger.
    b.bank.append({"Date": date(2026, 12, 18), "Entity": "Retail",
                   "Description": "DIRECT DEBIT EZIDEBIT 448812 EQUIPMENT LEASE", "amount": -1845.00})


def _logistics(b: _Books) -> None:
    rng = b.rng
    b.opening("L", 96000.00)
    # Fixed amounts, far apart, so no bill can be mistaken for another receipt's.
    pallet_amounts = {"2026-10": (5640.00, 7215.50), "2026-11": (6980.00, 5912.40), "2026-12": (7388.00, 5480.25)}
    pallet_days = {"2026-10": (6, 20), "2026-11": (4, 18), "2026-12": (2, 16)}
    for month in MONTHS:
        for i in range(14):
            d = _month_day(month, 1 + i * 2)
            b.invoice("L", d, FREIGHT_CUSTOMERS[i % len(FREIGHT_CUSTOMERS)],
                      f"Freight services - consignment CN-{30000 + i * 7 + MONTHS.index(month) * 100}",
                      b.money(4300, 5700), "4400", pay_after=rng.randint(14, 30))
        for day in (14, 27):
            b.spend("L", _month_day(month, day), "Payroll", "Fortnightly payroll", b.money(15800, 16200), "6000",
                    "PAYROLL BATCH LOGISTICS")
        for day in (6, 13, 20, 27):
            b.bill("L", _month_day(month, day), "Southern Petroleum Fuel Card", "Fleet fuel - weekly statement",
                   b.money(2050, 2250), "6500", pay_after=1)
        b.bill("L", _month_day(month, 16), "Northshore Freight Parts", "Truck servicing", 1200.00, "6510",
               pay_after=7)
        b.bill("L", _month_day(month, 1), "Eastgate Property Trust",
               f"Warehouse rent {_mon(month)} - ABN 51 824 753 556", 6000.00, "6100", pay_after=4)
        b.bill("L", _month_day(month, 3), "Cloudnest Software", "Warehouse system subscription", 900.00, "6300",
               pay_after=7)
        for k, day in enumerate(pallet_days[month]):
            amount = pallet_amounts[month][k]
            d = _month_day(month, day)
            po = f"PO-33{MONTHS.index(month)}{k}"
            doc = b.doc("L", "RCPT")
            b.post("L", d, "Item Receipt", doc, "Pallet Republic", f"Pallets and packaging received - {po}",
                   [("1200", amount, 0), ("2100", 0, amount)])
            if doc == PLANTED["receipt_without_bill"]["doc"]:
                continue  # Planted 1: no bill ever arrives for this receipt.
            b.bill("L", d + timedelta(days=rng.randint(7, 10)), "Pallet Republic", f"Supplier invoice for {po}",
                   amount, "2100", pay_after=10 if d.month != 12 else None)
        consumed = b.money(8800, 9200)
        b.post("L", _month_day(month, 28), "Journal", b.doc("L", "JNL"), "", "Packaging consumed this month",
               [("5100", consumed, 0), ("1200", 0, consumed)])
    b.bill("L", date(2026, 11, 12), "Southern Petroleum Fuel Card", "Bulk diesel top-up ahead of peak season",
           6400.00, "6500", pay_after=1)
    for day in (5, 8):
        b.invoice("L", date(2027, 1, day), FREIGHT_CUSTOMERS[day % 5], f"Freight services - consignment CN-{31000 + day}",
                  b.money(4300, 5700), "4400")


def _build() -> _Books:
    b = _Books()
    _wholesale(b)
    _retail(b)
    _logistics(b)
    b.lines.sort(key=lambda r: (r["Date"], r["Entity"], r["Doc Number"]))
    return b


# --- derived figures -----------------------------------------------------------------

def _pnl(lines: List[dict]) -> Dict[Tuple[str, str, str], float]:
    """(entity, month, account code) -> natural-sign amount for P&L accounts."""
    out: Dict[Tuple[str, str, str], float] = defaultdict(float)
    for r in lines:
        atype = r["Account Type"]
        if atype not in ("Income", "Cost of Goods Sold", "Expense"):
            continue
        month = r["Date"].strftime("%Y-%m")
        if month not in MONTHS:
            continue
        amt = (r["Credit"] - r["Debit"]) if atype == "Income" else (r["Debit"] - r["Credit"])
        out[(r["Entity"], month, r["Account Code"])] += amt
    return out


def _figures(lines: List[dict]) -> Dict[Tuple[str, str], dict]:
    pnl = _pnl(lines)
    out = {}
    for ent in ENTITIES.values():
        cash = 0.0
        for month in MONTHS:
            rev = sum(v for (e, m, c), v in pnl.items() if e == ent and m == month and CHART[c][1] == "Income")
            cogs = sum(v for (e, m, c), v in pnl.items() if e == ent and m == month
                       and CHART[c][1] == "Cost of Goods Sold")
            opex = sum(v for (e, m, c), v in pnl.items() if e == ent and m == month and CHART[c][1] == "Expense")
            cash = sum(r["Debit"] - r["Credit"] for r in lines if r["Entity"] == ent and r["Account Code"] == "1000"
                       and r["Date"].strftime("%Y-%m") <= month)
            out[(ent, month)] = {"Revenue": rev, "COGS": cogs, "Gross margin": rev - cogs,
                                 "Operating expenses": opex, "Net profit": rev - cogs - opex, "Closing cash": cash}
    return out


def _budget(b: _Books) -> List[dict]:
    rng = random.Random(7)
    pnl = _pnl(b.lines)
    clean = dict(pnl)
    clean[("Wholesale", "2026-11", "4000")] -= 8460.00   # the duplicate was never planned
    clean[("Wholesale", "2026-12", "4000")] -= 38500.00  # the hotel order came after the budget
    clean[("Logistics", "2026-11", "6500")] -= 6400.00   # nor was the bulk diesel
    rows: Dict[Tuple[str, str], Dict[str, float]] = defaultdict(dict)
    for (ent, month, code), amt in sorted(clean.items()):
        rows[(ent, code)][month] = round(amt * rng.uniform(0.98, 1.02), -2)
    nov_stores = pnl[("Retail", "2026-11", "4100")]
    rows[("Retail", "4100")]["2026-12"] = round(nov_stores * 1.15, -2)
    rows[("Retail", "6200")]["2026-11"] = 4500.00
    out = []
    for (ent, code), months in sorted(rows.items()):
        row = {"Entity": ent, "Account Code": code, "Account Name": CHART[code][0]}
        for month in MONTHS:
            row[_mon(month)] = months.get(month, 0.0)
        out.append(row)
    return out


# --- file rendering ---------------------------------------------------------------------

def _csv(rows: List[dict], columns: List[str]) -> bytes:
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(columns)
    for r in rows:
        w.writerow([r[c].strftime("%d/%m/%Y") if isinstance(r[c], date) else
                    (f"{r[c]:.2f}" if isinstance(r[c], float) and r[c] else ("" if r[c] == 0.0 else r[c]))
                    for c in columns])
    return buf.getvalue().encode("utf-8")


def _xlsx(rows: List[dict], preamble: List[str]) -> bytes:
    buf = io.BytesIO()
    df = pd.DataFrame(rows)
    with pd.ExcelWriter(buf, engine="openpyxl") as xw:
        pd.DataFrame([[p] for p in preamble]).to_excel(xw, index=False, header=False, startrow=0)
        df.to_excel(xw, index=False, startrow=len(preamble) + 1)
    return buf.getvalue()


def build_files() -> Dict[str, Tuple[str, bytes]]:
    """kind -> (filename, bytes) for gl, bank, budget and reported."""
    b = _build()
    gl_cols = ["Date", "Entity", "Account Code", "Account Name", "Account Type", "Txn Type", "Doc Number",
               "Counterparty", "Memo", "Debit", "Credit"]
    gl = _csv(b.lines, gl_cols)

    bank_rows = []
    for ent in ENTITIES.values():
        bal = next(r["Debit"] for r in b.lines if r["Entity"] == ent and r["Txn Type"] == "Opening Balance"
                   and r["Account Code"] == "1000")
        lines = sorted((x for x in b.bank if x["Entity"] == ent), key=lambda x: (x["Date"], x["Description"]))
        bank_rows.append({"Date": date(2026, 10, 1), "Entity": ent, "Description": "OPENING BALANCE",
                          "Debit": 0.0, "Credit": 0.0, "Balance": round(bal, 2)})
        for x in lines:
            bal += x["amount"]
            bank_rows.append({"Date": x["Date"], "Entity": ent, "Description": x["Description"],
                              "Debit": round(-x["amount"], 2) if x["amount"] < 0 else 0.0,
                              "Credit": round(x["amount"], 2) if x["amount"] > 0 else 0.0,
                              "Balance": round(bal, 2)})
    bank = _csv(bank_rows, ["Date", "Entity", "Description", "Debit", "Credit", "Balance"])

    budget = _xlsx(_budget(b), [f"{COMPANY} - Budget FY27 (Q2 view)", "AUD"])

    figures = _figures(b.lines)
    late = PLANTED["late_invoice"]
    f = figures[(late["entity"], late["month"])]
    for key in ("Revenue", "Gross margin", "Net profit"):
        f[key] += late["amount"]  # the reporting pack counted the December hampers
    reported_rows = [{"Entity": ent, "Month": _mon(month), **{k: round(v, 2) for k, v in figures[(ent, month)].items()}}
                     for ent in ENTITIES.values() for month in MONTHS]
    reported = _xlsx(reported_rows, [f"{COMPANY} - Q2 FY27 management accounts (as reported)", "AUD"])

    return {
        "gl": ("coastal_range_general_ledger_q4_2026.csv", gl),
        "bank": ("coastal_range_bank_statements_q4_2026.csv", bank),
        "budget": ("coastal_range_budget_q4_2026.xlsx", budget),
        "reported": ("coastal_range_reported_figures_q4_2026.xlsx", reported),
    }

"""One company's October books, exported the way five ERPs really lay out
their trial balance, GL and chart of accounts, read back and checked to the
cent.

The layouts follow what each product's standard reports export: title rows,
blank or oddly named headers, account paths, codes in brackets, section
headings and totals, opening/closing balance rows, nested sub-account
headings, net-change next to balance columns, and an Amount column signed in
each account's own direction (QuickBooks). If a reader change breaks one of
them, this file says which ERP's customers it would hit.
"""
import csv
import io
import json
from collections import defaultdict
from datetime import date

import pandas as pd
import pytest

from app.close import ledger_files as LF
from app.connectors.posting_ledger import CREDIT_NORMAL, PNL_SECTION, natural_amount

# --- the company ----------------------------------------------------------------------
# number, parent, name, type, Xero code, opening balance at 30 Sep (debit minus credit,
# year to date for P&L accounts)
ACCOUNTS = [
    ("1010", "Cash", "Operating Bank Account", "Bank", "090", 50000.00),
    ("1020", "Cash", "Payroll Bank Account", "Bank", "091", 10000.00),
    ("1200", None, "Accounts Receivable", "Accounts Receivable", "610", 20000.00),
    ("1500", None, "Equipment", "Fixed Asset", "710", 30000.00),
    ("2000", None, "Accounts Payable", "Accounts Payable", "800", -15000.00),
    ("2100", None, "Sales Tax Payable", "Other Current Liability", "820", -2000.00),
    ("3000", None, "Retained Earnings", "Equity", "960", -46000.00),
    ("4000", None, "Consulting Revenue", "Income", "200", -60000.00),
    ("4100", None, "Product Sales", "Income", "210", -40000.00),
    ("5000", None, "Cost of Goods Sold", "Cost of Goods Sold", "310", 25000.00),
    ("6100", "Utilities", "Gas and Electric", "Expense", "445", 4000.00),
    ("6110", "Utilities", "Water", "Expense", "446", 1000.00),
    ("6200", None, "Rent Expense", "Expense", "469", 18000.00),
    ("6300", None, "Office Supplies", "Expense", "461", 2000.00),
    ("8000", None, "Depreciation", "Expense", "416", 3000.00),
]
A = {a[0]: a for a in ACCOUNTS}
PARENT_NUMBER = {"Cash": "1000", "Utilities": "6000"}

# date, type, doc, name, memo, [(account, debit, credit)]
TXNS = [
    ("2026-10-03", "Invoice", "INV-101", "Acme Corp", "Implementation",
     [("1200", 5350.00, 0), ("4000", 0, 5000.00), ("2100", 0, 350.00)]),
    ("2026-10-05", "Bill", "B-201", "Landlord LLC", "October rent", [("6200", 2000.00, 0), ("2000", 0, 2000.00)]),
    ("2026-10-07", "Payment", "PMT-1", "Acme Corp", "", [("1010", 5350.00, 0), ("1200", 0, 5350.00)]),
    ("2026-10-10", "Sales Receipt", "SR-301", "Walk-in", "Widgets", [("1010", 1200.50, 0), ("4100", 0, 1200.50)]),
    ("2026-10-10", "Journal Entry", "JE-11", "", "Widget cost", [("5000", 480.20, 0), ("1010", 0, 480.20)]),
    ("2026-10-12", "Bill Payment", "BP-9", "Landlord LLC", "", [("2000", 2000.00, 0), ("1010", 0, 2000.00)]),
    ("2026-10-15", "Expense", "E-77", "City Power", "Gas and electric", [("6100", 310.75, 0), ("1010", 0, 310.75)]),
    ("2026-10-15", "Expense", "E-78", "City Water", "", [("6110", 85.40, 0), ("1010", 0, 85.40)]),
    ("2026-10-20", "Transfer", "T-5", "", "Fund payroll", [("1020", 3000.00, 0), ("1010", 0, 3000.00)]),
    ("2026-10-22", "Bill", "B-202", "Staples", "Paper", [("6300", 129.99, 0), ("2000", 0, 129.99)]),
    ("2026-10-31", "Journal Entry", "JE-12", "", "October depreciation", [("8000", 500.00, 0), ("1500", 0, 500.00)]),
    ("2026-10-31", "Credit Memo", "CM-4", "Acme Corp", "Discount", [("4000", 250.00, 0), ("1200", 0, 250.00)]),
]


def _closing():
    bal = {n: a[5] for n, a in A.items()}
    for *_, lines in TXNS:
        for acct, dr, cr in lines:
            bal[acct] = round(bal[acct] + dr - cr, 2)
    return bal


CLOSING = _closing()
OCT_PNL = defaultdict(float)  # natural sign, as the close shows it
for *_, lines in TXNS:
    for acct, dr, cr in lines:
        if A[acct][3] in PNL_SECTION:
            OCT_PNL[acct] = round(OCT_PNL[acct] + natural_amount(A[acct][3], dr, cr), 2)
assert round(sum(CLOSING.values()), 2) == 0 and OCT_PNL["4000"] == 4750.00


def path(n, sep=":"):
    _, parent, name, *_ = A[n]
    return f"{parent}{sep}{name}" if parent else name


def money(x, dollar=False):
    s = f"{abs(x):,.2f}"
    return ("$" if dollar else "") + s


def to_csv(rows):
    buf = io.StringIO()
    csv.writer(buf, lineterminator="\n").writerows(rows)
    return buf.getvalue().encode()


def to_xlsx(rows):
    buf = io.BytesIO()
    pd.DataFrame(rows).to_excel(buf, header=False, index=False)
    return buf.getvalue()


def dr_cr(balance, dollar=False):
    return (money(balance, dollar), "") if balance >= 0 else ("", money(balance, dollar))


def lines_by_account():
    out = defaultdict(list)
    for d, typ, doc, name, memo, lines in TXNS:
        for acct, dr, cr in lines:
            out[acct].append((d, typ, doc, name, memo, dr, cr))
    return out


# --- QuickBooks Online ------------------------------------------------------------------
# Trial Balance: blank first header, full names with ":", no types, TOTAL, a footer.
# General Ledger: account headings nested for sub-accounts, Beginning Balance rows, an
# Amount column in each account's own direction, a Balance column, "Total for ...".
# Account List: the chart, with QuickBooks' plural type names.

def qbo_tb(balances=None, as_of="October 31, 2026"):
    balances = balances or CLOSING
    rows = [["Sidwell Test Co"], ["Trial Balance"], [f"As of {as_of}"], [],
            ["", "Debit", "Credit"]]
    for n, *_ in ACCOUNTS:
        rows.append([path(n), *dr_cr(balances[n])])
    total = sum(b for b in balances.values() if b > 0)
    rows += [["TOTAL", f"${total:,.2f}", f"${total:,.2f}"], [],
             ["Accrual Basis Tuesday, November 3, 2026 10:12 AM GMTZ"]]
    return to_csv(rows)


def qbo_gl():
    by = lines_by_account()
    rows = [["Sidwell Test Co"], ["General Ledger"], ["October 2026"], [],
            ["", "Date", "Transaction Type", "Num", "Name", "Memo/Description", "Split", "Amount", "Balance"]]

    def block(n):
        opening = A[n][5]
        natural = -1 if A[n][3] in CREDIT_NORMAL else 1
        bal = opening * natural
        rows.append([A[n][2]])
        rows.append(["Beginning Balance", "", "", "", "", "", "", "", f"{bal:,.2f}"])
        for d, typ, doc, name, memo, dr, cr in by[n]:
            amt = (dr - cr) * natural
            bal += amt
            y, mth, day = d.split("-")
            rows.append(["", f"{mth}/{day}/{y}", typ, doc, name, memo, "-Split-", f"{amt:,.2f}", f"{bal:,.2f}"])
        rows.append([f"Total for {A[n][2]}", "", "", "", "", "", "", f"{sum((dr - cr) * natural for *_, dr, cr in by[n]):,.2f}", ""])

    done = set()
    for n, parent, *_ in ACCOUNTS:
        if not by[n] or n in done:
            continue
        if parent:
            rows.append([parent])
            for m, p2, *_ in ACCOUNTS:
                if p2 == parent and by[m]:
                    block(m)
                    done.add(m)
            rows.append([f"Total for {parent}", "", "", "", "", "", "", "", ""])
        else:
            block(n)
    rows += [["TOTAL", "", "", "", "", "", "", "", ""], [], ["Accrual Basis Tuesday, November 3, 2026 10:14 AM GMTZ"]]
    return to_xlsx(rows)  # QuickBooks exports to Excel; dates stay text here as they do there


QBO_TYPES = {"Bank": "Bank", "Accounts Receivable": "Accounts receivable (A/R)", "Fixed Asset": "Fixed Assets",
             "Accounts Payable": "Accounts payable (A/P)", "Other Current Liability": "Other Current Liabilities",
             "Equity": "Equity", "Income": "Income", "Cost of Goods Sold": "Cost of Goods Sold",
             "Expense": "Expenses"}


def qbo_chart():
    rows = [["Sidwell Test Co"], ["Account List"], [], ["Account", "Type", "Detail type", "Description", "Balance"]]
    rows.append(["Cash", "Bank", "Checking", "", "0.00"])
    rows.append(["Utilities", "Expenses", "Utilities", "", ""])
    for n, *_ in ACCOUNTS:
        rows.append([path(n), QBO_TYPES[A[n][3]], "", "", ""])
    return to_csv(rows)


# --- NetSuite ----------------------------------------------------------------------------
# Trial Balance: "Account" as "1000 Cash : 1010 Operating Bank Account", parent rows with
# no amounts, "Total - ..." rows, $ amounts. GL: a saved-search export, flat, with dates
# like 10/3/2026. Chart: Number, Name, Type.

def ns_label(n):
    _, parent, name, *_ = A[n]
    own = f"{n} {name}"
    return f"{PARENT_NUMBER[parent]} {parent} : {own}" if parent else own


def ns_tb():
    rows = [["Sidwell Test Co"], ["Trial Balance"], ["End of Oct 2026"], [], ["Account", "Debit", "Credit"]]
    current_parent = None
    for n, parent, *_ in ACCOUNTS:
        if parent != current_parent:
            if current_parent:
                rows.append([f"Total - {PARENT_NUMBER[current_parent]} {current_parent}", "", ""])
            if parent:
                rows.append([f"{PARENT_NUMBER[parent]} {parent}", "", ""])
            current_parent = parent
        rows.append([ns_label(n), *dr_cr(CLOSING[n], dollar=True)])
    total = sum(b for b in CLOSING.values() if b > 0)
    rows.append(["Total", f"${total:,.2f}", f"${total:,.2f}"])
    return to_csv(rows)


def ns_gl():
    rows = [["Date", "Account", "Type", "Document Number", "Name", "Memo", "Debit", "Credit"]]
    for d, typ, doc, name, memo, lines in TXNS:
        y, mth, day = d.split("-")
        for acct, dr, cr in lines:
            rows.append([f"{int(mth)}/{int(day)}/{y}", ns_label(acct), typ, doc, name, memo,
                         f"${dr:,.2f}" if dr else "", f"${cr:,.2f}" if cr else ""])
    return to_csv(rows)


def ns_chart():
    rows = [["Number", "Name", "Type", "Description"],
            ["1000", "Cash", "Bank", "header"], ["6000", "Utilities", "Expense", "header"],
            ["9999", "Headcount", "Statistical", ""]]
    for n, *_ in ACCOUNTS:
        rows.append([n, path(n, " : "), A[n][3], ""])
    return to_csv(rows)


# --- Xero -------------------------------------------------------------------------------
# Trial Balance: section headings (Revenue, Expenses, Assets...), "Name (code)", Debit /
# Credit for the period next to YTD Debit / YTD Credit. Account Transactions: grouped by
# account, Opening Balance / Closing Balance rows, "1 Oct 2026" dates. Chart: *Code, *Name,
# *Type with Xero's type names.

XERO_SECTION = {"Bank": "Assets", "Accounts Receivable": "Assets", "Fixed Asset": "Assets",
                "Accounts Payable": "Liabilities", "Other Current Liability": "Liabilities", "Equity": "Equity",
                "Income": "Revenue", "Cost of Goods Sold": "Expenses", "Expense": "Expenses"}
XERO_TYPES = {"Bank": "Bank", "Accounts Receivable": "Current Asset", "Fixed Asset": "Fixed Asset",
              "Accounts Payable": "Current Liability", "Other Current Liability": "Current Liability",
              "Equity": "Equity", "Income": "Revenue", "Cost of Goods Sold": "Direct Costs", "Expense": "Expense"}


def xero_label(n):
    return f"{A[n][2]} ({A[n][4]})"


def xero_tb():
    rows = [["Trial Balance"], ["Sidwell Test Co"], ["As at 31 October 2026"], [],
            ["Account", "Debit", "Credit", "YTD Debit", "YTD Credit"]]
    movement = defaultdict(float)
    for *_, lines in TXNS:
        for acct, dr, cr in lines:
            movement[acct] += dr - cr
    for section in ("Revenue", "Expenses", "Assets", "Liabilities", "Equity"):
        rows.append([section])
        for n, *_ in ACCOUNTS:
            if XERO_SECTION[A[n][3]] == section:
                rows.append([xero_label(n), *dr_cr(movement[n]), *dr_cr(CLOSING[n])])
    total = sum(b for b in CLOSING.values() if b > 0)
    rows.append(["Total", "", "", f"{total:,.2f}", f"{total:,.2f}"])
    return to_csv(rows)


def xero_gl():
    by = lines_by_account()
    rows = [["Account Transactions"], ["Sidwell Test Co"], ["For the period 1 October 2026 to 31 October 2026"], [],
            ["Date", "Source", "Description", "Reference", "Debit", "Credit", "Running Balance", "Gross", "Tax"]]
    for n, *_ in ACCOUNTS:
        if not by[n]:
            continue
        rows.append([xero_label(n)])
        rows.append(["Opening Balance", "", "", "", "", "", f"{A[n][5]:,.2f}", "", ""])
        for d, typ, doc, name, memo, dr, cr in by[n]:
            day = date.fromisoformat(d)
            rows.append([f"{day.day} {day:%b %Y}", typ, f"{name} - {memo}".strip(" -"), doc,
                         f"{dr:,.2f}" if dr else "", f"{cr:,.2f}" if cr else "", "", "", ""])
        rows.append([f"Total {xero_label(n)}", "", "", "", "", "", "", "", ""])
        rows.append(["Closing Balance", "", "", "", "", "", f"{CLOSING[n]:,.2f}", "", ""])
    return to_csv(rows)


def xero_chart():
    rows = [["*Code", "*Name", "*Type", "*Tax Code", "Description"]]
    for n, *_ in ACCOUNTS:
        rows.append([A[n][4], A[n][2], XERO_TYPES[A[n][3]], "Tax Exempt", ""])
    return to_csv(rows)


# --- Business Central ----------------------------------------------------------------------
# Trial Balance: No. / Name, Begin-Total heading rows and "Total ..." rows that carry
# amounts, Net Change and Balance at Date columns side by side. G/L Entries: Posting Date,
# G/L Account No., one signed Amount (debit positive), real Excel dates. Chart: "Account
# Type" says Posting/Heading; "Account Category" holds the type.

BC_CATEGORY = {"Bank": "Assets", "Accounts Receivable": "Assets", "Fixed Asset": "Assets",
               "Accounts Payable": "Liabilities", "Other Current Liability": "Liabilities", "Equity": "Equity",
               "Income": "Income", "Cost of Goods Sold": "Cost of Goods Sold", "Expense": "Expense"}


def bc_tb():
    movement = defaultdict(float)
    for *_, lines in TXNS:
        for acct, dr, cr in lines:
            movement[acct] += dr - cr
    rows = [["Trial Balance"], ["CRONUS Test"], ["Period: 10/01/2026..10/31/2026"], [],
            ["No.", "Name", "Net Change Debit", "Net Change Credit", "Balance at Date Debit", "Balance at Date Credit"]]
    current = None
    for n, parent, name, *_ in ACCOUNTS:
        if parent != current:
            if current:
                kids = [m for m, p, *_ in ACCOUNTS if p == current]
                rows.append([str(int(PARENT_NUMBER[current]) + 99), f"Total {current}",
                             *dr_cr(sum(movement[m] for m in kids)), *dr_cr(sum(CLOSING[m] for m in kids))])
            if parent:
                rows.append([PARENT_NUMBER[parent], parent, "", "", "", ""])
            current = parent
        rows.append([n, name, *dr_cr(movement[n]), *dr_cr(CLOSING[n])])
    return to_xlsx(rows)


def bc_gl():
    rows = [["Posting Date", "Document Type", "Document No.", "G/L Account No.", "G/L Account Name", "Description",
             "Amount", "Entry No."]]
    entry = 1000
    for d, typ, doc, name, memo, lines in TXNS:
        for acct, dr, cr in lines:
            entry += 1
            rows.append([pd.Timestamp(d), typ, doc, acct, A[acct][2], memo or name, round(dr - cr, 2), entry])
    return to_xlsx(rows)


def bc_chart():
    rows = [["No.", "Name", "Income/Balance", "Account Category", "Account Subcategory", "Account Type"],
            ["1000", "Cash", "Balance Sheet", "Assets", "Cash", "Begin-Total"]]
    for n, *_ in ACCOUNTS:
        rows.append([n, A[n][2], "Income Statement" if A[n][3] in PNL_SECTION else "Balance Sheet",
                     BC_CATEGORY[A[n][3]], "", "Posting"])
    return to_xlsx(rows)


# --- Sage 50 -------------------------------------------------------------------------------
# Trial Balance: N/C, Name, Debit, Credit, no types (numbers follow Sage's ranges, where 8000s
# are overheads). Nominal activity: day-first dates.

def sage_tb():
    rows = [["Sidwell Test Co"], ["Period Trial Balance"], ["To Period: Month 10, October 2026"], [],
            ["N/C", "Name", "Debit", "Credit"]]
    for n, *_ in ACCOUNTS:
        rows.append([n, A[n][2], *dr_cr(CLOSING[n])])
    total = sum(b for b in CLOSING.values() if b > 0)
    rows.append(["", "Totals:", f"{total:,.2f}", f"{total:,.2f}"])
    return to_csv(rows)


def sage_gl():
    rows = [["Date", "N/C", "Type", "Ref", "Details", "Debit", "Credit"]]
    for d, typ, doc, name, memo, lines in TXNS:
        y, mth, day = d.split("-")
        for acct, dr, cr in lines:
            rows.append([f"{day}/{mth}/{y}", acct, typ, doc, memo or name, f"{dr:.2f}" if dr else "",
                         f"{cr:.2f}" if cr else ""])
    return to_csv(rows)


# --- checks -----------------------------------------------------------------------------

def balances_by_number(accounts, key):
    """{our account number: (balance, type, source)} from the parsed accounts."""
    out = {}
    for a in accounts:
        out[key(a)] = (a["balance"], a["account_type"], a["type_source"])
    return out


def check_tb(parsed, key, expect_source=None):
    assert not any(i["level"] == "error" for i in parsed["issues"]), parsed["issues"]
    got = balances_by_number(parsed["accounts"], key)
    assert set(got) == set(A), sorted(set(got) ^ set(A))
    for n, (bal, atype, source) in got.items():
        assert bal == CLOSING[n], (n, bal, CLOSING[n])
        assert atype == A[n][3], (n, atype, A[n][3], source)
        if expect_source:
            assert source == expect_source, (n, source)
    assert parsed["summary"]["difference"] == 0.0
    assert sorted(parsed["summary"]["bank_accounts"]) == sorted(
        a["name"] for a in parsed["accounts"] if A[key(a)][3] == "Bank")


def check_gl(parsed, accounts, key):
    assert not any(i["level"] in ("error", "warning") for i in parsed["issues"]), parsed["issues"]
    assert parsed["new_accounts"] == [] and parsed["months"] == ["2026-10"]
    assert parsed["summary"]["lines"] == sum(len(t[5]) for t in TXNS)
    by_id = {a["id"]: a for a in accounts}
    pnl = defaultdict(float)
    for l in parsed["lines"]:
        a = by_id[l["account_id"]]
        if a["account_type"] in PNL_SECTION:
            pnl[key(a)] = round(pnl[key(a)] + natural_amount(a["account_type"], l["debit"], l["credit"]), 2)
    assert dict(pnl) == dict(OCT_PNL)
    # the GL rolls the opening balances forward to the trial balance, account by account
    for a in accounts:
        moved = round(sum(l["debit"] - l["credit"] for l in parsed["lines"] if l["account_id"] == a["id"]), 2)
        assert round(A[key(a)][5] + moved, 2) == a["balance"], key(a)


def by_name(a):
    return next(n for n in A if path(n) == a["name"] or A[n][2] == a["name"])


def by_number(a):
    return a["number"]


def by_xero_code(a):
    return next(n for n in A if A[n][4] == a["number"])


def test_quickbooks_online_exports():
    chart = LF.parse_chart_of_accounts(qbo_chart(), "Account List.csv")
    assert not any(i["level"] == "error" for i in chart["issues"]), chart["issues"]
    assert chart["mapping"]["type"] == "Type"

    bare = LF.parse_trial_balance(qbo_tb(), "Trial Balance.csv")
    assert bare["mapping"]["name"] == "Column 1" and bare["summary"]["skipped_total_rows"] == 1
    assert any("chart of accounts" in i["message"] for i in bare["issues"])  # types were guessed: says how to fix
    check_tb(bare, by_name, expect_source="guessed")  # and for this company the names were enough

    tb = LF.parse_trial_balance(qbo_tb(), "Trial Balance.csv", chart=chart["accounts"])
    check_tb(tb, by_name, expect_source="chart")

    gl = LF.parse_gl_detail(qbo_gl(), "General Ledger.xlsx", tb["accounts"])
    posted = len({a for t in TXNS for a, *_ in t[5]})
    assert gl["summary"]["amount_sign"] == "natural" and gl["summary"]["balance_rows_skipped"] == posted
    assert any("own direction" in i["message"] for i in gl["issues"] if i["level"] == "info")
    gl["issues"] = [i for i in gl["issues"] if i["level"] != "info"]
    check_gl(gl, tb["accounts"], by_name)


def test_netsuite_exports():
    tb = LF.parse_trial_balance(ns_tb(), "TrialBalance.csv")
    check_tb(tb, by_number)  # no types in the file: headings, names and numbers agree here
    assert tb["summary"]["skipped_total_rows"] == 3

    chart = LF.parse_chart_of_accounts(ns_chart(), "Accounts.csv")
    assert any("Statistical" in i["message"] for i in chart["issues"])
    tb = LF.parse_trial_balance(ns_tb(), "TrialBalance.csv", chart=chart["accounts"])
    check_tb(tb, by_number, expect_source="chart")

    gl = LF.parse_gl_detail(ns_gl(), "TransactionDetail.csv", tb["accounts"])
    check_gl(gl, tb["accounts"], by_number)


def test_xero_exports():
    tb = LF.parse_trial_balance(xero_tb(), "Trial_Balance.csv")
    assert tb["mapping"]["debit"] == "YTD Debit" and tb["mapping"]["credit"] == "YTD Credit"
    sections = {by_xero_code(a): (a["account_type"], a["type_source"]) for a in tb["accounts"]}
    # Section headings give every type except cost of sales, which Xero files under Expenses
    assert sections["5000"] == ("Expense", "section")
    assert sections["1010"] == ("Bank", "section") and sections["1200"] == ("Accounts Receivable", "section")
    assert sections["4000"] == ("Income", "section") and sections["1500"] == ("Fixed Asset", "section")

    chart = LF.parse_chart_of_accounts(xero_chart(), "ChartOfAccounts.csv")
    assert chart["mapping"] == {"number": "*Code", "name": "*Name", "type": "*Type"}
    tb = LF.parse_trial_balance(xero_tb(), "Trial_Balance.csv", chart=chart["accounts"])
    check_tb(tb, by_xero_code, expect_source="chart")

    gl = LF.parse_gl_detail(xero_gl(), "Account_Transactions.csv", tb["accounts"])
    assert gl["summary"]["balance_rows_skipped"] == 2 * len({a for t in TXNS for a, *_ in t[5]})
    check_gl(gl, tb["accounts"], by_xero_code)


def test_business_central_exports():
    tb = LF.parse_trial_balance(bc_tb(), "Trial Balance.xlsx")
    assert tb["mapping"]["debit"] == "Balance at Date Debit" and tb["mapping"]["number"] == "No."
    chart = LF.parse_chart_of_accounts(bc_chart(), "Chart of Accounts.xlsx")
    assert chart["mapping"]["type"] == "Account Category"
    tb = LF.parse_trial_balance(bc_tb(), "Trial Balance.xlsx", chart=chart["accounts"])
    check_tb(tb, by_number, expect_source="chart")

    gl = LF.parse_gl_detail(bc_gl(), "General Ledger Entries.xlsx", tb["accounts"])
    assert gl["mapping"]["number"] == "G/L Account No." and gl["summary"]["amount_sign"] == "debit"
    check_gl(gl, tb["accounts"], by_number)


def test_sage_50_exports():
    tb = LF.parse_trial_balance(sage_tb(), "TB.csv")
    assert tb["mapping"]["number"] == "N/C"
    check_tb(tb, by_number, expect_source="guessed")  # 8000 Depreciation is an expense despite its number
    gl = LF.parse_gl_detail(sage_gl(), "Nominal Activity.csv", tb["accounts"])
    check_gl(gl, tb["accounts"], by_number)


@pytest.mark.parametrize("sign", ["debit", "natural"])
def test_the_amount_sign_can_be_set_by_hand(sign):
    tb = LF.parse_trial_balance(qbo_tb(), "tb.csv", chart=LF.parse_chart_of_accounts(qbo_chart(), "c.csv")["accounts"])
    gl = LF.parse_gl_detail(qbo_gl(), "gl.xlsx", tb["accounts"], {"amount_sign": sign})
    assert gl["summary"]["amount_sign"] == sign
    unbalanced = any("debits and credits differ" in i["message"] for i in gl["issues"])
    assert unbalanced == (sign == "debit")


def test_a_memo_saying_opening_balance_is_still_a_posting():
    gl = LF.parse_gl_detail(
        b"Date,Account,Memo,Debit,Credit\n2026-10-01,1000 Checking,Opening Balance,500,\n"
        b"2026-10-01,3000 Equity,Opening Balance,,500\n",
        "gl.csv", [{"id": "1000", "number": "1000", "name": "Checking", "account_type": "Bank"},
                   {"id": "3000", "number": "3000", "name": "Equity", "account_type": "Equity"}])
    assert gl["summary"]["lines"] == 2 and gl["summary"]["balance_rows_skipped"] == 0


# --- the whole flow through the API, as a QuickBooks customer would do it ------------------

def _llm(messages):
    facts = json.loads(messages[1]["content"].split("Facts:\n", 1)[1])
    top = facts["drivers"][0]
    return json.dumps({"explanation": f"{top['counterparty']} drove it.", "nature": "one-off",
                       "cited_txn_ids": top["txn_ids"][:1] or [facts["postings"][0]["txn_id"]]})


def test_a_quickbooks_customer_closes_on_their_exports(db_session, make_org_owner, authed_client, monkeypatch):
    from app.close import explain as X

    monkeypatch.setattr(X, "default_llm", _llm)
    api = authed_client(make_org_owner())
    lid = api.post("/api/close/ledgers/file", json={"name": "Sidwell Test Co (QuickBooks)"}).json()["id"]

    def upload(kind, name, data, month=None, save=True, ctype="text/csv"):
        form = {"save": "true" if save else "false", **({"month": month} if month else {})}
        r = api.post(f"/api/close/ledgers/{lid}/files/{kind}", data=form, files={"file": (name, data, ctype)})
        assert r.status_code == 200, r.text
        return r.json()

    tb = upload("trial_balance", "Trial Balance.csv", qbo_tb(), "2026-10", save=False)["preview"]
    assert tb["summary"]["type_sources"] == {"guessed": 15}
    upload("trial_balance", "Trial Balance.csv", qbo_tb(), "2026-10")
    assert api.get(f"/api/close/ledgers/{lid}/files").json()["type_sources"] == {"guessed": 15}

    chart = upload("chart_of_accounts", "Account List.csv", qbo_chart(), save=False)["preview"]
    assert chart["ok"] and chart["summary"]["tb_accounts_typed"] == 15 and chart["replaces_chart"] is False
    ledger = upload("chart_of_accounts", "Account List.csv", qbo_chart())["ledger"]
    assert ledger["has_chart"] and ledger["type_sources"] == {"chart": 15}
    assert next(f for f in ledger["files"] if f["kind"] == "chart_of_accounts")["month"] == ""

    upload("trial_balance", "Trial Balance Sep.csv", qbo_tb({n: a[5] for n, a in A.items()}, "September 30, 2026"),
           "2026-09")
    gl = upload("gl_detail", "General Ledger.xlsx", qbo_gl(), save=False,
                ctype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")["preview"]
    assert gl["ok"] and gl["summary"]["amount_sign"] == "natural" and gl["mapping"]["amount_sign"] == "natural"
    upload("gl_detail", "General Ledger.xlsx", qbo_gl(),
           ctype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")

    pid = api.post("/api/close/periods", json={"data_source_id": lid, "month": "2026-10"}).json()["period"]["id"]
    state = api.post(f"/api/close/periods/{pid}/run").json()
    assert state["run"]["status"] == "succeeded", state["run"]["error"]
    checks = {c["id"]: c["status"] for c in state["tie_outs"]}
    assert checks["tb_balances"] == "pass" and checks["bank_rollforward"] == "pass", state["tie_outs"]
    actual = {v["account_name"]: v["actual"] for v in state["variances"]}
    for n, amount in OCT_PNL.items():
        assert actual[path(n)] == amount, (n, actual)

    # Removing the chart puts the guessed types back, and the panel says so
    chart_id = next(f["id"] for f in ledger["files"] if f["kind"] == "chart_of_accounts")
    after = api.delete(f"/api/close/ledgers/{lid}/files/{chart_id}").json()
    assert not after["has_chart"] and after["type_sources"] == {"guessed": 15}

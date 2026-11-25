# The problem Sidwell solves

Source: *How corporate finance works end to end* (research doc, 30 Sep 2026).

## Problem

Mid-sized finance teams ($50M–$500M revenue) spend nearly half their time
collecting and checking numbers across systems that don't talk to each other.
So the close is slow, variances arrive without reasons, and the numbers can't
be proven to the CFO or an auditor. The big vendors' AI only works inside
their own ERP, and mid-sized companies run a mix: one ERP, a planning tool,
bank portals and lots of spreadsheets.

Evidence: 46% of FP&A time goes to collecting and checking data (FP&A Trends,
2025); cash reconciliation alone takes 20–50 hours a month across 3–5 systems
(Ledge, 2025); 50% of teams take over 5 working days to close (Ledge, 2025);
40% of CFOs don't fully trust their financial data (BlackLine, 2024).

## What Sidwell does

**We do the collecting, matching and proving, so your team closes faster and
your numbers hold up to an auditor.**

Rules:
- AI finds, explains and drafts.
- Fixed code does the maths.
- A person approves anything that goes out.
- Every number and sentence links to its source.

Ranked focus (from the research):
1. Cross-system data collection and reconciliation
2. Close support: variance explanations with evidence
3. Audit-ready evidence trail

## The proof of concept

One flow, end to end, for one month: **Collect → Match → Prove → Explain → Approve.**

| Step | What the PoC does |
|---|---|
| Collect | Pull the month from QuickBooks (ERP stand-in): trial balance, P&L by month, GL detail. Add the customer's bank statement export and budget sheet (CSV or Excel, any common layout), or a generated demo of each. |
| Match | Reconcile bank ↔ ledger line by line; unmatched items become exceptions. Tie out: debits = credits, P&L = GL postings per account, mapped totals = the ledger's net income. |
| Prove | Every number, match and explanation keeps its source. Export an evidence pack. |
| Explain | Material variances vs budget and prior month, computed in code, explained by AI from the actual GL postings, each explanation citing its transactions. |
| Approve | A person reviews and approves each line and exception; every action is logged. |

Out of scope for the PoC: flash vs final, forecast, workflow runner, roles and
sign-off chain, notifications, live change detection, ERP connectors, direct
bank feeds and planning-tool connectors (files are uploaded by hand).

Known limits to say out loud in a demo:
- QuickBooks is a small-business system; the target customer runs NetSuite,
  Dynamics or similar. The ledger contract (`backend/app/connectors/ledger.py`)
  is how those plug in next.
- Until a customer uploads their own files, the bank statement and budget are
  generated demo inputs, labelled as such on screen and in the evidence pack.
- One bank account is reconciled per close; PDF bank statements aren't read
  (export CSV or Excel from the bank portal).

## Assumptions to test with FP&A people
1. Collecting and checking data, not analysis, is the real time sink.
2. Traceability is what makes AI-written commentary trustworthy.
3. A mid-sized finance lead will connect their systems to try it.
4. Matching across systems (not inside one ERP) is the gap worth paying for.

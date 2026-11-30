# Checking Sidwell's NetSuite connection on a real account

Sidwell reads NetSuite through a read-only connection. It has been tested
against a simulated NetSuite, not yet a real account. This one-off check, about
30 minutes for a NetSuite administrator, proves it on yours before a pilot
relies on it. Nothing is written to NetSuite.

## 1. Which account to use

Use a **sandbox account** (account ID ending `_SB1`, `_SB2`...) if you have one:
it holds a copy of your real books, so the check is meaningful and production
is untouched. A production account also works, because every call only reads.

NetSuite doesn't offer free self-serve developer accounts. Developer and Test
Drive accounts come through Oracle's SuiteCloud Developer Network partner
programme or your NetSuite account manager.

## 2. Set up access (administrator, about 15 minutes)

1. **Enable features**: Setup > Company > Enable Features > SuiteCloud. Tick
   **REST Web Services** and **Token-Based Authentication**.
2. **Create a role** for Sidwell, e.g. "Sidwell read-only", with these
   permissions, all at View level:
   - Setup: Log in using Access Tokens; REST Web Services.
   - Reports: SuiteAnalytics Workbook.
   - Lists: Accounts; Accounting Periods.
   - Transactions: Find Transaction, plus the transaction types you use
     (invoices, bills, journals, cheques, deposits...).

   For a OneWorld account, give the role the subsidiaries Sidwell should see.
3. **Create an integration record**: Setup > Integration > Manage
   Integrations > New. Name it "Sidwell" and tick **Token-Based
   Authentication**. Untick TBA: Authorization Flow and Authorization Code
   Grant. Save, then copy the **consumer key and secret**. They're shown only
   once.
4. **Create an access token**: Setup > Users/Roles > Access Tokens > New.
   Choose the Sidwell integration, a user, and the Sidwell role. Copy the
   **token ID and secret**. They're shown only once.

## 3. Export two reports for a closed month

Pick a month that is already closed, for example last month.

- **Trial Balance** at that month end: Reports > Financial > Trial Balance.
  Export as CSV.
- **Income Statement** for that month only: Reports > Financial > Income
  Statement. Export as CSV.

These let the check compare Sidwell's numbers with NetSuite's own reports,
account by account.

## 4. Run the check

Put the credentials in a file, `netsuite.env`. Keep this file private and
delete it afterwards.

```
NETSUITE_ACCOUNT_ID=1234567_SB1
NETSUITE_CONSUMER_KEY=...
NETSUITE_CONSUMER_SECRET=...
NETSUITE_TOKEN_ID=...
NETSUITE_TOKEN_SECRET=...
# NETSUITE_SUBSIDIARY_ID=3     only to check one subsidiary of a OneWorld account
# NETSUITE_BOOK_ID=2           only for a secondary accounting book
```

Then, from `v1/backend`:

```
venv/Scripts/python scripts/verify_netsuite.py --month 2026-10 --env-file netsuite.env \
    --compare-tb TrialBalance.csv --compare-pnl IncomeStatement.csv --out netsuite-check.json
```

(On macOS or Linux, use `venv/bin/python`.)

## 5. What it checks

| Check | What a pass means |
| --- | --- |
| Connect | The token, role and features are set up correctly. |
| Posting period | NetSuite has a posting period that is exactly the calendar month. Sidwell reads by calendar month, so a 4-4-5 fiscal calendar fails here and needs a change in Sidwell first. |
| Account types | Every posting account has a type Sidwell understands. |
| Posting lines | The month's lines were read, every transaction balances, and every line's account is visible to the role. |
| Trial balance balances | Debits equal credits at month end. |
| Roll-forward | For each account, the change between the two month-end balances equals the month's lines. |
| Matches NetSuite's trial balance | Each balance sheet account agrees with NetSuite's own report to the cent. Income, expense and equity balances are left out: NetSuite's report shows them for the fiscal year, while the ledger lines run from the start. |
| Matches NetSuite's income statement | Each income and expense account for the month agrees with NetSuite's own report to the cent. |

The two "Matches" checks prove the numbers are right. The other checks prove
they are consistent. `netsuite-check.json` contains the account ID and the
results, never the secrets. Send that file to Sidwell.

## If something fails

- **Connect: "rejected the credentials"**: the token was made for another role
  or account, or the role lacks "Log in using Access Tokens" or "REST Web
  Services".
- **Posting lines: none at all**: the role can't see transactions. Add Find
  Transaction and the transaction types. On OneWorld, also give the role the
  subsidiaries.
- **Transactions don't balance**: the account has more than one accounting
  book. Set `NETSUITE_BOOK_ID`.
- **Lines post to accounts the role can't see**: give the role access to all
  accounts, or to the subsidiary that owns them.
- **Matches: an account differs**: send the report file. That is exactly the
  case this check exists to find.

When you're done, revoke the access token (Setup > Users/Roles > Access
Tokens) unless the pilot will use it.

# Sidwell API quickstart

The Sidwell API lets your own systems run a month-end close and read the
results. A typical flow:

1. Open a close period.
2. Upload your ledger exports, or use a connected QuickBooks or NetSuite ledger.
3. Run the close.
4. Read the tie-outs, the bank reconciliation and the variance explanations,
   each with the postings it cites.

The full reference, with every field, is at `/v1/docs` on your Sidwell server.
`/v1/reference` has the same content in a reading layout, and the OpenAPI file
is at `/v1/openapi.json`.

## 1. Get a key

An organisation owner opens the account menu, then **API keys**, and creates a
key with only the scopes it needs:

| Scope | Allows |
| --- | --- |
| `close:read` | Read ledgers, close periods, variances and evidence packs |
| `close:run` | Open periods, set materiality, run the close |
| `files:write` | Create file-based ledgers and upload exports, bank statements, budgets and signed-off numbers |

The key is shown once. Keep it in your secrets manager.

A key acts with the permissions of the person who created it. It stops working
when it's revoked, when it expires, or when that person leaves the
organisation.

Approving a close isn't in the API. Sign-off stays with a person, in the app.
Because a key acts for its creator, a close run with a key counts its creator
as the preparer, so that person can't approve it either.

## 2. Close a month from exports

The examples use bash, with `SIDWELL` set to your server's address (for
example `https://sidwell.yourfirm.internal`) and `SIDWELL_KEY` set to the key.

```bash
AUTH="Authorization: Bearer $SIDWELL_KEY"

# Check the key
curl -s -H "$AUTH" $SIDWELL/v1/key

# A ledger made of your exports
LEDGER=$(curl -s -H "$AUTH" -H "Content-Type: application/json" \
  -d '{"name": "Acme Inc.", "currency": "USD"}' $SIDWELL/v1/ledgers | jq .id)

# Upload the exports. Add -F dry_run=true to see how a file is read without saving it.
curl -s -H "$AUTH" -F file=@TrialBalance-Oct.csv -F month=2026-10 $SIDWELL/v1/ledgers/$LEDGER/files/trial_balance
curl -s -H "$AUTH" -F file=@TrialBalance-Sep.csv -F month=2026-09 $SIDWELL/v1/ledgers/$LEDGER/files/trial_balance
curl -s -H "$AUTH" -F file=@ChartOfAccounts.csv $SIDWELL/v1/ledgers/$LEDGER/files/chart_of_accounts
curl -s -H "$AUTH" -F file=@GeneralLedger-Oct.xlsx $SIDWELL/v1/ledgers/$LEDGER/files/gl_detail

# Open October. It's safe to repeat: you get the existing period back with 200.
PERIOD=$(curl -s -H "$AUTH" -H "Content-Type: application/json" \
  -d "{\"ledger_id\": $LEDGER, \"month\": \"2026-10\"}" $SIDWELL/v1/periods | jq .id)

# Optional: what counts as material (the larger of the two thresholds)
curl -s -X PATCH -H "$AUTH" -H "Content-Type: application/json" \
  -d '{"materiality": {"absolute": 5000, "percent": 0.1}}' $SIDWELL/v1/periods/$PERIOD

# Run it, then read the material variances
curl -s -X POST -H "$AUTH" $SIDWELL/v1/periods/$PERIOD/runs | jq '.tie_outs[] | {name, status}'
curl -s -H "$AUTH" "$SIDWELL/v1/periods/$PERIOD/variances?material=true" \
  | jq '.data[] | {account_name, variance, explanation, citations}'

# The auditor's workbook
curl -s -H "$AUTH" -o evidence.xlsx $SIDWELL/v1/periods/$PERIOD/evidence-pack
```

## Errors

Every error has the same shape:

```json
{"error": {"type": "permission_error", "message": "This API key doesn't have the 'files:write' scope. ...", "request_id": "fd59dc6e..."}}
```

| Status | `type` | Meaning |
| --- | --- | --- |
| 401 | `authentication_error` | No key, or the key is invalid, revoked or expired |
| 403 | `permission_error` | The key doesn't have the scope |
| 404 | `not_found` | It doesn't exist in your organisation |
| 409 | `conflict` | The close can't do that now, for example running before the files are there. The message says what to do |
| 422 | `invalid_request` | The request or the file couldn't be used. `details` lists each problem |
| 429 | `rate_limited` | Over 120 requests a minute. Wait for `Retry-After` seconds |

Quote the `request_id` (also sent in the `X-Request-ID` header) when asking
for help.

## Stability

Within `/v1`, fields are only ever added, never renamed or removed. Breaking
changes would go to `/v2`.

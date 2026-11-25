"""QuickBooks Online connector: OAuth2-authenticated, read-only access to a
company's chart of accounts, journal entries, and GL balances.

Unlike SQLAlchemyConnector, this isn't a SQL database -- there's no arbitrary
table introspection. The three "tables" it exposes are fixed, hand-mapped
shapes over QBO's Accounting API:

  * accounts         -> the Account entity (chart of accounts)
  * journal_entries  -> the JournalEntry entity, flattened one row per line
  * gl_balances       -> the TrialBalance report, flattened one row per account

plus the three standard ledger tables (app/connectors/ledger.py), each for any
date range via the LedgerSource methods and for a default range via
read_table():

  * trial_balance    -> TrialBalance report for start_date..end_date
  * pnl_by_month     -> ProfitAndLoss report summarised by month, one row per
                        account per month
  * gl_detail        -> GeneralLedger report, one row per posting

sa_engine() is not overridden (stays None, the base class default), so this
is a pull-only connector: read_table() does the QBO API call and hands back
a Polars DataFrame; there is no SQL pushdown path.

No write-back: supports_write() is not overridden either, so it stays False
and write_rows() raises NotImplementedError, same as every other connector
that hasn't opted in.

OAuth token lifecycle: access tokens expire hourly. Each call that hits the
API checks expiry first and refreshes if needed (_ensure_fresh_token). A
refreshed token pair is persisted back to the owning DataSource row via its
own short-lived DB session (self.data_source_id) rather than depending on
the caller to commit -- Intuit rotates the refresh token on every use, so
losing a refresh here would eventually strand the connection.
"""
import json
import re
import time
from datetime import date, datetime, timedelta
from typing import Any, Dict, List, Optional

import polars as pl
import requests

from app.core import egress

from app.connectors.base import ColumnInfo, ConnectionResult, SourceConnector, TableInfo
from app.connectors.ledger import (
    LEDGER_SCHEMAS,
    LEDGER_TABLES,
    LedgerSource,
    default_period,
    validate_range,
)
from app.core.config import settings

TOKEN_URL = "https://oauth.platform.intuit.com/oauth2/v1/tokens/bearer"
AUTHORIZE_URL = "https://appcenter.intuit.com/connect/oauth2"
REVOKE_URL = "https://developer.api.intuit.com/v2/oauth2/tokens/revoke"
SCOPE = "com.intuit.quickbooks.accounting"

_API_BASES = {
    "sandbox": "https://sandbox-quickbooks.api.intuit.com",
    "production": "https://quickbooks.api.intuit.com",
}

# Refresh this many seconds before actual expiry, so a call doesn't race a
# token that's about to die mid-request.
_REFRESH_MARGIN_SECONDS = 60
_REQUEST_TIMEOUT = 15

TABLES = ("accounts", "journal_entries", "gl_balances") + LEDGER_TABLES

_SCHEMAS: Dict[str, List[tuple]] = {
    "accounts": [
        ("id", "string"),
        ("name", "string"),
        ("account_type", "string"),
        ("account_sub_type", "string"),
        ("classification", "string"),
        ("current_balance", "number"),
        ("active", "boolean"),
        ("fully_qualified_name", "string"),
    ],
    "journal_entries": [
        ("journal_entry_id", "string"),
        ("txn_date", "date"),
        ("doc_number", "string"),
        ("private_note", "string"),
        ("line_id", "string"),
        ("account_id", "string"),
        ("account_name", "string"),
        ("posting_type", "string"),
        ("amount", "number"),
        ("description", "string"),
    ],
    "gl_balances": [
        ("account_id", "string"),
        ("account", "string"),
        ("debit", "number"),
        ("credit", "number"),
    ],
    **LEDGER_SCHEMAS,
}


class QuickBooksApiError(RuntimeError):
    """Raised for a non-2xx QuickBooks API/OAuth response, message extracted
    from Intuit's error body where possible."""


def build_authorize_url(state: str, redirect_uri: str) -> str:
    from urllib.parse import urlencode

    params = {
        "client_id": settings.QBO_CLIENT_ID,
        "response_type": "code",
        "scope": SCOPE,
        "redirect_uri": redirect_uri,
        "state": state,
    }
    return f"{AUTHORIZE_URL}?{urlencode(params)}"


def _token_request(data: dict) -> dict:
    resp = requests.post(
        egress.check(TOKEN_URL, "QuickBooks sign-in"),
        data=data,
        auth=(settings.QBO_CLIENT_ID, settings.QBO_CLIENT_SECRET),
        headers={"Accept": "application/json"},
        timeout=_REQUEST_TIMEOUT,
    )
    if resp.status_code >= 400:
        raise QuickBooksApiError(f"QuickBooks token request failed ({resp.status_code}): {resp.text[:500]}")
    return resp.json()


def exchange_code_for_tokens(code: str, redirect_uri: str) -> dict:
    """Authorization-code grant: the one-time `code` from the OAuth callback
    for a fresh access_token/refresh_token pair."""
    return _token_request({"grant_type": "authorization_code", "code": code, "redirect_uri": redirect_uri})


def _refresh_token_request(refresh_token: str) -> dict:
    return _token_request({"grant_type": "refresh_token", "refresh_token": refresh_token})


def revoke_token(token: str) -> None:
    """Revoke a refresh (or access) token at Intuit, ending Sidwell's grant
    for that company. Revoking the refresh token invalidates the access
    token issued alongside it."""
    resp = requests.post(
        egress.check(REVOKE_URL, "QuickBooks disconnect"),
        json={"token": token},
        auth=(settings.QBO_CLIENT_ID, settings.QBO_CLIENT_SECRET),
        headers={"Accept": "application/json", "Content-Type": "application/json"},
        timeout=_REQUEST_TIMEOUT,
    )
    if resp.status_code >= 400:
        raise QuickBooksApiError(f"QuickBooks token revoke failed ({resp.status_code})")


class QuickBooksConnector(SourceConnector, LedgerSource):
    kind = "quickbooks"

    def __init__(
        self,
        data_source_id: int,
        org_id: int,
        realm_id: str,
        environment: str,
        access_token: Optional[str],
        refresh_token: Optional[str],
        access_token_expires_at: Optional[datetime],
    ):
        self.data_source_id = data_source_id
        self.org_id = org_id
        self.realm_id = realm_id
        self.environment = environment if environment in _API_BASES else "sandbox"
        self._access_token = access_token
        self._refresh_token = refresh_token
        self._expires_at = access_token_expires_at or datetime.utcnow()
        self._company_name: Optional[str] = None

    # -- token lifecycle ------------------------------------------------
    def _api_base(self) -> str:
        return _API_BASES[self.environment]

    def _ensure_fresh_token(self) -> None:
        if self._access_token and datetime.utcnow() < self._expires_at - timedelta(
            seconds=_REFRESH_MARGIN_SECONDS
        ):
            return
        self._refresh_access_token()

    def _refresh_access_token(self) -> None:
        if not self._refresh_token:
            raise QuickBooksApiError(
                "This QuickBooks connection has no refresh token -- it needs to be reconnected via OAuth."
            )
        payload = _refresh_token_request(self._refresh_token)
        self._access_token = payload["access_token"]
        self._refresh_token = payload.get("refresh_token", self._refresh_token)
        self._expires_at = datetime.utcnow() + timedelta(seconds=int(payload.get("expires_in", 3600)))
        self._persist_tokens()

    def _persist_tokens(self) -> None:
        # Its own session, deliberately: callers of read_table()/test_connection()
        # (a preview, a chat query, a scheduled pull) don't reliably commit
        # afterward, and losing a rotated refresh token here would eventually
        # strand the connection. See module docstring.
        from app.core.crypto import encrypt
        from app.db import models
        from app.db.session import SessionLocal

        db = SessionLocal()
        try:
            src = db.query(models.DataSource).filter(models.DataSource.id == self.data_source_id).first()
            if src is None:
                return
            src.secret_ciphertext = encrypt(
                json.dumps(
                    {
                        "access_token": self._access_token,
                        "refresh_token": self._refresh_token,
                        "access_token_expires_at": self._expires_at.isoformat(),
                    }
                )
            )
            db.commit()
        finally:
            db.close()

    # -- HTTP -------------------------------------------------------------
    def _get(self, path: str, params: Optional[dict] = None) -> dict:
        self._ensure_fresh_token()
        resp = requests.get(
            egress.check(f"{self._api_base()}{path}", "QuickBooks data"),
            params=params,
            headers={"Authorization": f"Bearer {self._access_token}", "Accept": "application/json"},
            timeout=_REQUEST_TIMEOUT,
        )
        if resp.status_code >= 400:
            raise QuickBooksApiError(_describe_error(resp))
        return resp.json()

    def _query(self, sql: str) -> dict:
        return self._get(f"/v3/company/{self.realm_id}/query", params={"query": sql})

    # -- interface ----------------------------------------------------------
    def test_connection(self) -> ConnectionResult:
        started = time.perf_counter()
        try:
            info = self._get(f"/v3/company/{self.realm_id}/companyinfo/{self.realm_id}")
            company_name = (info.get("CompanyInfo") or {}).get("CompanyName")
            latency = int((time.perf_counter() - started) * 1000)
            return ConnectionResult(
                ok=True,
                message=f"Connected to QuickBooks company '{company_name}'.",
                latency_ms=latency,
                diagnostics={"realm_id": self.realm_id, "environment": self.environment, "read_only": True},
            )
        except Exception as e:
            latency = int((time.perf_counter() - started) * 1000)
            return ConnectionResult(ok=False, message=str(e), latency_ms=latency)

    def list_tables(self) -> List[TableInfo]:
        return [TableInfo(name=t, kind="table") for t in TABLES]

    def introspect(self, table: str) -> List[ColumnInfo]:
        if table not in _SCHEMAS:
            raise ValueError(f"Unknown QuickBooks table: {table!r}. Must be one of {TABLES}.")
        return [ColumnInfo(name=n, raw_type=t, normalized_type=t) for n, t in _SCHEMAS[table]]

    def read_table(
        self, table: str, columns: Optional[List[str]] = None, limit: Optional[int] = None
    ) -> pl.DataFrame:
        if table == "accounts":
            rows = self._read_accounts(limit)
        elif table == "journal_entries":
            rows = self._read_journal_entries(limit)
        elif table == "gl_balances":
            rows = self._read_gl_balances(limit)
        elif table in LEDGER_TABLES:
            start, end = default_period(table)
            reader = {
                "trial_balance": self.ledger_trial_balance,
                "pnl_by_month": self.ledger_pnl_by_month,
                "gl_detail": self.ledger_gl_detail,
            }[table]
            rows = reader(start, end)
            if limit:
                rows = rows[: int(limit)]
        else:
            raise ValueError(f"Unknown QuickBooks table: {table!r}. Must be one of {TABLES}.")

        if columns:
            rows = [{c: r.get(c) for c in columns} for r in rows]
        return pl.DataFrame(rows) if rows else pl.DataFrame()

    # -- per-table reads ------------------------------------------------
    def _max_results(self, limit: Optional[int]) -> int:
        # QBO's SQL-like query language caps MAXRESULTS at 1000 and this
        # connector doesn't paginate beyond one page, same as
        # SQLAlchemyConnector.read_table()'s single-page LIMIT.
        return min(int(limit), 1000) if limit else 1000

    def _read_accounts(self, limit: Optional[int]) -> List[dict]:
        data = self._query(f"SELECT * FROM Account MAXRESULTS {self._max_results(limit)}")
        accounts = (data.get("QueryResponse") or {}).get("Account") or []
        return [
            {
                "id": a.get("Id"),
                "name": a.get("Name"),
                "account_type": a.get("AccountType"),
                "account_sub_type": a.get("AccountSubType"),
                "classification": a.get("Classification"),
                "current_balance": a.get("CurrentBalance"),
                "active": a.get("Active"),
                "fully_qualified_name": a.get("FullyQualifiedName"),
            }
            for a in accounts
        ]

    def _read_journal_entries(self, limit: Optional[int]) -> List[dict]:
        data = self._query(f"SELECT * FROM JournalEntry MAXRESULTS {self._max_results(limit)}")
        entries = (data.get("QueryResponse") or {}).get("JournalEntry") or []
        rows: List[dict] = []
        for e in entries:
            for line in e.get("Line") or []:
                detail = line.get("JournalEntryLineDetail") or {}
                account_ref = detail.get("AccountRef") or {}
                rows.append(
                    {
                        "journal_entry_id": e.get("Id"),
                        "txn_date": e.get("TxnDate"),
                        "doc_number": e.get("DocNumber"),
                        "private_note": e.get("PrivateNote"),
                        "line_id": line.get("Id"),
                        "account_id": account_ref.get("value"),
                        "account_name": account_ref.get("name"),
                        "posting_type": detail.get("PostingType"),
                        "amount": line.get("Amount"),
                        "description": line.get("Description"),
                    }
                )
        return rows

    def _read_gl_balances(self, limit: Optional[int]) -> List[dict]:
        report = self._get(f"/v3/company/{self.realm_id}/reports/TrialBalance")
        rows = flatten_trial_balance(report)
        return rows[: int(limit)] if limit else rows

    # -- standard ledger tables (app/connectors/ledger.py) ---------------
    def _entity(self) -> str:
        """The company name, used as the `entity` on every ledger row."""
        if self._company_name is None:
            try:
                info = self._get(f"/v3/company/{self.realm_id}/companyinfo/{self.realm_id}")
                self._company_name = (info.get("CompanyInfo") or {}).get("CompanyName") or self.realm_id
            except QuickBooksApiError:
                self._company_name = self.realm_id
        return self._company_name

    def _report(self, name: str, start: date, end: date, **extra: str) -> dict:
        validate_range(start, end)
        params = {"start_date": start.isoformat(), "end_date": end.isoformat(), **extra}
        return self._get(f"/v3/company/{self.realm_id}/reports/{name}", params=params)

    def ledger_trial_balance(self, start: date, end: date) -> List[dict]:
        report = self._report("TrialBalance", start, end)
        return trial_balance_rows(report, self._entity(), start, end)

    def ledger_pnl_by_month(self, start: date, end: date) -> List[dict]:
        report = self._report("ProfitAndLoss", start, end, summarize_column_by="Month")
        self._reported_net_income = pnl_net_income_by_month(report)
        return flatten_pnl_by_month(report, self._entity())

    def ledger_gl_detail(self, start: date, end: date) -> List[dict]:
        report = self._report("GeneralLedger", start, end)
        return flatten_general_ledger(report, self._entity())


def _describe_error(resp: "requests.Response") -> str:
    try:
        body = resp.json()
        fault = body.get("Fault") or {}
        errors = fault.get("Error") or []
        if errors:
            first = errors[0]
            return f"QuickBooks API error ({resp.status_code}): {first.get('Message')} -- {first.get('Detail')}"
    except ValueError:
        pass
    return f"QuickBooks API error ({resp.status_code}): {resp.text[:500]}"


def flatten_trial_balance(report: dict) -> List[dict]:
    """Flatten QBO's TrialBalance report JSON (nested Rows/ColData, per
    https://developer.intuit.com report shapes) into one dict per account.

    Only leaf rows that carry their own ColData are kept -- a report's
    Section/Summary wrapper rows (subtotals, "Total Income" etc.) are
    intentionally dropped, since the goal here is a flat per-account balance
    table, not a reproduction of the report's visual layout.
    """
    columns = (report.get("Columns") or {}).get("Column") or []
    col_titles = [c.get("ColTitle", "") for c in columns]

    out: List[dict] = []

    def walk(rows: Optional[List[dict]]) -> None:
        for row in rows or []:
            col_data = row.get("ColData")
            if col_data:
                out.append(_trial_balance_row(col_data, col_titles))
            nested = (row.get("Rows") or {}).get("Row")
            if nested:
                walk(nested)

    walk((report.get("Rows") or {}).get("Row"))
    return out


def _trial_balance_row(col_data: List[dict], col_titles: List[str]) -> dict:
    first = col_data[0] if col_data else {}
    row = {"account_id": first.get("id"), "account": first.get("value"), "debit": None, "credit": None}
    for title, cell in zip(col_titles[1:], col_data[1:]):
        if title.lower() == "debit":
            row["debit"] = _to_number(cell.get("value"))
        elif title.lower() == "credit":
            row["credit"] = _to_number(cell.get("value"))
    return row


def _to_number(value: Any) -> Optional[float]:
    if value in (None, ""):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


# ---------------------------------------------------------------------------
# Report parsers for the standard ledger tables. QBO reports share one shape:
# Header (currency, period), Columns.Column (titles + MetaData such as ColKey,
# StartDate, EndDate) and nested Rows.Row, where a row is either a "Data" row
# with its own ColData or a "Section" with Header / Rows / Summary. Only leaf
# account/posting rows are emitted; headers, subtotals and totals are not.
# ---------------------------------------------------------------------------
_ISO_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

_PNL_SECTIONS = {
    "Income": "Income",
    "COGS": "Cost of goods sold",
    "Expenses": "Expenses",
    "OtherIncome": "Other income",
    "OtherExpenses": "Other expenses",
}


def _report_currency(report: dict) -> Optional[str]:
    return (report.get("Header") or {}).get("Currency")


def _col_meta(column: dict) -> Dict[str, str]:
    return {m.get("Name"): m.get("Value") for m in column.get("MetaData") or [] if m.get("Name")}


def trial_balance_rows(report: dict, entity: str, start: date, end: date) -> List[dict]:
    """TrialBalance report for a period -> standard `trial_balance` rows."""
    currency = _report_currency(report)
    out = []
    for r in flatten_trial_balance(report):
        if not r.get("account_id"):
            continue  # a stray label row with no account behind it
        debit, credit = r.get("debit") or 0.0, r.get("credit") or 0.0
        out.append(
            {
                "entity": entity,
                "period_start": start.isoformat(),
                "period_end": end.isoformat(),
                "account_id": r["account_id"],
                "account_name": r.get("account"),
                "debit": debit,
                "credit": credit,
                "balance": round(debit - credit, 2),
                "currency": currency,
            }
        )
    return out


def flatten_pnl_by_month(report: dict, entity: str) -> List[dict]:
    """ProfitAndLoss report summarised by month -> one standard `pnl_by_month`
    row per account per month that has an amount. The report's Total column
    and every subtotal (Gross Profit, Net Income...) are left out."""
    columns = (report.get("Columns") or {}).get("Column") or []
    month_cols = []  # (index, start, end)
    for i, col in enumerate(columns):
        meta = _col_meta(col)
        if i > 0 and meta.get("StartDate") and meta.get("EndDate"):
            month_cols.append((i, meta["StartDate"], meta["EndDate"]))
    currency = _report_currency(report)
    out: List[dict] = []

    def emit(col_data: List[dict], section: Optional[str]) -> None:
        first = col_data[0] if col_data else {}
        account_id = first.get("id")
        if not account_id:
            return
        for i, start, end in month_cols:
            if i >= len(col_data):
                continue
            amount = _to_number(col_data[i].get("value"))
            if amount is None:
                continue
            out.append(
                {
                    "entity": entity,
                    "month": start[:7],
                    "month_start": start,
                    "month_end": end,
                    "section": section,
                    "account_id": account_id,
                    "account_name": first.get("value"),
                    "amount": amount,
                    "currency": currency,
                }
            )

    def walk(rows: Optional[List[dict]], section: Optional[str]) -> None:
        for row in rows or []:
            section_here = _PNL_SECTIONS.get(row.get("group"), section)
            if row.get("ColData"):
                emit(row["ColData"], section_here)
            # A parent account with sub-accounts is a Section whose Header
            # carries the parent's own postings; its Summary is the subtotal.
            header = (row.get("Header") or {}).get("ColData")
            if header:
                emit(header, section_here)
            walk((row.get("Rows") or {}).get("Row"), section_here)

    walk((report.get("Rows") or {}).get("Row"), None)
    return out


def pnl_net_income_by_month(report: dict) -> Dict[str, float]:
    """The report's own "Net Income" figure for each month column."""
    columns = (report.get("Columns") or {}).get("Column") or []
    months = {
        i: _col_meta(col)["StartDate"][:7]
        for i, col in enumerate(columns)
        if i > 0 and _col_meta(col).get("StartDate")
    }

    def find(rows: Optional[List[dict]]) -> Optional[dict]:
        for row in rows or []:
            if row.get("group") == "NetIncome":
                return row
            found = find((row.get("Rows") or {}).get("Row"))
            if found:
                return found
        return None

    row = find((report.get("Rows") or {}).get("Row"))
    cells = ((row or {}).get("Summary") or {}).get("ColData") or []
    return {m: (_to_number(cells[i].get("value")) or 0.0) for i, m in months.items() if i < len(cells)}


# GeneralLedger column keys, with the column titles QBO uses as a fallback.
_GL_COLUMNS = {
    "tx_date": ("date",),
    "txn_type": ("transaction type",),
    "doc_num": ("num", "no.", "doc num"),
    "name": ("name",),
    "memo": ("memo/description", "memo", "description"),
    "split_acc": ("split", "split account"),
    "subt_nat_amount": ("amount",),
}


def _gl_column_index(columns: List[dict]) -> Dict[str, int]:
    index: Dict[str, int] = {}
    for i, col in enumerate(columns):
        key = _col_meta(col).get("ColKey")
        title = (col.get("ColTitle") or "").strip().lower()
        for wanted, titles in _GL_COLUMNS.items():
            if wanted in index:
                continue
            if key == wanted or (key is None and title in titles):
                index[wanted] = i
    return index


def flatten_general_ledger(report: dict, entity: str) -> List[dict]:
    """GeneralLedger report -> one standard `gl_detail` row per posting.
    Opening ("Beginning Balance") rows and per-account totals are left out:
    only rows dated inside the report period are postings."""
    columns = (report.get("Columns") or {}).get("Column") or []
    idx = _gl_column_index(columns)
    currency = _report_currency(report)
    out: List[dict] = []

    def cell(col_data: List[dict], key: str) -> dict:
        i = idx.get(key)
        return col_data[i] if i is not None and i < len(col_data) else {}

    def walk(rows: Optional[List[dict]], account: Optional[dict]) -> None:
        for row in rows or []:
            header = (row.get("Header") or {}).get("ColData") or []
            account_here = account
            if header and header[0].get("id"):
                account_here = {"id": header[0].get("id"), "name": header[0].get("value")}
            col_data = row.get("ColData")
            if col_data and account_here:
                txn_date = cell(col_data, "tx_date").get("value") or ""
                if _ISO_DATE.match(txn_date):
                    txn = cell(col_data, "txn_type")
                    out.append(
                        {
                            "entity": entity,
                            "account_id": account_here["id"],
                            "account_name": account_here["name"],
                            "txn_date": txn_date,
                            "txn_type": txn.get("value") or None,
                            "txn_id": txn.get("id"),
                            "doc_number": cell(col_data, "doc_num").get("value") or None,
                            "counterparty": cell(col_data, "name").get("value") or None,
                            "memo": cell(col_data, "memo").get("value") or None,
                            "split_account": cell(col_data, "split_acc").get("value") or None,
                            "amount": _to_number(cell(col_data, "subt_nat_amount").get("value")),
                            "currency": currency,
                        }
                    )
            walk((row.get("Rows") or {}).get("Row"), account_here)

    walk((report.get("Rows") or {}).get("Row"), None)
    return out

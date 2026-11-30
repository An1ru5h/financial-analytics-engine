"""Oracle NetSuite, read-only, over SuiteQL (REST web services).

Authentication is token-based (TBA, OAuth 1.0a signed with HMAC-SHA256): the
customer creates an integration record (consumer key and secret) and an access
token for a read-only role (token id and secret) in their own NetSuite
account. Sidwell stores the four values encrypted and signs every request; it
never sees a NetSuite password.

The role needs: Log in using Access Tokens, REST Web Services, SuiteAnalytics
Workbook, Lists > Accounts (view) and Transactions > Find Transaction (view).

What is read, all through POST /services/rest/query/v1/suiteql:
- the chart of accounts (account),
- posting accounting lines with their transaction (transactionaccountingline
  joined to transaction and accountingperiod), by posting period,
- balances to a period end (the same lines, summed by account).

NOT YET VERIFIED AGAINST A LIVE NETSUITE ACCOUNT. The record and field names
below follow NetSuite's SuiteQL schema as documented; confirm them on a
sandbox account before a pilot relies on this connector.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
import time
from datetime import date
from typing import Dict, List, Optional
from urllib.parse import quote

import requests

from app.connectors.base import ConnectionResult, SourceConnector
from app.connectors.posting_ledger import PostingLedger
from app.core import egress

PAGE = 1000
MAX_ROWS = 100_000  # SuiteQL over REST stops paging here; split the period if a query needs more
TIMEOUT = 60


class NetSuiteError(RuntimeError):
    pass


def _pct(s: str) -> str:
    return quote(str(s), safe="~-._")


def account_host(account_id: str) -> str:
    """'1234567_SB1' -> '1234567-sb1.suitetalk.api.netsuite.com'."""
    return f"{account_id.strip().lower().replace('_', '-')}.suitetalk.api.netsuite.com"


def oauth_header(method: str, url: str, query: Dict[str, str], account_id: str, consumer_key: str,
                 consumer_secret: str, token_id: str, token_secret: str,
                 nonce: Optional[str] = None, timestamp: Optional[str] = None) -> str:
    """The Authorization header for one NetSuite TBA request (OAuth 1.0a, HMAC-SHA256)."""
    oauth = {
        "oauth_consumer_key": consumer_key,
        "oauth_token": token_id,
        "oauth_signature_method": "HMAC-SHA256",
        "oauth_timestamp": timestamp or str(int(time.time())),
        "oauth_nonce": nonce or secrets.token_hex(16),
        "oauth_version": "1.0",
    }
    params = sorted((_pct(k), _pct(v)) for k, v in {**query, **oauth}.items())
    param_str = "&".join(f"{k}={v}" for k, v in params)
    base = "&".join([method.upper(), _pct(url), _pct(param_str)])
    key = f"{_pct(consumer_secret)}&{_pct(token_secret)}"
    sig = base64.b64encode(hmac.new(key.encode(), base.encode(), hashlib.sha256).digest()).decode()
    realm = account_id.strip().upper().replace("-", "_")
    parts = [f'realm="{realm}"'] + [f'{k}="{_pct(v)}"' for k, v in oauth.items()] + [f'oauth_signature="{_pct(sig)}"']
    return "OAuth " + ", ".join(parts)


def _d(x: date) -> str:
    return f"TO_DATE('{x.isoformat()}', 'YYYY-MM-DD')"


def _num(v) -> float:
    try:
        return float(v) if v not in (None, "") else 0.0
    except (TypeError, ValueError):
        return 0.0


class NetSuiteConnector(PostingLedger, SourceConnector):
    def __init__(self, account_id: str, consumer_key: str, consumer_secret: str, token_id: str, token_secret: str,
                 subsidiary_id: Optional[str] = None, accounting_book_id: Optional[str] = None,
                 entity: str = "NetSuite", currency: Optional[str] = None):
        if not all([account_id, consumer_key, consumer_secret, token_id, token_secret]):
            raise NetSuiteError("NetSuite needs the account ID, consumer key and secret, and token ID and secret.")
        self.account_id = account_id.strip()
        self._creds = (consumer_key, consumer_secret, token_id, token_secret)
        self.subsidiary_id = str(subsidiary_id).strip() if subsidiary_id else None
        self.accounting_book_id = str(accounting_book_id).strip() if accounting_book_id else None
        self.entity = entity
        self.currency = currency
        self.url = f"https://{account_host(self.account_id)}/services/rest/query/v1/suiteql"

    # --- SuiteQL ------------------------------------------------------------------
    def query(self, sql: str, limit: Optional[int] = None) -> List[dict]:
        rows: List[dict] = []
        offset = 0
        while True:
            page = min(PAGE, limit - len(rows)) if limit else PAGE
            q = {"limit": str(page), "offset": str(offset)}
            auth = oauth_header("POST", self.url, q, self.account_id, *self._creds)
            resp = requests.post(
                egress.check(self.url, "NetSuite data"), params=q, json={"q": sql}, timeout=TIMEOUT,
                headers={"Authorization": auth, "Prefer": "transient", "Content-Type": "application/json",
                         "Accept": "application/json"},
            )
            if resp.status_code == 401:
                raise NetSuiteError("NetSuite rejected the credentials. Check the token belongs to this account, "
                                    "its role can use REST web services and SuiteAnalytics, and Token-based "
                                    "Authentication is enabled.")
            if resp.status_code >= 400:
                detail = ""
                try:
                    detail = "; ".join(d.get("detail", "") for d in resp.json().get("o:errorDetails", []))
                except ValueError:
                    detail = resp.text[:300]
                raise NetSuiteError(f"NetSuite query failed ({resp.status_code}): {detail or resp.reason}")
            body = resp.json()
            items = body.get("items") or []
            for it in items:
                it.pop("links", None)
            rows.extend(items)
            if not body.get("hasMore") or (limit and len(rows) >= limit):
                return rows
            offset += len(items)
            if offset >= MAX_ROWS:
                raise NetSuiteError(f"The query returned more than {MAX_ROWS:,} rows; close one subsidiary at a time.")

    def _line_filters(self) -> str:
        f = "tal.posting = 'T'"
        if self.accounting_book_id:
            f += f" AND tal.accountingbook = {int(self.accounting_book_id)}"
        if self.subsidiary_id:
            f += (" AND EXISTS (SELECT 1 FROM transactionline tl WHERE tl.transaction = tal.transaction "
                  f"AND tl.id = tal.transactionline AND tl.subsidiary = {int(self.subsidiary_id)})")
        return f

    # --- PostingLedger sources -------------------------------------------------------
    def _fetch_accounts(self) -> List[dict]:
        rows = self.query("SELECT id, acctnumber, accountsearchdisplaynamecopy AS name, "
                          "displaynamewithhierarchy AS fullname, accttype FROM account")
        return [{"id": str(r["id"]), "number": r.get("acctnumber"), "name": r.get("name") or r.get("fullname"),
                 "full_name": r.get("fullname"), "account_type": r.get("accttype")} for r in rows]

    def _fetch_postings(self, start: date, end: date) -> List[dict]:
        rows = self.query(
            "SELECT t.id AS txn_id, t.tranid AS doc_number, t.type AS txn_type, "
            "TO_CHAR(t.trandate, 'YYYY-MM-DD') AS txn_date, TO_CHAR(ap.startdate, 'YYYY-MM') AS period, "
            "BUILTIN.DF(t.entity) AS counterparty, t.memo AS memo, tal.account AS account_id, "
            "tal.debit AS debit, tal.credit AS credit "
            "FROM transactionaccountingline tal "
            "INNER JOIN transaction t ON t.id = tal.transaction "
            "INNER JOIN accountingperiod ap ON ap.id = t.postingperiod "
            f"WHERE {self._line_filters()} AND ap.startdate >= {_d(start)} AND ap.enddate <= {_d(end)} "
            "ORDER BY t.trandate, t.id"
        )
        return [{"account_id": str(r["account_id"]), "txn_date": r.get("txn_date"), "period": r.get("period"),
                 "txn_type": r.get("txn_type"), "txn_id": None if r.get("txn_id") is None else str(r["txn_id"]),
                 "doc_number": r.get("doc_number"), "counterparty": r.get("counterparty"), "memo": r.get("memo"),
                 "debit": _num(r.get("debit")), "credit": _num(r.get("credit"))} for r in rows]

    def _fetch_balances(self, as_of: date) -> Dict[str, float]:
        rows = self.query(
            "SELECT tal.account AS account_id, SUM(NVL(tal.debit, 0)) AS debit, SUM(NVL(tal.credit, 0)) AS credit "
            "FROM transactionaccountingline tal "
            "INNER JOIN transaction t ON t.id = tal.transaction "
            "INNER JOIN accountingperiod ap ON ap.id = t.postingperiod "
            f"WHERE {self._line_filters()} AND ap.enddate <= {_d(as_of)} "
            "GROUP BY tal.account"
        )
        return {str(r["account_id"]): _num(r.get("debit")) - _num(r.get("credit")) for r in rows}

    def derived_checks(self, month: str) -> Dict[str, str]:
        return {"pnl_vs_gl": "NetSuite's P&L and GL detail are both read from its accounting lines, so this "
                             "check can't disagree. The trial balance and cash roll-forward checks are independent."}

    # --- SourceConnector ------------------------------------------------------------------
    def test_connection(self) -> ConnectionResult:
        started = time.perf_counter()
        try:
            rows = self.query("SELECT id FROM account", limit=1)
            return ConnectionResult(
                ok=True, latency_ms=int((time.perf_counter() - started) * 1000),
                message=f"Connected to NetSuite account {self.account_id}" + ("" if rows else " (no accounts visible to this role)") + ".",
                diagnostics={"account_id": self.account_id, "subsidiary_id": self.subsidiary_id, "read_only": True},
            )
        except Exception as e:
            return ConnectionResult(ok=False, message=str(e), latency_ms=int((time.perf_counter() - started) * 1000))

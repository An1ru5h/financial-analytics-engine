"""Xero, read-only, on the standard ledger contract.

OAuth2 (authorization code + refresh token). One DataSource per Xero
organisation ("tenant"). What's read:

- chart of accounts:  GET /Accounts
- balances at a date: GET /Reports/TrialBalance?date=   (YTD debit - YTD credit)
- posting lines:      GET /Journals?offset=             (every journal line, paged)

Xero's account types are mapped onto the ledger contract's types, so the
close and the consolidation run on Xero exactly as on QuickBooks or files.

Tokens rotate on every refresh (Xero issues a new refresh token each time),
so a refresh is saved straight away in its own session -- losing one strands
the connection.
"""
from __future__ import annotations

import base64
import json
import re
import time
from datetime import date, datetime, timedelta, timezone
from typing import Dict, List, Optional
from urllib.parse import urlencode

import requests

from app.connectors.base import ConnectionResult, SourceConnector
from app.connectors.posting_ledger import PostingLedger
from app.core import egress
from app.core.config import settings

AUTHORIZE_URL = "https://login.xero.com/identity/connect/authorize"
TOKEN_URL = "https://identity.xero.com/connect/token"
CONNECTIONS_URL = "https://api.xero.com/connections"
API_BASE = "https://api.xero.com/api.xro/2.0"
DEFAULT_SCOPES = "openid offline_access accounting.settings.read accounting.reports.read accounting.journals.read"
TIMEOUT = 30
REFRESH_MARGIN = 120
JOURNAL_PAGE = 100
MAX_JOURNAL_PAGES = 500  # 50,000 journals; beyond that, ask for exports instead

# Xero account Type -> ledger contract type
TYPE_MAP = {
    "BANK": "Bank", "CURRENT": "Other Current Asset", "PREPAYMENT": "Other Current Asset",
    "INVENTORY": "Other Current Asset", "FIXED": "Fixed Asset", "NONCURRENT": "Other Asset",
    "CURRLIAB": "Other Current Liability", "LIABILITY": "Other Current Liability",
    "TERMLIAB": "Long Term Liability", "PAYGLIABILITY": "Other Current Liability",
    "SUPERANNUATIONLIABILITY": "Other Current Liability", "WAGESPAYABLELIABILITY": "Other Current Liability",
    "EQUITY": "Equity", "REVENUE": "Income", "SALES": "Income", "OTHERINCOME": "Other Income",
    "DIRECTCOSTS": "Cost of Goods Sold", "EXPENSE": "Expense", "OVERHEADS": "Expense", "DEPRECIATN": "Expense",
    "WAGESEXPENSE": "Expense", "SUPERANNUATIONEXPENSE": "Expense",
}
SYSTEM_MAP = {"DEBTORS": "Accounts Receivable", "CREDITORS": "Accounts Payable"}


class XeroError(RuntimeError):
    pass


def _basic() -> str:
    raw = f"{settings.XERO_CLIENT_ID}:{settings.XERO_CLIENT_SECRET}".encode()
    return "Basic " + base64.b64encode(raw).decode()


def build_authorize_url(state: str, redirect_uri: str) -> str:
    return AUTHORIZE_URL + "?" + urlencode({
        "response_type": "code", "client_id": settings.XERO_CLIENT_ID, "redirect_uri": redirect_uri,
        "scope": settings.XERO_SCOPES or DEFAULT_SCOPES, "state": state,
    })


def _token_request(data: dict) -> dict:
    resp = requests.post(egress.check(TOKEN_URL, "Xero sign-in"), data=data, timeout=TIMEOUT,
                         headers={"Authorization": _basic(), "Content-Type": "application/x-www-form-urlencoded"})
    if resp.status_code >= 400:
        raise XeroError(f"Xero token request failed ({resp.status_code}): {resp.text[:200]}")
    return resp.json()


def exchange_code_for_tokens(code: str, redirect_uri: str) -> dict:
    return _token_request({"grant_type": "authorization_code", "code": code, "redirect_uri": redirect_uri})


def list_tenants(access_token: str) -> List[dict]:
    resp = requests.get(egress.check(CONNECTIONS_URL, "Xero data"), timeout=TIMEOUT,
                        headers={"Authorization": f"Bearer {access_token}", "Accept": "application/json"})
    if resp.status_code >= 400:
        raise XeroError(f"Couldn't list Xero organisations ({resp.status_code}).")
    return [t for t in resp.json() if t.get("tenantType", "ORGANISATION") == "ORGANISATION"]


def xero_date(raw: Optional[str]) -> Optional[str]:
    """Xero's '/Date(1696118400000+0000)/' or an ISO string -> 'YYYY-MM-DD'."""
    if not raw:
        return None
    m = re.match(r"/Date\((-?\d+)([+-]\d{4})?\)/", raw)
    if m:
        return datetime.fromtimestamp(int(m.group(1)) / 1000, tz=timezone.utc).date().isoformat()
    return raw[:10]


def _num(v) -> float:
    try:
        return float(str(v).replace(",", "")) if v not in (None, "") else 0.0
    except ValueError:
        return 0.0


def account_type(a: dict) -> Optional[str]:
    return SYSTEM_MAP.get(a.get("SystemAccount") or "") or TYPE_MAP.get((a.get("Type") or "").upper())


def trial_balance_from_report(report: dict, id_for: Dict[str, str]) -> Dict[str, float]:
    """{account id: YTD debit - YTD credit} from a TrialBalance report.
    `id_for` maps Xero AccountIDs to Sidwell account ids (the account code)."""
    out: Dict[str, float] = {}
    header = next((r for r in report.get("Rows", []) if r.get("RowType") == "Header"), None)
    titles = [(c.get("Value") or "").lower() for c in (header or {}).get("Cells", [])]

    def col(name, fallback):
        return titles.index(name) if name in titles else fallback
    ytd_dr, ytd_cr = col("ytd debit", 3), col("ytd credit", 4)

    def walk(rows):
        for r in rows or []:
            if r.get("RowType") == "Section":
                walk(r.get("Rows"))
            elif r.get("RowType") == "Row":
                cells = r.get("Cells", [])
                xid = next((a.get("Value") for a in (cells[0].get("Attributes") or []) if a.get("Id") == "account"), None)
                if not xid or xid not in id_for:
                    continue
                bal = _num(cells[ytd_dr].get("Value") if len(cells) > ytd_dr else 0) - \
                    _num(cells[ytd_cr].get("Value") if len(cells) > ytd_cr else 0)
                out[id_for[xid]] = round(out.get(id_for[xid], 0.0) + bal, 2)
    walk(report.get("Rows"))
    return out


class XeroConnector(PostingLedger, SourceConnector):
    kind = "xero"

    def __init__(self, data_source_id: Optional[int], tenant_id: str, access_token: Optional[str],
                 refresh_token: Optional[str], expires_at: Optional[datetime], entity: str = "Xero",
                 currency: Optional[str] = None, http=None):
        if not tenant_id:
            raise XeroError("This Xero connection has no organisation. Reconnect Xero.")
        self.data_source_id = data_source_id
        self.tenant_id = tenant_id
        self._access_token, self._refresh_token = access_token, refresh_token
        self._expires_at = expires_at or datetime.utcnow()
        self.entity, self.currency = entity, currency
        self._http = http or requests.request
        self._xero_accounts: Optional[List[dict]] = None

    # --- tokens --------------------------------------------------------------
    def _ensure_token(self) -> None:
        if self._access_token and datetime.utcnow() < self._expires_at - timedelta(seconds=REFRESH_MARGIN):
            return
        if not self._refresh_token:
            raise XeroError("This Xero connection has expired. Reconnect Xero.")
        t = _token_request({"grant_type": "refresh_token", "refresh_token": self._refresh_token})
        self._access_token, self._refresh_token = t["access_token"], t.get("refresh_token", self._refresh_token)
        self._expires_at = datetime.utcnow() + timedelta(seconds=int(t.get("expires_in", 1800)))
        self._persist_tokens()

    def _persist_tokens(self) -> None:
        if self.data_source_id is None:
            return
        from app.core.crypto import encrypt
        from app.db import models
        from app.db.session import SessionLocal
        with SessionLocal() as db:
            src = db.get(models.DataSource, self.data_source_id)
            if src is not None:
                src.secret_ciphertext = encrypt(json.dumps(tokens_json(self._access_token, self._refresh_token,
                                                                       self._expires_at)))
                db.commit()

    # --- HTTP -------------------------------------------------------------------
    def _get(self, path: str, params: Optional[dict] = None) -> dict:
        self._ensure_token()
        url = egress.check(f"{API_BASE}/{path}", "Xero data")
        for attempt in range(3):
            resp = self._http("GET", url, params=params, timeout=TIMEOUT, headers={
                "Authorization": f"Bearer {self._access_token}", "xero-tenant-id": self.tenant_id,
                "Accept": "application/json"})
            if resp.status_code == 429 and attempt < 2:  # Xero allows 60 calls a minute per organisation
                time.sleep(min(int(resp.headers.get("Retry-After", "5")), 60))
                continue
            if resp.status_code >= 400:
                raise XeroError(f"Xero {path.split('?')[0]} failed ({resp.status_code}): {resp.text[:200]}")
            return resp.json()
        raise XeroError("Xero kept rate-limiting the request. Try again in a minute.")

    # --- the three things a posting ledger needs ----------------------------------------
    def _accounts_raw(self) -> List[dict]:
        if self._xero_accounts is None:
            self._xero_accounts = self._get("Accounts").get("Accounts", [])
        return self._xero_accounts

    @staticmethod
    def _sid(a: dict) -> str:
        return a.get("Code") or a["AccountID"]

    def _fetch_accounts(self) -> List[dict]:
        return [{"id": self._sid(a), "name": a.get("Name"), "number": a.get("Code"),
                 "account_type": account_type(a), "full_name": a.get("Name")}
                for a in self._accounts_raw() if a.get("Status", "ACTIVE") != "DELETED"]

    def _fetch_balances(self, as_of: date) -> Dict[str, float]:
        id_for = {a["AccountID"]: self._sid(a) for a in self._accounts_raw()}
        reports = self._get("Reports/TrialBalance", {"date": as_of.isoformat()}).get("Reports", [])
        return trial_balance_from_report(reports[0], id_for) if reports else {}

    def _fetch_postings(self, start: date, end: date) -> List[dict]:
        id_for = {a["AccountID"]: self._sid(a) for a in self._accounts_raw()}
        out, offset = [], 0
        s, e = start.isoformat(), end.isoformat()
        for _ in range(MAX_JOURNAL_PAGES):
            page = self._get("Journals", {"offset": offset}).get("Journals", [])
            if not page:
                return out
            for j in page:
                d = xero_date(j.get("JournalDate"))
                if not d or not (s <= d <= e):
                    continue
                for ln in j.get("JournalLines", []):
                    amt = _num(ln.get("NetAmount"))
                    out.append({"account_id": id_for.get(ln.get("AccountID")) or ln.get("AccountCode"),
                                "txn_date": d, "txn_type": j.get("SourceType"),
                                "txn_id": str(j.get("JournalNumber")), "doc_number": j.get("Reference"),
                                "counterparty": None, "memo": ln.get("Description"),
                                "debit": amt if amt > 0 else 0.0, "credit": -amt if amt < 0 else 0.0})
            offset = max(int(j.get("JournalNumber", 0)) for j in page)
            if len(page) < JOURNAL_PAGE:
                return out
        raise XeroError("This Xero organisation has more journals than Sidwell reads in one go. "
                        "Upload a GL export for the month instead.")

    # --- SourceConnector ----------------------------------------------------------------
    def test_connection(self) -> ConnectionResult:
        started = time.perf_counter()
        try:
            org = (self._get("Organisation").get("Organisations") or [{}])[0]
            self.entity = org.get("Name") or self.entity
            self.currency = org.get("BaseCurrency") or self.currency
            return ConnectionResult(ok=True, message=f"Connected to Xero organisation '{self.entity}'.",
                                    latency_ms=int((time.perf_counter() - started) * 1000),
                                    diagnostics={"tenant_id": self.tenant_id, "currency": self.currency,
                                                 "read_only": True})
        except Exception as exc:
            return ConnectionResult(ok=False, message=str(exc), latency_ms=int((time.perf_counter() - started) * 1000))


def tokens_json(access_token: str, refresh_token: Optional[str], expires_at: datetime) -> dict:
    return {"access_token": access_token, "refresh_token": refresh_token,
            "access_token_expires_at": expires_at.isoformat()}

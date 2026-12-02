"""Microsoft Dynamics 365 Business Central (online), read-only, over API v2.0.

The customer registers an app in Microsoft Entra ID with the Business Central
API.ReadWrite.All application permission (Business Central has no read-only
application scope), grants admin consent, and in Business Central adds the
app on the "Microsoft Entra Applications" page with the D365 READ permission
set. Sidwell then signs in with the client-credentials flow; the client
secret is stored encrypted. Sidwell only ever issues GET requests.

What is read:
- accounts: the chart of accounts (posting accounts only),
- generalLedgerEntries: posted entries for a date range, and to a date for balances.

NOT YET VERIFIED AGAINST A LIVE BUSINESS CENTRAL TENANT. Entity and field
names follow Microsoft's published v2.0 API; confirm on a sandbox first.
"""
from __future__ import annotations

import time
from datetime import date
from typing import Dict, List, Optional

import requests

from app.connectors.base import ConnectionResult, SourceConnector
from app.connectors.erp_common import ErpError, balances_with_retained_earnings, fy_start, num, resolve_type
from app.connectors.posting_ledger import PostingLedger
from app.core import egress

API_HOST = "https://api.businesscentral.dynamics.com"
SCOPE = "https://api.businesscentral.dynamics.com/.default"
MAX_ROWS = 200_000
TIMEOUT = 60


class BusinessCentralConnector(PostingLedger, SourceConnector):
    def __init__(self, tenant_id: str, client_id: str, client_secret: str, environment: str, company_id: str,
                 fiscal_year_start_month: int = 1, entity: str = "Business Central", currency: Optional[str] = None):
        if not all([tenant_id, client_id, client_secret, environment, company_id]):
            raise ErpError("Business Central needs the tenant ID, client ID and secret, environment and company ID.")
        self.tenant_id = tenant_id.strip()
        self._client = (client_id.strip(), client_secret)
        self.environment = environment.strip()
        self.company_id = company_id.strip()
        self.fy_start_month = int(fiscal_year_start_month or 1)
        self.entity = entity
        self.currency = currency
        self.base = (f"{API_HOST}/v2.0/{self.tenant_id}/{self.environment}/api/v2.0/"
                     f"companies({self.company_id})")
        self._token: Optional[str] = None
        self._token_expires = 0.0

    # --- transport ----------------------------------------------------------------
    def _access_token(self) -> str:
        if self._token and time.time() < self._token_expires - 60:
            return self._token
        url = f"https://login.microsoftonline.com/{self.tenant_id}/oauth2/v2.0/token"
        resp = requests.post(egress.check(url, "Microsoft sign-in"), timeout=TIMEOUT, data={
            "grant_type": "client_credentials", "client_id": self._client[0],
            "client_secret": self._client[1], "scope": SCOPE})
        if resp.status_code >= 400:
            try:
                detail = resp.json().get("error_description", "").split("\r\n")[0]
            except ValueError:
                detail = ""
            raise ErpError("Microsoft rejected the app credentials. Check the tenant ID, client ID and secret"
                           + (f" ({detail[:200]})" if detail else "") + ".")
        body = resp.json()
        self._token = body["access_token"]
        self._token_expires = time.time() + int(body.get("expires_in") or 3600)
        return self._token

    def get_all(self, path: str, params: Optional[dict] = None, one_page: bool = False) -> List[dict]:
        url: Optional[str] = f"{self.base}/{path}"
        rows: List[dict] = []
        while url:
            resp = requests.get(egress.check(url, "Business Central data"), params=params, timeout=TIMEOUT,
                                headers={"Authorization": f"Bearer {self._access_token()}",
                                         "Accept": "application/json"})
            params = None  # the next link carries the query
            if resp.status_code in (401, 403):
                raise ErpError("Business Central refused access. Check the app is added on the Microsoft Entra "
                               "Applications page with the D365 READ permission set, and the environment and "
                               "company ID are right.")
            if resp.status_code == 404:
                raise ErpError("Business Central couldn't find that environment or company.")
            if resp.status_code >= 400:
                try:
                    detail = resp.json().get("error", {}).get("message", "")
                except ValueError:
                    detail = resp.text[:300]
                raise ErpError(f"Business Central request failed ({resp.status_code}): {detail or resp.reason}")
            body = resp.json()
            rows.extend(body.get("value") or [])
            if len(rows) > MAX_ROWS:
                raise ErpError(f"The query returned more than {MAX_ROWS:,} rows; use a shorter period.")
            url = None if one_page else body.get("@odata.nextLink")
            if url and not url.startswith(API_HOST + "/"):
                raise ErpError("Business Central sent a next-page link to a different server; stopped.")
        return rows

    # --- PostingLedger sources ------------------------------------------------------
    def _fetch_accounts(self) -> List[dict]:
        rows = self.get_all("accounts", {"$select": "number,displayName,category,subCategory,accountType",
                                         "$filter": "accountType eq 'Posting'"})
        return [{"id": r["number"], "number": r["number"], "name": r.get("displayName"),
                 "full_name": r.get("displayName"),
                 "account_type": resolve_type([r.get("subCategory"), r.get("category")], r["number"],
                                              r.get("displayName"))} for r in rows]

    _SELECT = "entryNumber,postingDate,documentNumber,documentType,accountNumber,description,debitAmount,creditAmount"

    def _entries(self, flt: str) -> List[dict]:
        rows = self.get_all("generalLedgerEntries", {"$select": self._SELECT, "$filter": flt})
        return [{"account_id": r.get("accountNumber"), "txn_date": (r.get("postingDate") or "")[:10],
                 "txn_id": r.get("documentNumber") or str(r.get("entryNumber")),
                 "doc_number": r.get("documentNumber") or None, "txn_type": r.get("documentType") or "Journal",
                 "counterparty": None, "memo": r.get("description") or None,
                 "debit": num(r.get("debitAmount")), "credit": num(r.get("creditAmount"))} for r in rows]

    def _fetch_postings(self, start: date, end: date) -> List[dict]:
        lines = self._entries(f"postingDate ge {start.isoformat()} and postingDate le {end.isoformat()}")
        for ln in lines:
            ln["period"] = ln["txn_date"][:7]
        return lines

    def _fetch_balances(self, as_of: date) -> Dict[str, float]:
        lines = self._entries(f"postingDate le {as_of.isoformat()}")
        return balances_with_retained_earnings(lines, as_of, fy_start(as_of, self.fy_start_month), self._by_id())

    # --- SourceConnector ----------------------------------------------------------------
    def test_connection(self) -> ConnectionResult:
        started = time.perf_counter()
        try:
            self.get_all("accounts", {"$top": "1", "$select": "number"}, one_page=True)
            return ConnectionResult(ok=True, latency_ms=int((time.perf_counter() - started) * 1000),
                                    message=f"Connected to Business Central ({self.environment}).",
                                    diagnostics={"environment": self.environment, "company_id": self.company_id,
                                                 "read_only": True})
        except Exception as e:
            return ConnectionResult(ok=False, message=str(e), latency_ms=int((time.perf_counter() - started) * 1000))

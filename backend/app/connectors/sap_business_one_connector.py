"""SAP Business One, read-only, over the Service Layer (OData REST).

The customer gives Sidwell the Service Layer address (for example
https://b1.example.com:50000/b1s/v1), the company database, and a B1 user
with read-only authorisations for the chart of accounts and journal entries.
The password is stored encrypted. The Service Layer must present a valid TLS
certificate; Sidwell does not skip certificate checks.

What is read:
- ChartOfAccounts: active (postable) accounts, with their current balance,
- JournalEntries: posted entries and their lines for a date range.

Balances at a past date are the account's current balance less everything
posted after that date, so only recent entries are read rather than the
whole history. B1's year-end closing posts real journal entries, so no
retained-earnings adjustment is made here.

NOT YET VERIFIED AGAINST A LIVE BUSINESS ONE COMPANY. Entity and field names
follow SAP's Service Layer reference; confirm on a test company first.
"""
from __future__ import annotations

import time
from datetime import date, timedelta
from typing import Dict, List, Optional
from urllib.parse import urljoin

import requests

from app.connectors.base import ConnectionResult, SourceConnector
from app.connectors.erp_common import ErpError, customer_server_url, num, resolve_type
from app.connectors.posting_ledger import PostingLedger, type_from_name
from app.core import egress

MAX_ROWS = 200_000
TIMEOUT = 60
_INCOME = ("Income", "Other Income")
_EXPENSE = ("Expense", "Cost of Goods Sold", "Other Expense")


class SapBusinessOneConnector(PostingLedger, SourceConnector):
    def __init__(self, service_layer_url: str, company_db: str, username: str, password: str,
                 entity: str = "SAP Business One", currency: Optional[str] = None):
        if not all([service_layer_url, company_db, username, password]):
            raise ErpError("SAP Business One needs the Service Layer address, company database, user and password.")
        self.base = customer_server_url(service_layer_url, "Service Layer")
        self.company_db = company_db.strip()
        self._creds = (username.strip(), password)
        self.entity = entity
        self.currency = currency
        self._http: Optional[requests.Session] = None

    # --- transport ----------------------------------------------------------------
    def _session(self) -> requests.Session:
        if self._http is None:
            s = requests.Session()
            url = egress.check(f"{self.base}/Login", "SAP Business One sign-in")
            resp = s.post(url, timeout=TIMEOUT, json={"CompanyDB": self.company_db, "UserName": self._creds[0],
                                                       "Password": self._creds[1]})
            if resp.status_code >= 400:
                raise ErpError("SAP Business One rejected the sign-in. Check the company database, user and password.")
            self._http = s
        return self._http

    def get_all(self, path: str, params: Optional[dict] = None, one_page: bool = False) -> List[dict]:
        url: Optional[str] = f"{self.base}/{path}"
        rows: List[dict] = []
        while url:
            resp = self._session().get(egress.check(url, "SAP Business One data"), params=params, timeout=TIMEOUT,
                                       headers={"Prefer": "odata.maxpagesize=500", "Accept": "application/json"})
            params = None
            if resp.status_code == 401:
                raise ErpError("SAP Business One ended the session or refused access for this user.")
            if resp.status_code >= 400:
                try:
                    err = resp.json().get("error", {}).get("message", {})
                    detail = err.get("value", "") if isinstance(err, dict) else str(err)
                except ValueError:
                    detail = resp.text[:300]
                raise ErpError(f"SAP Business One request failed ({resp.status_code}): {detail or resp.reason}")
            body = resp.json()
            rows.extend(body.get("value") or [])
            if len(rows) > MAX_ROWS:
                raise ErpError(f"The query returned more than {MAX_ROWS:,} rows; use a shorter period.")
            nxt = None if one_page else (body.get("odata.nextLink") or body.get("@odata.nextLink"))
            url = urljoin(self.base + "/", nxt) if nxt else None
            if url and not url.startswith(self.base + "/"):
                raise ErpError("SAP Business One sent a next-page link to a different server; stopped.")
        return rows

    # --- PostingLedger sources ------------------------------------------------------
    def _chart(self) -> List[dict]:
        if getattr(self, "_chart_cache", None) is None:
            self._chart_cache = self.get_all("ChartOfAccounts", {
                "$select": "Code,Name,FormatCode,AccountType,Balance", "$filter": "ActiveAccount eq 'tYES'"})
        return self._chart_cache

    def _fetch_accounts(self) -> List[dict]:
        out = []
        for r in self._chart():
            name, number = r.get("Name"), r.get("FormatCode") or r.get("Code")
            guess = type_from_name(name)
            kind = r.get("AccountType")
            if kind == "at_Revenues":
                atype = guess if guess in _INCOME else "Income"
            elif kind == "at_Expenses":
                atype = guess if guess in _EXPENSE else "Expense"
            else:
                atype = resolve_type([], number, name)
            out.append({"id": r["Code"], "number": number, "name": name, "full_name": name, "account_type": atype})
        return out

    def _lines(self, flt: str) -> List[dict]:
        out = []
        for je in self.get_all("JournalEntries", {"$filter": flt}):
            d = (je.get("ReferenceDate") or "")[:10]
            for ln in je.get("JournalEntryLines") or []:
                acct, short = ln.get("AccountCode"), ln.get("ShortName")
                out.append({"account_id": acct, "txn_date": d, "period": d[:7],
                            "txn_id": str(je.get("JdtNum")), "doc_number": je.get("Reference") or None,
                            "txn_type": je.get("TransactionCode") or "Journal",
                            "counterparty": short if short and short != acct else None,
                            "memo": ln.get("LineMemo") or je.get("Memo") or None,
                            "debit": num(ln.get("Debit")), "credit": num(ln.get("Credit"))})
        return out

    def _fetch_postings(self, start: date, end: date) -> List[dict]:
        return self._lines(f"ReferenceDate ge '{start.isoformat()}' and ReferenceDate le '{end.isoformat()}'")

    def _fetch_balances(self, as_of: date) -> Dict[str, float]:
        out = {r["Code"]: num(r.get("Balance")) for r in self._chart()}
        after = (as_of + timedelta(days=1)).isoformat()
        for ln in self._lines(f"ReferenceDate ge '{after}'"):
            out[ln["account_id"]] = out.get(ln["account_id"], 0.0) - (ln["debit"] - ln["credit"])
        return {k: round(v, 2) for k, v in out.items()}

    # --- SourceConnector ----------------------------------------------------------------
    def test_connection(self) -> ConnectionResult:
        started = time.perf_counter()
        try:
            self.get_all("ChartOfAccounts", {"$top": "1", "$select": "Code"}, one_page=True)
            return ConnectionResult(ok=True, latency_ms=int((time.perf_counter() - started) * 1000),
                                    message=f"Connected to SAP Business One company {self.company_db}.",
                                    diagnostics={"company_db": self.company_db, "read_only": True})
        except Exception as e:
            return ConnectionResult(ok=False, message=str(e), latency_ms=int((time.perf_counter() - started) * 1000))

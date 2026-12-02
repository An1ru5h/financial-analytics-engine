"""SAP S/4HANA (Cloud or on-premise with an API gateway), read-only, over OData V2.

The customer's SAP basis team sets up a communication user (Cloud) or a
technical user (on-premise) that can read two released APIs:
- API_GLACCOUNTINCHARTOFACCOUNTS_SRV: GL accounts and their names,
- API_JOURNALENTRYITEMBASIC_SRV: journal entry line items (the universal journal).
Sidwell signs in with basic authentication over HTTPS; the password is stored
encrypted. One connection closes one company code on one ledger (0L by default).

Balances come from the current fiscal year's line items up to the date,
including the period-000 balance carryforward S/4HANA writes at year end, so
balance-sheet accounts open at last year's closing balance and P&L accounts
start the year at zero -- as SAP's own trial balance shows them. The fiscal
year is labelled by the calendar year it starts in; set the start month for
a non-calendar fiscal year.

NOT YET VERIFIED AGAINST A LIVE S/4HANA SYSTEM. Service, entity and field names
follow SAP's API Business Hub; confirm on a sandbox tenant first.
"""
from __future__ import annotations

import re
import time
from datetime import date, datetime, timezone
from typing import Dict, List, Optional

import requests

from app.connectors.base import ConnectionResult, SourceConnector
from app.connectors.erp_common import ErpError, customer_server_url, fy_start, num, resolve_type
from app.connectors.posting_ledger import TYPE_CLASS, PostingLedger, type_from_name
from app.core import egress

GL_SERVICE = "/sap/opu/odata/sap/API_GLACCOUNTINCHARTOFACCOUNTS_SRV"
JE_SERVICE = "/sap/opu/odata/sap/API_JOURNALENTRYITEMBASIC_SRV"
PAGE = 5000
MAX_ROWS = 500_000
TIMEOUT = 90
_SAFE = re.compile(r"^[A-Za-z0-9_]{1,10}$")


def _odata_date(d: date) -> str:
    return f"datetime'{d.isoformat()}T00:00:00'"


def _iso(raw: Optional[str]) -> Optional[str]:
    """'/Date(1759276800000)/' -> '2025-10-01'."""
    m = re.search(r"/Date\((-?\d+)", raw or "")
    if not m:
        return (raw or "")[:10] or None
    return datetime.fromtimestamp(int(m.group(1)) / 1000, tz=timezone.utc).date().isoformat()


class SapS4HanaConnector(PostingLedger, SourceConnector):
    def __init__(self, host_url: str, username: str, password: str, company_code: str,
                 chart_of_accounts: str = "YCOA", ledger: str = "0L", language: str = "EN",
                 fiscal_year_start_month: int = 1, entity: str = "SAP S/4HANA", currency: Optional[str] = None):
        if not all([host_url, username, password, company_code]):
            raise ErpError("SAP S/4HANA needs the API host, user, password and company code.")
        for label, v in (("company code", company_code), ("chart of accounts", chart_of_accounts),
                         ("ledger", ledger), ("language", language)):
            if not _SAFE.match(v or ""):
                raise ErpError(f"The {label} should be letters and numbers only.")
        self.base = customer_server_url(host_url, "S/4HANA API")
        self._auth = (username.strip(), password)
        self.company_code, self.coa, self.ledger, self.language = company_code, chart_of_accounts, ledger, language
        self.fy_start_month = int(fiscal_year_start_month or 1)
        self.entity = entity
        self.currency = currency

    # --- transport ----------------------------------------------------------------
    def get_all(self, path: str, params: dict, one_page: bool = False) -> List[dict]:
        url = egress.check(f"{self.base}{path}", "SAP S/4HANA data")
        rows: List[dict] = []
        skip = 0
        while True:
            q = {**params, "$format": "json", "$top": str(1 if one_page else PAGE), "$skip": str(skip)}
            resp = requests.get(url, params=q, auth=self._auth, timeout=TIMEOUT, headers={"Accept": "application/json"})
            if resp.status_code in (401, 403):
                raise ErpError("SAP S/4HANA refused the user. Check the user and password, and that its "
                               "communication arrangement covers the GL account and journal entry item APIs.")
            if resp.status_code >= 400:
                try:
                    detail = resp.json().get("error", {}).get("message", {}).get("value", "")
                except (ValueError, AttributeError):
                    detail = resp.text[:300]
                raise ErpError(f"SAP S/4HANA request failed ({resp.status_code}): {detail or resp.reason}")
            page = (resp.json().get("d") or {}).get("results") or []
            rows.extend(page)
            if one_page or len(page) < PAGE:
                return rows
            skip += len(page)
            if skip >= MAX_ROWS:
                raise ErpError(f"The query returned more than {MAX_ROWS:,} rows; use a shorter period.")

    # --- PostingLedger sources ------------------------------------------------------
    def _fetch_accounts(self) -> List[dict]:
        coa = f"ChartOfAccounts eq '{self.coa}'"
        accts = self.get_all(f"{GL_SERVICE}/A_GLAccountInChartOfAccounts",
                             {"$filter": coa, "$select": "GLAccount,IsBalanceSheetAccount"})
        names = {r["GLAccount"]: r.get("GLAccountLongName") or r.get("GLAccountName")
                 for r in self.get_all(f"{GL_SERVICE}/A_GLAccountText", {
                     "$filter": f"{coa} and Language eq '{self.language}'",
                     "$select": "GLAccount,GLAccountName,GLAccountLongName"})}
        out = []
        for r in accts:
            gl = r["GLAccount"]
            name = names.get(gl) or gl
            number = gl.lstrip("0") or gl
            if r.get("IsBalanceSheetAccount"):
                guess = resolve_type([], number, name)
                atype = guess if TYPE_CLASS.get(guess) in ("asset", "liability", "equity") else "Other Current Asset"
            else:
                guess = type_from_name(name)
                atype = guess if TYPE_CLASS.get(guess) in ("income", "cogs", "expense") else "Expense"
            out.append({"id": gl, "number": number, "name": name, "full_name": name, "account_type": atype})
        return out

    _SELECT = ("AccountingDocument,FiscalYear,LedgerGLLineItem,GLAccount,PostingDate,AccountingDocumentType,"
               "DebitCreditCode,AmountInCompanyCodeCurrency,DocumentItemText,Supplier,Customer")

    def _items(self, extra: str) -> List[dict]:
        flt = f"CompanyCode eq '{self.company_code}' and Ledger eq '{self.ledger}' and {extra}"
        out = []
        for r in self.get_all(f"{JE_SERVICE}/A_JournalEntryItemBasic", {
                "$filter": flt, "$select": self._SELECT, "$orderby": "AccountingDocument,LedgerGLLineItem"}):
            amt = abs(num(r.get("AmountInCompanyCodeCurrency")))
            debit = r.get("DebitCreditCode") == "S"
            d = _iso(r.get("PostingDate")) or ""
            out.append({"account_id": r.get("GLAccount"), "txn_date": d, "period": d[:7],
                        "txn_id": f"{r.get('FiscalYear')}-{r.get('AccountingDocument')}",
                        "doc_number": r.get("AccountingDocument"), "txn_type": r.get("AccountingDocumentType") or "Journal",
                        "counterparty": r.get("Supplier") or r.get("Customer") or None,
                        "memo": r.get("DocumentItemText") or None,
                        "debit": amt if debit else 0.0, "credit": 0.0 if debit else amt})
        return out

    def _fetch_postings(self, start: date, end: date) -> List[dict]:
        return self._items(f"PostingDate ge {_odata_date(start)} and PostingDate le {_odata_date(end)} "
                           "and FiscalPeriod ne '000'")

    def _fetch_balances(self, as_of: date) -> Dict[str, float]:
        fy = fy_start(as_of, self.fy_start_month).year
        out: Dict[str, float] = {}
        for ln in self._items(f"FiscalYear eq '{fy}' and (PostingDate le {_odata_date(as_of)} "
                              "or FiscalPeriod eq '000')"):
            out[ln["account_id"]] = out.get(ln["account_id"], 0.0) + ln["debit"] - ln["credit"]
        return {k: round(v, 2) for k, v in out.items()}

    # --- SourceConnector ----------------------------------------------------------------
    def test_connection(self) -> ConnectionResult:
        started = time.perf_counter()
        try:
            self.get_all(f"{GL_SERVICE}/A_GLAccountInChartOfAccounts",
                         {"$filter": f"ChartOfAccounts eq '{self.coa}'", "$select": "GLAccount"}, one_page=True)
            self.get_all(f"{JE_SERVICE}/A_JournalEntryItemBasic",
                         {"$filter": f"CompanyCode eq '{self.company_code}'", "$select": "AccountingDocument"},
                         one_page=True)
            return ConnectionResult(ok=True, latency_ms=int((time.perf_counter() - started) * 1000),
                                    message=f"Connected to SAP S/4HANA company code {self.company_code} "
                                            f"(ledger {self.ledger}).",
                                    diagnostics={"company_code": self.company_code, "ledger": self.ledger,
                                                 "read_only": True})
        except Exception as e:
            return ConnectionResult(ok=False, message=str(e), latency_ms=int((time.perf_counter() - started) * 1000))

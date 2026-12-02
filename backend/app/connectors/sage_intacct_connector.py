"""Sage Intacct, read-only, over the XML Web Services API.

The customer's Intacct administrator subscribes the company to Web Services,
authorises Sidwell's sender ID, and creates a Web Services user with read-only
General Ledger permissions. Sidwell stores the sender password and user
password encrypted. For a multi-entity company, an entity ID scopes every read
to that entity.

What is read (readByQuery, paged with readMore):
- GLACCOUNT: the chart of accounts,
- GLDETAIL: posted GL lines for a date range, and to a date for balances.

NOT YET VERIFIED AGAINST A LIVE INTACCT COMPANY. Object and field names follow
Intacct's published API; confirm them on a sandbox before a pilot relies on it.
"""
from __future__ import annotations

import time
import uuid
import xml.etree.ElementTree as ET
from datetime import date, datetime
from typing import Dict, List, Optional
from xml.sax.saxutils import escape

import requests

from app.connectors.base import ConnectionResult, SourceConnector
from app.connectors.erp_common import ErpError, balances_with_retained_earnings, fy_start, num, resolve_type
from app.connectors.posting_ledger import PostingLedger
from app.core import egress

ENDPOINT = "https://api.intacct.com/ia/xml/xmlgw.phtml"
PAGE = 1000
MAX_ROWS = 200_000
TIMEOUT = 90


def _us(d: date) -> str:
    return d.strftime("%m/%d/%Y")


def _iso(raw: Optional[str]) -> Optional[str]:
    if not raw:
        return None
    try:
        return datetime.strptime(raw.strip(), "%m/%d/%Y").date().isoformat()
    except ValueError:
        return raw[:10]


class SageIntacctConnector(PostingLedger, SourceConnector):
    def __init__(self, sender_id: str, sender_password: str, company_id: str, user_id: str, user_password: str,
                 entity_id: Optional[str] = None, fiscal_year_start_month: int = 1,
                 entity: str = "Sage Intacct", currency: Optional[str] = None):
        if not all([sender_id, sender_password, company_id, user_id, user_password]):
            raise ErpError("Sage Intacct needs the sender ID and password, company ID, and user ID and password.")
        self._sender = (sender_id.strip(), sender_password)
        self._login = (user_id.strip(), company_id.strip(), user_password)
        self.company_id = company_id.strip()
        self.entity_id = (entity_id or "").strip() or None
        self.fy_start_month = int(fiscal_year_start_month or 1)
        self.entity = entity
        self.currency = currency

    # --- transport ----------------------------------------------------------------
    def _call(self, function_xml: str) -> ET.Element:
        user, company, password = self._login
        location = f"<locationid>{escape(self.entity_id)}</locationid>" if self.entity_id else ""
        body = (
            '<?xml version="1.0" encoding="UTF-8"?><request><control>'
            f"<senderid>{escape(self._sender[0])}</senderid><password>{escape(self._sender[1])}</password>"
            f"<controlid>{uuid.uuid4().hex}</controlid><uniqueid>false</uniqueid><dtdversion>3.0</dtdversion>"
            "<includewhitespace>false</includewhitespace></control><operation><authentication><login>"
            f"<userid>{escape(user)}</userid><companyid>{escape(company)}</companyid>"
            f"<password>{escape(password)}</password>{location}</login></authentication>"
            f'<content><function controlid="f1">{function_xml}</function></content></operation></request>'
        )
        resp = requests.post(egress.check(ENDPOINT, "Sage Intacct data"), data=body.encode("utf-8"),
                             headers={"Content-Type": "application/xml"}, timeout=TIMEOUT)
        if resp.status_code >= 400:
            raise ErpError(f"Sage Intacct returned HTTP {resp.status_code}.")
        try:
            root = ET.fromstring(resp.content)
        except ET.ParseError:
            raise ErpError("Sage Intacct sent a response Sidwell couldn't read.")
        for path, what in (("control", "sender"), ("operation/authentication", "login"), ("operation/result", "query")):
            node = root.find(path)
            if node is not None and (node.findtext("status") or "").lower() == "failure":
                raise ErpError(self._error_text(root, what))
        result = root.find("operation/result")
        if result is None:
            raise ErpError(self._error_text(root, "query"))
        return result

    @staticmethod
    def _error_text(root: ET.Element, what: str) -> str:
        msgs = [e.findtext("description2") or e.findtext("description") or "" for e in root.iter("error")]
        detail = "; ".join(m.strip() for m in msgs if m and m.strip()) or "no detail given"
        if what in ("sender", "login"):
            return (f"Sage Intacct rejected the {what} credentials ({detail}). Check the sender ID is authorised "
                    "for this company and the Web Services user and password are right.")
        return f"Sage Intacct query failed: {detail}"

    def read_by_query(self, obj: str, fields: str, query: str = "") -> List[dict]:
        result = self._call(f"<readByQuery><object>{obj}</object><fields>{fields}</fields>"
                            f"<query>{escape(query)}</query><pagesize>{PAGE}</pagesize></readByQuery>")
        rows: List[dict] = []
        while True:
            data = result.find("data")
            if data is None:
                return rows
            rows.extend({c.tag.upper(): (c.text or "") for c in rec} for rec in data)
            remaining = int(data.get("numremaining") or 0)
            if remaining <= 0 or not data.get("resultId"):
                return rows
            if len(rows) >= MAX_ROWS:
                raise ErpError(f"The query returned more than {MAX_ROWS:,} rows; close one entity at a time.")
            result = self._call(f"<readMore><resultId>{escape(data.get('resultId'))}</resultId></readMore>")

    # --- PostingLedger sources ------------------------------------------------------
    def _fetch_accounts(self) -> List[dict]:
        rows = self.read_by_query("GLACCOUNT", "ACCOUNTNO,TITLE,ACCOUNTTYPE,NORMALBALANCE,CATEGORY")
        out = []
        for r in rows:
            fallback = None
            if (r.get("ACCOUNTTYPE") or "").lower() == "incomestatement":
                fallback = "Income" if (r.get("NORMALBALANCE") or "").lower() == "credit" else "Expense"
            atype = resolve_type([r.get("CATEGORY")], r.get("ACCOUNTNO"), r.get("TITLE")) or fallback
            out.append({"id": r["ACCOUNTNO"], "number": r["ACCOUNTNO"], "name": r.get("TITLE"),
                        "full_name": r.get("TITLE"), "account_type": atype})
        return out

    _LINE_FIELDS = "RECORDNO,BATCHNO,ENTRY_DATE,ACCOUNTNO,TR_TYPE,AMOUNT,DESCRIPTION,DOCUMENT,VENDORNAME,CUSTOMERNAME"

    def _lines(self, query: str) -> List[dict]:
        out = []
        for r in self.read_by_query("GLDETAIL", self._LINE_FIELDS, query):
            amt = abs(num(r.get("AMOUNT")))
            debit = (r.get("TR_TYPE") or "").strip() == "1"
            out.append({"account_id": r.get("ACCOUNTNO"), "txn_date": _iso(r.get("ENTRY_DATE")),
                        "txn_id": r.get("BATCHNO") or r.get("RECORDNO"), "doc_number": r.get("DOCUMENT") or None,
                        "counterparty": r.get("VENDORNAME") or r.get("CUSTOMERNAME") or None,
                        "memo": r.get("DESCRIPTION") or None, "txn_type": "Journal",
                        "debit": amt if debit else 0.0, "credit": 0.0 if debit else amt})
        return out

    def _fetch_postings(self, start: date, end: date) -> List[dict]:
        lines = self._lines(f"ENTRY_DATE >= '{_us(start)}' AND ENTRY_DATE <= '{_us(end)}'")
        for ln in lines:
            ln["period"] = (ln["txn_date"] or "")[:7]
        return lines

    def _fetch_balances(self, as_of: date) -> Dict[str, float]:
        lines = self._lines(f"ENTRY_DATE <= '{_us(as_of)}'")
        return balances_with_retained_earnings(lines, as_of, fy_start(as_of, self.fy_start_month), self._by_id())

    # --- SourceConnector ----------------------------------------------------------------
    def test_connection(self) -> ConnectionResult:
        started = time.perf_counter()
        try:
            self._call("<readByQuery><object>GLACCOUNT</object><fields>ACCOUNTNO</fields><query></query>"
                       "<pagesize>1</pagesize></readByQuery>")
            where = f" (entity {self.entity_id})" if self.entity_id else ""
            return ConnectionResult(ok=True, latency_ms=int((time.perf_counter() - started) * 1000),
                                    message=f"Connected to Sage Intacct company {self.company_id}{where}.",
                                    diagnostics={"company_id": self.company_id, "entity_id": self.entity_id,
                                                 "read_only": True})
        except Exception as e:
            return ConnectionResult(ok=False, message=str(e), latency_ms=int((time.perf_counter() - started) * 1000))

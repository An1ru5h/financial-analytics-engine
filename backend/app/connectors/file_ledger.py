"""A ledger made of the customer's own exports (DataSource.kind "ledger_file").

Trial balances (one per month end) and GL detail (stored per month) live in
the ledger_files table; app/close/ledger_files.py reads the uploads. This
connector serves them through the standard ledger contract, so the close runs
on any ERP's exports exactly as it does on QuickBooks.

Balances at a month end come from that month's trial balance when it was
uploaded. When it wasn't, they're worked out from the nearest trial balance
and the GL lines in between, and the close is told which checks that turns
into tautologies (see derived_checks).
"""
from __future__ import annotations

import time
from datetime import date, timedelta
from typing import Dict, List, Optional

from app.close.ledger_files import _split_number, apply_chart
from app.connectors.base import ConnectionResult, SourceConnector
from app.connectors.ledger import month_bounds
from app.connectors.posting_ledger import PostingLedger, months_between, sum_balances
from app.db import models


class LedgerFilesMissing(ValueError):
    """The uploaded files don't cover what the close needs; the message says what to upload."""


def _label(month: str) -> str:
    return date.fromisoformat(f"{month}-01").strftime("%B %Y")


def _month_end(month: str) -> date:
    return month_bounds(date.fromisoformat(f"{month}-01"))[1]


class FileLedgerConnector(PostingLedger, SourceConnector):
    def __init__(self, data_source: "models.DataSource", files: Optional[List["models.LedgerFile"]] = None):
        self.data_source_id = data_source.id
        self.entity = data_source.name
        self.currency = (data_source.config_json or {}).get("currency")
        if files is None:
            from app.db.session import SessionLocal

            with SessionLocal() as s:
                files = s.query(models.LedgerFile).filter(models.LedgerFile.data_source_id == data_source.id).all()
                files = [_Snapshot(f) for f in files]
        self._tb: Dict[str, List[dict]] = {f.month: f.rows_json for f in files if f.kind == "trial_balance"}
        self._gl: Dict[str, List[dict]] = {f.month: f.rows_json for f in files if f.kind == "gl_detail"}
        self._chart: List[dict] = next((f.rows_json for f in files if f.kind == "chart_of_accounts"), [])
        self._derived_tb: set = set()

    # --- what's on file ---------------------------------------------------------
    def coverage(self) -> dict:
        return {"trial_balance_months": sorted(self._tb), "gl_months": sorted(self._gl), "chart": bool(self._chart)}

    def check_ready(self, month: str) -> None:
        """Raise LedgerFilesMissing unless the files can close `month`."""
        if month not in self._gl:
            raise LedgerFilesMissing(f"Upload the GL detail for {_label(month)} before running the close.")
        self._fetch_balances(_month_end(month))  # raises when no trial balance can give the balances

    # --- PostingLedger sources -----------------------------------------------------
    def _fetch_accounts(self) -> List[dict]:
        accounts: Dict[str, dict] = {}
        for month in sorted(self._tb):  # later trial balances win
            for a in self._tb[month]:
                accounts[a["id"]] = {"id": a["id"], "name": a.get("name"), "number": a.get("number"),
                                     "account_type": a.get("account_type"), "full_name": a.get("name"),
                                     "type_source": a.get("type_source")}
        for lines in self._gl.values():
            for p in lines:
                if p["account_id"] not in accounts:
                    number, _ = _split_number(p["account_id"])
                    accounts[p["account_id"]] = {"id": p["account_id"], "name": p.get("account_name") or p["account_id"],
                                                 "number": number or (p["account_id"] if p["account_id"].isdigit() else None),
                                                 "account_type": None, "type_source": "unknown"}
        # The chart of accounts types every account its own file didn't (it may
        # have been uploaded after the trial balance).
        typed, _ = apply_chart(list(accounts.values()), self._chart)
        return typed

    def _fetch_postings(self, start: date, end: date) -> List[dict]:
        out = []
        for month in months_between(start, end):
            out.extend(p for p in self._gl.get(month, []) if start.isoformat() <= p["txn_date"] <= end.isoformat())
        return out

    def _fetch_balances(self, as_of: date) -> Dict[str, float]:
        month = as_of.isoformat()[:7]
        if month in self._tb:
            return {a["id"]: a["balance"] for a in self._tb[month]}
        later = sorted(m for m in self._tb if m > month)
        earlier = sorted((m for m in self._tb if m < month), reverse=True)
        # Roll a later trial balance back through the GL months after `month`...
        for tb_month in later:
            between = months_between(date.fromisoformat(f"{month}-01").replace(day=1), _month_end(tb_month))[1:]
            if all(m in self._gl for m in between):
                self._derived_tb.add(month)
                lines = [p for m in between for p in self._gl[m]]
                return sum_balances(lines, {a["id"]: a["balance"] for a in self._tb[tb_month]}, sign=-1)
        # ...or an earlier one forward through the GL months up to `month`.
        for tb_month in earlier:
            between = months_between(date.fromisoformat(f"{tb_month}-01"), as_of)[1:]
            if all(m in self._gl for m in between):
                self._derived_tb.add(month)
                lines = [p for m in between for p in self._gl[m]]
                return sum_balances(lines, {a["id"]: a["balance"] for a in self._tb[tb_month]})
        raise LedgerFilesMissing(f"Upload the trial balance at the end of {_label(month)}, or one for a nearby "
                                 "month along with the GL detail for the months in between.")

    def derived_checks(self, month: str) -> Dict[str, str]:
        out = {"pnl_vs_gl": "The P&L is built from the same GL detail file, so for uploaded files this check "
                            "can't disagree. The trial balance check is the independent one."}
        first = date.fromisoformat(f"{month}-01")
        prior = (first - timedelta(days=1)).isoformat()[:7]
        if prior in self._derived_tb or month in self._derived_tb:
            missing = _label(prior) if prior in self._derived_tb else _label(month)
            out["bank_rollforward"] = (f"The balances at the end of {missing} were worked out from another month's "
                                       "trial balance and the GL, so the cash roll-forward agrees by construction. "
                                       f"Upload the trial balance for {missing} to make it a real check.")
        return out

    # --- SourceConnector ---------------------------------------------------------------
    def test_connection(self) -> ConnectionResult:
        started = time.perf_counter()
        cov = self.coverage()
        ok = bool(cov["trial_balance_months"] and cov["gl_months"])
        if ok:
            msg = (f"Trial balances for {', '.join(cov['trial_balance_months'])}; GL detail for "
                   f"{', '.join(cov['gl_months'])}.")
        else:
            msg = "Upload a trial balance and the GL detail to close on these files."
        return ConnectionResult(ok=ok, message=msg, latency_ms=int((time.perf_counter() - started) * 1000),
                                diagnostics=cov)


class _Snapshot:
    """A detached copy of a LedgerFile row, so the connector outlives its session."""

    def __init__(self, f: "models.LedgerFile"):
        self.kind, self.month, self.rows_json = f.kind, f.month, f.rows_json

"""The public API's response shapes, and the functions that build them from
the app's internal close state.

These are the contract: the app's own screens can change what they read,
but a field here only ever gets added, never renamed or removed, within /v1.
"""
from __future__ import annotations

from typing import List, Literal, Optional

from pydantic import BaseModel, Field


class Error(BaseModel):
    type: Literal["invalid_request", "authentication_error", "permission_error", "not_found", "conflict",
                  "too_large", "rate_limited", "upstream_error", "server_error"]
    message: str
    request_id: str
    details: Optional[list] = None


class ErrorResponse(BaseModel):
    error: Error


class ApiKeyInfo(BaseModel):
    object: Literal["api_key"] = "api_key"
    id: int
    name: str
    prefix: str = Field(..., description="The start of the key, safe to show and log.")
    scopes: List[str]
    organization_id: int
    acts_for: Optional[str] = Field(None, description="The person whose permissions the key uses.")


class Ledger(BaseModel):
    object: Literal["ledger"] = "ledger"
    id: int
    name: str
    kind: Literal["quickbooks", "netsuite", "ledger_file"]
    status: Optional[str] = None


class LedgerList(BaseModel):
    object: Literal["list"] = "list"
    data: List[Ledger]


class Materiality(BaseModel):
    absolute: Optional[float] = Field(None, description="A variance at least this large, in currency, is material.")
    percent: Optional[float] = Field(None, description="...or at least this share of budget (0.1 = 10%).")


class Run(BaseModel):
    object: Literal["close_run"] = "close_run"
    id: int
    status: Literal["running", "succeeded", "failed"]
    error: Optional[str] = None
    started_at: Optional[str] = None
    finished_at: Optional[str] = None
    snapshot_hash: Optional[str] = Field(None, description="SHA-256 of the ledger data the run used.")
    run_by: Optional[str] = None


class Period(BaseModel):
    object: Literal["close_period"] = "close_period"
    id: int
    ledger_id: int
    ledger_name: Optional[str] = None
    month: str = Field(..., examples=["2026-10"])
    status: Literal["open", "approved"]
    materiality: Materiality
    approved_by: Optional[str] = None
    approved_at: Optional[str] = None
    last_run: Optional[Run] = None
    blockers: List[str] = Field(default_factory=list, description="What stands between this close and sign-off.")


class PeriodList(BaseModel):
    object: Literal["list"] = "list"
    data: List[Period]


class TieOut(BaseModel):
    id: str
    name: str
    status: Literal["pass", "fail", "info"] = Field(
        ..., description="info: a check that can't fail for this ledger source; `note` says why.")
    expected: Optional[float] = None
    actual: Optional[float] = None
    difference: Optional[float] = None
    detail: Optional[str] = None
    note: Optional[str] = None


class Posting(BaseModel):
    txn_id: Optional[str] = None
    date: Optional[str] = None
    type: Optional[str] = None
    counterparty: Optional[str] = None
    memo: Optional[str] = None
    amount: float


class Driver(BaseModel):
    counterparty: Optional[str] = None
    this_month: float
    prior_month: float
    change: float
    txn_ids: List[str] = Field(default_factory=list)


class Variance(BaseModel):
    object: Literal["variance"] = "variance"
    id: int
    account_id: str
    account_name: str
    section: Optional[str] = None
    reporting_line: Optional[str] = None
    actual: float
    budget: Optional[float] = None
    prior: Optional[float] = None
    variance: Optional[float] = None
    variance_pct: Optional[float] = None
    favourable: Optional[bool] = None
    material: bool
    explanation: Optional[str] = None
    nature: Optional[str] = None
    explained_by: Optional[Literal["ai", "code", "person"]] = Field(
        None, description="Who wrote the explanation: the AI (checked against the postings), Sidwell's own "
                          "rules, or a person.")
    citations: List[Posting] = Field(default_factory=list, description="The postings the explanation cites.")
    drivers: List[Driver] = Field(default_factory=list)
    postings_total: Optional[int] = None
    owner_comment: Optional[str] = None
    status: Optional[Literal["draft", "approved"]] = None
    approved_by: Optional[str] = None
    approved_at: Optional[str] = None


class VarianceList(BaseModel):
    object: Literal["list"] = "list"
    data: List[Variance]


class BankReconciliation(BaseModel):
    account_id: Optional[str] = None
    account_name: Optional[str] = None
    book_balance: Optional[float] = None
    bank_balance: Optional[float] = None
    outstanding_total: Optional[float] = None
    not_in_books_total: Optional[float] = None
    unexplained_difference: Optional[float] = None
    reconciled: bool
    matched: int
    unmatched_ledger: int
    unmatched_bank: int


class ExceptionItem(BaseModel):
    id: int
    kind: str
    title: str
    detail: Optional[str] = None
    amount: Optional[float] = None
    material: bool = False
    status: str
    note: Optional[str] = None


class ComparisonRow(BaseModel):
    account_id: str
    account_name: str
    section: Optional[str] = None
    sidwell_actual: Optional[float] = None
    team_actual: Optional[float] = None
    difference: Optional[float] = None
    status: str
    team_comment: Optional[str] = None


class Comparison(BaseModel):
    label: Optional[str] = None
    compared: int
    agree: int
    differ: int
    rows: List[ComparisonRow]


class PeriodDetail(Period):
    tie_outs: List[TieOut] = Field(default_factory=list)
    variances: List[Variance] = Field(default_factory=list)
    bank_reconciliation: Optional[BankReconciliation] = None
    exceptions: List[ExceptionItem] = Field(default_factory=list)
    comparison: Optional[Comparison] = Field(
        None, description="Sidwell's numbers next to a signed-off close the team uploaded, when there is one.")


class FileUpload(BaseModel):
    object: Literal["file_upload"] = "file_upload"
    kind: str
    saved: bool
    ok: bool = Field(..., description="False when the file couldn't be used; `issues` says why.")
    filename: Optional[str] = None
    mapping: Optional[dict] = Field(None, description="Which column was read as what. Send it back to correct it.")
    summary: Optional[dict] = None
    issues: List[dict] = Field(default_factory=list)


# --- from the internal close state ----------------------------------------------------

def ledger(src) -> dict:
    return Ledger(id=src.id, name=src.name, kind=src.kind, status=src.status).model_dump()


def _run(run: Optional[dict]) -> Optional[dict]:
    if not run:
        return None
    return Run(id=run["id"], status=run.get("status") or "failed", error=run.get("error"),
               started_at=run.get("created_at"), finished_at=run.get("finished_at"),
               snapshot_hash=run.get("snapshot_hash"), run_by=run.get("by")).model_dump()


def period(state: dict) -> dict:
    p = state["period"]
    src = p.get("data_source") or {}
    return Period(id=p["id"], ledger_id=src.get("id"), ledger_name=src.get("name"), month=p["month"],
                  status=p["status"], materiality=Materiality(absolute=p.get("materiality_abs"),
                                                              percent=p.get("materiality_pct")),
                  approved_by=p.get("approved_by"), approved_at=p.get("approved_at"),
                  last_run=_run(state.get("run")), blockers=state.get("blockers") or []).model_dump()


def variance(v: dict) -> dict:
    ev = v.get("evidence") or {}
    cited = set(str(t) for t in ev.get("cited_txn_ids") or [])
    citations = [Posting(**{k: p.get(k) for k in ("txn_id", "date", "type", "counterparty", "memo")},
                         amount=p.get("amount") or 0.0)
                 for p in ev.get("postings") or [] if str(p.get("txn_id")) in cited]
    drivers = [Driver(counterparty=d.get("counterparty"), this_month=d.get("this_month") or 0.0,
                      prior_month=d.get("prior_month") or 0.0, change=d.get("change") or 0.0,
                      txn_ids=[str(t) for t in d.get("txn_ids") or []]) for d in ev.get("drivers") or []]
    explained_by = v.get("explained_by")
    return Variance(
        id=v["id"], account_id=str(v["account_id"]), account_name=v["account_name"], section=v.get("section"),
        reporting_line=v.get("reporting_line"), actual=v.get("actual") or 0.0, budget=v.get("budget"),
        prior=v.get("prior"), variance=v.get("variance"), variance_pct=v.get("variance_pct"),
        favourable=v.get("favourable"), material=bool(v.get("material")), explanation=v.get("explanation"),
        nature=v.get("nature"), explained_by=explained_by if explained_by in ("ai", "code", "person") else None,
        citations=citations, drivers=drivers, postings_total=ev.get("postings_total"),
        owner_comment=v.get("owner_comment"), status=v.get("status"), approved_by=v.get("approved_by"),
        approved_at=v.get("approved_at"),
    ).model_dump()


def period_detail(state: dict) -> dict:
    bank = state.get("bank")
    comparison = state.get("comparison")
    out = PeriodDetail(
        **period(state),
        tie_outs=[TieOut(**{k: t.get(k) for k in ("id", "name", "status", "expected", "actual", "difference",
                                                   "detail", "note")}) for t in state.get("tie_outs") or []],
        variances=[variance(v) for v in state.get("variances") or []],
        bank_reconciliation=BankReconciliation(
            **{k: bank.get(k) for k in ("account_id", "account_name", "book_balance", "bank_balance",
                                        "outstanding_total", "not_in_books_total", "unexplained_difference")},
            reconciled=bool(bank.get("reconciled")), matched=len(bank.get("matched") or []),
            unmatched_ledger=len(bank.get("unmatched_ledger") or []),
            unmatched_bank=len(bank.get("unmatched_bank") or [])) if bank else None,
        exceptions=[ExceptionItem(**{k: e.get(k) for k in ("id", "kind", "title", "detail", "amount", "note")},
                                  material=bool(e.get("material")), status=e.get("status") or "open")
                    for e in state.get("exceptions") or []],
        comparison=Comparison(
            label=comparison.get("label"), compared=comparison["summary"]["compared"],
            agree=comparison["summary"]["agree"], differ=comparison["summary"]["differ"],
            rows=[ComparisonRow(**{k: r.get(k) for k in ("account_id", "account_name", "section", "sidwell_actual",
                                                         "team_actual", "difference", "status", "team_comment")})
                  for r in comparison.get("rows") or []]) if comparison else None,
    )
    return out.model_dump()


def file_upload(kind: str, res: dict) -> dict:
    preview = res.get("preview") or {}
    return FileUpload(kind=kind, saved=bool(res.get("saved")), ok=bool(preview.get("ok", res.get("saved"))),
                      filename=preview.get("filename"), mapping=preview.get("mapping"),
                      summary=preview.get("summary"), issues=preview.get("issues") or []).model_dump()

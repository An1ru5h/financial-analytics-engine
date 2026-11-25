"""Sidwell's public API, version 1, mounted at /v1.

Its own FastAPI app, so it has its own reference docs (/v1/docs and
/v1/reference), its own OpenAPI file (/v1/openapi.json) and one error shape
for every failure. Each route calls the same handler the app's screens use
(app/api/close.py), so validation, tenancy and the audit trail are shared;
what's public is the shape of the responses (schemas.py).

Not in v1 on purpose: approving a close or its lines. Sign-off stays with a
person, in the app, and a run made with a key counts the key's creator as
the preparer, so that person can't approve it either.
"""
from __future__ import annotations

import logging
from typing import Literal, Optional

from fastapi import Depends, FastAPI, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api import close as close_api
from app.core import logs
from app.db import models
from app.db.session import get_db
from app.public_api import schemas as S
from app.public_api.auth import Principal, principal, require

logger = logging.getLogger("sidwell.public_api")

DESCRIPTION = """
Run and read month-end closes from your own systems: open a close period,
upload ledger exports or use a connected ledger, run the close, and read the
tie-outs, the bank reconciliation and the variance explanations, each with the
postings it cites.

**Authentication.** Every request sends an API key:
`Authorization: Bearer sid_live_...`. An organisation owner creates keys in
Settings › API keys and chooses their scopes. A key acts for the person who
created it.

**Errors.** Every error has the same shape:
`{"error": {"type": "...", "message": "...", "request_id": "..."}}`. Quote the
`request_id` (also in the `X-Request-ID` header) when asking for help.

**Limits.** 120 requests a minute per key by default; going over returns 429.

**Sign-off** isn't in the API: approving a close stays with a person, in the app.
"""

public_app = FastAPI(
    title="Sidwell API", version="1.0.0", description=DESCRIPTION,
    docs_url="/docs", redoc_url="/reference", openapi_url="/openapi.json",
    responses={401: {"model": S.ErrorResponse, "description": "No key, or the key isn't valid"},
               403: {"model": S.ErrorResponse, "description": "The key lacks the scope"},
               429: {"model": S.ErrorResponse, "description": "Too many requests"}},
)

ERROR_TYPES = {400: "invalid_request", 401: "authentication_error", 403: "permission_error", 404: "not_found",
               405: "invalid_request", 409: "conflict", 413: "too_large", 422: "invalid_request",
               429: "rate_limited", 502: "upstream_error", 503: "upstream_error"}


def _error(status: int, message: str, details: Optional[list] = None, headers: Optional[dict] = None):
    body = {"error": {"type": ERROR_TYPES.get(status, "server_error" if status >= 500 else "invalid_request"),
                      "message": message, "request_id": logs.request_id.get()}}
    if details:
        body["error"]["details"] = details
    return JSONResponse(status_code=status, content=body, headers=headers)


@public_app.exception_handler(HTTPException)
async def _http_error(request: Request, exc: HTTPException):
    detail = exc.detail
    message = detail if isinstance(detail, str) else (detail or {}).get("message") if isinstance(detail, dict) else str(detail)
    headers = dict(exc.headers or {})
    if exc.status_code == 429:
        headers.setdefault("Retry-After", "60")
    return _error(exc.status_code, message or "Request failed", headers=headers or None)


@public_app.exception_handler(RequestValidationError)
async def _validation_error(request: Request, exc: RequestValidationError):
    details = [{"field": ".".join(str(p) for p in e.get("loc", ())[1:]), "message": e.get("msg")} for e in exc.errors()]
    return _error(422, "Some of the request isn't valid: " + "; ".join(f"{d['field']}: {d['message']}" for d in details),
                  details=details)


@public_app.exception_handler(Exception)
async def _unhandled(request: Request, exc: Exception):
    logger.exception("Unhandled error on %s %s", request.method, request.url.path)
    return _error(500, "Something went wrong on Sidwell's side.")


# --- the key itself ----------------------------------------------------------------

@public_app.get("/key", response_model=S.ApiKeyInfo, tags=["API key"], summary="The key you're calling with")
def get_key(p: Principal = Depends(principal)):
    """Check a key works, and see its scopes and who it acts for."""
    return S.ApiKeyInfo(id=p.key.id, name=p.key.name, prefix=p.key.prefix, scopes=p.key.scopes or [],
                        organization_id=p.key.org_id, acts_for=p.user.name or p.user.email)


# --- ledgers ------------------------------------------------------------------------

class LedgerCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=100, examples=["Acme Inc. (NetSuite exports)"])
    currency: Optional[str] = Field(None, max_length=3, examples=["USD"])


@public_app.get("/ledgers", response_model=S.LedgerList, tags=["Ledgers"], summary="List ledgers")
def list_ledgers(p: Principal = Depends(require("close:read")), db: Session = Depends(get_db)):
    """The ledgers a close can run on: connected QuickBooks and NetSuite accounts, and ledgers made of
    uploaded exports."""
    rows = (db.query(models.DataSource)
            .filter(models.DataSource.org_id == p.user.org_id, models.DataSource.kind.in_(close_api.LEDGER_KINDS))
            .order_by(models.DataSource.id).all())
    return {"object": "list", "data": [S.ledger(s) for s in rows]}


@public_app.post("/ledgers", response_model=S.Ledger, status_code=201, tags=["Ledgers"],
                 summary="Create a ledger from exports")
def create_ledger(body: LedgerCreate, p: Principal = Depends(require("files:write")), db: Session = Depends(get_db)):
    """A ledger made of your own exports, for any ERP. Upload its files with
    `POST /ledgers/{id}/files/{kind}`."""
    res = close_api.create_file_ledger(close_api.FileLedgerCreate(name=body.name, currency=body.currency), db, p.user)
    return S.ledger(db.get(models.DataSource, res["id"]))


@public_app.post("/ledgers/{ledger_id}/files/{kind}", response_model=S.FileUpload, tags=["Ledgers"],
                 summary="Upload a ledger export",
                 responses={422: {"model": S.ErrorResponse, "description": "The file couldn't be used"}})
def upload_ledger_file(ledger_id: int, kind: Literal["trial_balance", "gl_detail", "chart_of_accounts"],
                       file: UploadFile = File(..., description="CSV or Excel"),
                       month: Optional[str] = Form(None, description="trial_balance only: the month end it's at, YYYY-MM"),
                       mapping: Optional[str] = Form(None, description="JSON: correct which column is which, using the "
                                                                       "`mapping` a dry run returned"),
                       dry_run: bool = Form(False, description="Read the file and report, without saving"),
                       p: Principal = Depends(require("files:write")), db: Session = Depends(get_db)):
    """Add a trial balance (one per month end), the GL detail (stored by month; months on file are replaced)
    or the chart of accounts (one per ledger; gives every account its type).

    Every upload is read first. If it can't be used, nothing is saved and the response is a 422 listing the
    problems; use `dry_run` to see how a file is read before saving it."""
    def call(save: bool):
        file.file.seek(0)
        return close_api.upload_ledger_file(ledger_id, kind, file=file, mapping=mapping, month=month, save=save,
                                            db=db, user=p.user)
    return _upload(kind, call, dry_run)


# --- close periods ------------------------------------------------------------------

class PeriodCreate(BaseModel):
    ledger_id: int
    month: str = Field(..., pattern=r"^\d{4}-\d{2}$", examples=["2026-10"])


def _period_state(db: Session, p: Principal, period_id: int) -> dict:
    return close_api.get_period(period_id, db, p.user)


@public_app.get("/periods", response_model=S.PeriodList, tags=["Close periods"], summary="List close periods")
def list_periods(ledger_id: Optional[int] = Query(None), month: Optional[str] = Query(None, pattern=r"^\d{4}-\d{2}$"),
                 p: Principal = Depends(require("close:read")), db: Session = Depends(get_db)):
    q = db.query(models.ClosePeriod).filter(models.ClosePeriod.org_id == p.user.org_id)
    if ledger_id:
        q = q.filter(models.ClosePeriod.data_source_id == ledger_id)
    if month:
        q = q.filter(models.ClosePeriod.month == month)
    from app.close import engine
    data = [S.period(engine.period_state(db, row, p.user)) for row in q.order_by(models.ClosePeriod.month.desc()).all()]
    return {"object": "list", "data": data}


@public_app.post("/periods", response_model=S.Period, status_code=201, tags=["Close periods"],
                 summary="Open a close period",
                 responses={200: {"model": S.Period, "description": "The period already existed"}})
def open_period(body: PeriodCreate, response: Response, p: Principal = Depends(require("close:run")),
                db: Session = Depends(get_db)):
    """Open the close for a ledger and month. Safe to repeat: if the period exists, it's returned with 200."""
    existing = (db.query(models.ClosePeriod)
                .filter_by(org_id=p.user.org_id, data_source_id=body.ledger_id, month=body.month).first())
    state = close_api.open_period(close_api.PeriodCreate(data_source_id=body.ledger_id, month=body.month), db, p.user)
    if existing:
        response.status_code = 200
    return S.period(state)


@public_app.get("/periods/{period_id}", response_model=S.PeriodDetail, tags=["Close periods"],
                summary="Get a close period")
def get_period(period_id: int, p: Principal = Depends(require("close:read")), db: Session = Depends(get_db)):
    """Everything about the latest successful run: tie-outs, bank reconciliation, exceptions, variances with
    their explanations and citations, and the side-by-side comparison when there is one."""
    return S.period_detail(_period_state(db, p, period_id))


class PeriodUpdate(BaseModel):
    materiality: S.Materiality = Field(..., description="Leave a field out to keep its current value.")


@public_app.patch("/periods/{period_id}", response_model=S.Period, tags=["Close periods"],
                  summary="Set a period's materiality")
def update_period(period_id: int, body: PeriodUpdate, p: Principal = Depends(require("close:run")),
                  db: Session = Depends(get_db)):
    """A variance is material when it's at least `absolute` in currency or `percent` of budget, whichever is
    larger; material lines get an explanation. Takes effect on the next run."""
    if body.materiality.percent is not None and not 0 <= body.materiality.percent <= 1:
        raise HTTPException(status_code=400, detail="materiality.percent is a share between 0 and 1 (0.1 = 10%).")
    if body.materiality.absolute is not None and body.materiality.absolute < 0:
        raise HTTPException(status_code=400, detail="materiality.absolute can't be negative.")
    state = close_api.update_period(period_id, close_api.PeriodUpdate(
        materiality_abs=body.materiality.absolute, materiality_pct=body.materiality.percent), db, p.user)
    return S.period(state)


@public_app.post("/periods/{period_id}/runs", response_model=S.PeriodDetail, status_code=201,
                 tags=["Close periods"], summary="Run the close",
                 responses={409: {"model": S.ErrorResponse, "description": "The close can't run yet; the message says why"}})
def run_close(period_id: int, p: Principal = Depends(require("close:run")), db: Session = Depends(get_db)):
    """Pull the ledger, run every check and write the explanations. Returns the period with the new run's
    results. Takes seconds to a minute, depending on the ledger."""
    return S.period_detail(close_api.run_period(period_id, db, p.user))


@public_app.get("/periods/{period_id}/variances", response_model=S.VarianceList, tags=["Close periods"],
                summary="List a period's variances")
def list_variances(period_id: int, material: Optional[bool] = Query(None, description="Only material, or only not"),
                   p: Principal = Depends(require("close:read")), db: Session = Depends(get_db)):
    rows = [S.variance(v) for v in _period_state(db, p, period_id).get("variances") or []]
    if material is not None:
        rows = [v for v in rows if v["material"] == material]
    return {"object": "list", "data": rows}


@public_app.post("/periods/{period_id}/inputs/{kind}", response_model=S.FileUpload, tags=["Close periods"],
                 summary="Upload a bank statement, budget or signed-off close",
                 responses={422: {"model": S.ErrorResponse, "description": "The file couldn't be used"}})
def upload_input(period_id: int, kind: Literal["bank", "budget", "signoff"],
                 file: UploadFile = File(..., description="CSV or Excel"),
                 mapping: Optional[str] = Form(None, description="JSON column corrections, as a dry run returned them"),
                 account_id: Optional[str] = Form(None, description="bank only: the ledger bank account it's for"),
                 closing_balance: Optional[str] = Form(None, description="bank only: the statement's closing balance"),
                 dry_run: bool = Form(False, description="Read the file and report, without saving"),
                 p: Principal = Depends(require("files:write")), db: Session = Depends(get_db)):
    """The inputs the ledger doesn't have. A bank statement or budget replaces the generated demo one for this
    month; `signoff` is the team's own signed-off numbers and commentary, compared side by side. Saving never
    runs the close: call `POST /periods/{id}/runs` afterwards."""
    def call(save: bool):
        file.file.seek(0)
        return close_api.upload_input(period_id, kind, file=file, mapping=mapping, account_id=account_id,
                                      closing_balance=closing_balance, save=save, db=db, user=p.user)
    return _upload(kind, call, dry_run)


@public_app.get("/periods/{period_id}/evidence-pack", tags=["Close periods"], summary="Download the evidence pack",
                response_class=Response,
                responses={200: {"content": {"application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": {}},
                                 "description": "An Excel workbook"}})
def evidence_pack(period_id: int, p: Principal = Depends(require("close:read")), db: Session = Depends(get_db)):
    """The workbook an auditor gets: summary, tie-outs, bank reconciliation, exceptions, variances, the GL
    postings, the activity log and the side-by-side comparison."""
    return close_api.evidence_pack(period_id, db, p.user)


def _upload(kind: str, call, dry_run: bool):
    preview = call(False)
    out = S.file_upload(kind, preview)
    if dry_run:
        return out
    if not out["ok"]:
        errors = [i["message"] for i in out["issues"] if i.get("level") == "error"]
        return _error(422, "The file couldn't be used: " + " ".join(errors or ["see details"]), details=out["issues"])
    call(True)
    return {**out, "saved": True}

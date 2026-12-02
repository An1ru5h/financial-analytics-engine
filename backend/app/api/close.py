"""Month-end close API (the PoC in v1/PROBLEM.md).

GET    /api/close/sources                    ledger sources a close can run on
GET    /api/close/periods?data_source_id=    periods for a source
POST   /api/close/periods                    open (or fetch) a period {data_source_id, month}
GET    /api/close/periods/{id}               everything the close screen shows
POST   /api/close/periods/{id}/run           run the close (collect, match, prove, explain)
POST   /api/close/periods/{id}/run-async     same work on a worker thread -> 202 {run_id}
GET    /api/close/runs/{run_id}              status and per-phase progress of a run
PATCH  /api/close/periods/{id}               materiality settings
POST   /api/close/periods/{id}/approve       approve the close (needs no blockers)
POST   /api/close/periods/{id}/reopen        reopen an approved period
GET    /api/close/periods/{id}/evidence      evidence pack (xlsx)
POST   /api/close/periods/{id}/inputs/{bank|budget}   preview or use the customer's own file
DELETE /api/close/periods/{id}/inputs/{bank|budget}   go back to the generated demo input
GET    /api/close/periods/{id}/inputs/budget/template budget CSV to fill in
PATCH  /api/close/exceptions/{id}            {status, note}
PATCH  /api/close/variances/{id}             {owner_comment, status}
"""
import csv
import io
import json
import re
from datetime import date, datetime
from typing import Literal, Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.close import engine
from app.close import jobs
from app.close import ledger_files as LF
from app.close import uploads as U
from app.close.evidence import XLSX, build_evidence_pack
from app.connectors.catalog import redact_secrets
from app.connectors.factory import netsuite_connector
from app.core.auth import get_current_user, require_owner
from app.core.crypto import encrypt
from app.core.config import settings
from app.db import models
from app.db.session import get_db
from app.workflows import activity

router = APIRouter(prefix="/api/close", tags=["close"])

LEDGER_KINDS = ("quickbooks", "netsuite", "xero", "ledger_file", "sage_intacct", "business_central",
                "sap_business_one", "sap_s4hana")


class PeriodCreate(BaseModel):
    data_source_id: int
    month: str = Field(..., pattern=r"^\d{4}-\d{2}$")


class PeriodUpdate(BaseModel):
    materiality_abs: Optional[float] = Field(None, ge=0)
    materiality_pct: Optional[float] = Field(None, ge=0, le=1)


class ExceptionUpdate(BaseModel):
    status: Optional[Literal["open", "known_item", "resolved"]] = None
    note: Optional[str] = Field(None, max_length=2000)


class VarianceUpdate(BaseModel):
    owner_comment: Optional[str] = Field(None, max_length=4000)
    status: Optional[Literal["draft", "approved"]] = None


def _period(db: Session, user: models.User, period_id: int) -> models.ClosePeriod:
    p = db.get(models.ClosePeriod, period_id)
    if not p or p.org_id != user.org_id:
        raise HTTPException(status_code=404, detail="Close period not found")
    return p


def _record(db, user, period, event_type, summary, **details):
    activity.record(db, org_id=period.org_id, event_type=event_type, result=activity.SUCCESS,
                    actor_type=activity.ACTOR_USER, actor_user_id=user.id,
                    data_source_id=period.data_source_id, summary=summary,
                    details={"period_id": period.id, **details})


def _editable(period: models.ClosePeriod):
    if period.status == "approved":
        raise HTTPException(status_code=409, detail="This period is approved. Reopen it to make changes.")


@router.get("/sources")
def list_sources(db: Session = Depends(get_db), user: models.User = Depends(get_current_user)):
    rows = (db.query(models.DataSource)
            .filter(models.DataSource.org_id == user.org_id, models.DataSource.kind.in_(LEDGER_KINDS))
            .order_by(models.DataSource.id).all())
    return [{"id": s.id, "name": s.name, "kind": s.kind, "status": s.status} for s in rows]


@router.get("/periods")
def list_periods(data_source_id: Optional[int] = None, db: Session = Depends(get_db),
                 user: models.User = Depends(get_current_user)):
    q = db.query(models.ClosePeriod).filter(models.ClosePeriod.org_id == user.org_id)
    if data_source_id:
        q = q.filter(models.ClosePeriod.data_source_id == data_source_id)
    return [{"id": p.id, "month": p.month, "status": p.status, "data_source_id": p.data_source_id}
            for p in q.order_by(models.ClosePeriod.month.desc()).all()]


@router.post("/periods")
def open_period(body: PeriodCreate, db: Session = Depends(get_db), user: models.User = Depends(get_current_user)):
    src = db.get(models.DataSource, body.data_source_id)
    if not src or src.org_id != user.org_id:
        raise HTTPException(status_code=404, detail="Data source not found")
    if src.kind not in LEDGER_KINDS:
        raise HTTPException(status_code=400, detail=f"'{src.name}' isn't a ledger source. Connect QuickBooks to run a close.")
    try:
        engine.parse_month(body.month)
    except engine.CloseError as e:
        raise HTTPException(status_code=400, detail=str(e))
    p = (db.query(models.ClosePeriod)
         .filter_by(org_id=user.org_id, data_source_id=src.id, month=body.month).first())
    if not p:
        p = models.ClosePeriod(org_id=user.org_id, data_source_id=src.id, month=body.month, inputs_json={})
        db.add(p)
        db.commit()
        db.refresh(p)
    return engine.period_state(db, p, user)


@router.get("/periods/{period_id}")
def get_period(period_id: int, db: Session = Depends(get_db), user: models.User = Depends(get_current_user)):
    return engine.period_state(db, _period(db, user, period_id), user)


@router.post("/periods/{period_id}/run")
def run_period(period_id: int, db: Session = Depends(get_db), user: models.User = Depends(get_current_user)):
    p = _period(db, user, period_id)
    try:
        engine.run_close(db, p, user)
    except engine.CloseError as e:
        raise HTTPException(status_code=409, detail=str(e))
    db.refresh(p)
    return engine.period_state(db, p, user)


@router.post("/periods/{period_id}/run-async", status_code=202)
def run_period_async(period_id: int, db: Session = Depends(get_db),
                     user: models.User = Depends(get_current_user)):
    """Start the close on a worker thread and return the run to poll.

    The synchronous endpoint above is unchanged and still what the public API
    calls. This one exists so the workspace can show the phases ticking instead
    of a banner, and so a run survives a refresh: the progress belongs to the
    row, not to the request that started it.
    """
    p = _period(db, user, period_id)
    try:
        run = jobs.start(db, p, user)
    except engine.CloseError as e:
        raise HTTPException(status_code=409, detail=str(e))
    _record(db, user, p, "close.run.queued", f"Started the {p.month} close.", run_id=run.id)
    db.commit()
    return jobs.run_state(db, run)


@router.get("/runs/{run_id}")
def get_run(run_id: int, db: Session = Depends(get_db),
            user: models.User = Depends(get_current_user)):
    """Status and per-phase progress. Only the phases that actually ran appear."""
    run = db.get(models.CloseRun, run_id)
    if not run or run.org_id != user.org_id:
        raise HTTPException(status_code=404, detail="Close run not found")
    return jobs.run_state(db, run)


@router.patch("/periods/{period_id}")
def update_period(period_id: int, body: PeriodUpdate, db: Session = Depends(get_db),
                  user: models.User = Depends(get_current_user)):
    p = _period(db, user, period_id)
    _editable(p)
    if body.materiality_abs is not None:
        p.materiality_abs = body.materiality_abs
    if body.materiality_pct is not None:
        p.materiality_pct = body.materiality_pct
    _record(db, user, p, "close.settings", f"Set materiality to max(${p.materiality_abs:,.2f}, {p.materiality_pct:.0%} of budget). Re-run the close to apply it.")
    db.commit()
    return engine.period_state(db, p, user)


@router.post("/periods/{period_id}/approve")
def approve_period(period_id: int, db: Session = Depends(get_db), user: models.User = Depends(get_current_user)):
    p = _period(db, user, period_id)
    _editable(p)
    blocking = engine.blockers(db, p, user)
    if blocking:
        raise HTTPException(status_code=409, detail=" ".join(blocking))
    p.status, p.approved_by_user_id, p.approved_at = "approved", user.id, datetime.utcnow()
    _record(db, user, p, "close.approved", f"Approved the {p.month} close.")
    db.commit()
    return engine.period_state(db, p, user)


@router.post("/periods/{period_id}/reopen")
def reopen_period(period_id: int, db: Session = Depends(get_db), user: models.User = Depends(get_current_user)):
    p = _period(db, user, period_id)
    p.status, p.approved_by_user_id, p.approved_at = "open", None, None
    _record(db, user, p, "close.reopened", f"Reopened the {p.month} close.")
    db.commit()
    return engine.period_state(db, p, user)


@router.get("/periods/{period_id}/evidence")
def evidence_pack(period_id: int, db: Session = Depends(get_db), user: models.User = Depends(get_current_user)):
    p = _period(db, user, period_id)
    data = build_evidence_pack(db, p)
    filename = f"sidwell-close-{p.month}-evidence.xlsx"
    return Response(content=data, media_type=XLSX,
                    headers={"Content-Disposition": f'attachment; filename="{filename}"'})


# --- the customer's own bank statement and budget -------------------------------------

InputKind = Literal["bank", "budget", "signoff"]


def _read_capped(file: UploadFile) -> bytes:
    limit = settings.MAX_UPLOAD_BYTES
    chunks, total = [], 0
    while True:
        chunk = file.file.read(1024 * 1024)
        if not chunk:
            break
        total += len(chunk)
        if total > limit:
            raise HTTPException(status_code=413, detail=f"File too large. The limit is {limit // (1024 * 1024)} MB.")
        chunks.append(chunk)
    return b"".join(chunks)


def _mapping(raw: Optional[str]) -> Optional[dict]:
    if not raw:
        return None
    try:
        value = json.loads(raw)
    except ValueError:
        raise HTTPException(status_code=400, detail="Column choices weren't valid JSON.")
    if not isinstance(value, dict):
        raise HTTPException(status_code=400, detail="Column choices must be an object.")
    return value


def _ledger_ref(db: Session, p: models.ClosePeriod) -> dict:
    try:
        return engine.ledger_reference(db, p)
    except engine.CloseError as e:
        raise HTTPException(status_code=409, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"Couldn't read the ledger to check the file: {e}")


@router.post("/periods/{period_id}/inputs/{kind}")
def upload_input(period_id: int, kind: InputKind, file: UploadFile = File(...),
                 mapping: Optional[str] = Form(None), account_id: Optional[str] = Form(None),
                 closing_balance: Optional[str] = Form(None), save: bool = Form(False),
                 db: Session = Depends(get_db), user: models.User = Depends(get_current_user)):
    """Preview (save=false) or use (save=true) the customer's bank statement or
    budget for this period. A preview reports how each column was read and
    anything wrong; saving replaces the generated demo input. Saving never
    runs the close."""
    p = _period(db, user, period_id)
    _editable(p)
    content = _read_capped(file)
    filename = file.filename or "upload"
    start, end = engine.parse_month(p.month)
    ref = _ledger_ref(db, p)
    try:
        if kind == "bank":
            balance = None
            if closing_balance not in (None, ""):
                balance = U.parse_money(closing_balance)
                if balance is None:
                    raise HTTPException(status_code=400, detail=f"{closing_balance!r} isn't an amount.")
            parsed = U.parse_bank_statement(content, filename, start, end, _mapping(mapping), balance)
        else:
            parsed = U.parse_budget(content, filename, p.month, ref["accounts"], ref["pnl"], _mapping(mapping),
                                    signoff=kind == "signoff")
    except U.UploadError as e:
        raise HTTPException(status_code=400, detail=str(e))

    preview = {k: v for k, v in parsed.items() if k not in ("statement", "budget")}
    preview["filename"] = filename
    preview["ok"] = not any(i["level"] == "error" for i in parsed["issues"])
    if kind == "bank":
        options = engine.bank_accounts(ref)
        chosen = account_id or engine.default_bank_account(p, ref)
        account = next((a for a in options if a["id"] == chosen), None)
        if not account:
            preview["ok"] = False
            parsed["issues"].append({"level": "error", "message": (
                "Pick the ledger bank account this statement is for." if options
                else "The ledger has no bank account to reconcile against.")})
        preview.update(accounts=options, account_id=account["id"] if account else None,
                       book_balance=account["book_balance"] if account else None)

    if not save:
        return {"saved": False, "preview": preview}
    if not preview["ok"]:
        raise HTTPException(status_code=400, detail=" ".join(i["message"] for i in parsed["issues"] if i["level"] == "error"))

    now = datetime.utcnow()
    who = user.name or user.email
    source = {"filename": filename, "sha256": U.file_fingerprint(content), "uploaded_by": who,
              "uploaded_at": now.isoformat() + "Z", "mapping": parsed["mapping"], "header_row": parsed["header_row"]}
    warnings = [i["message"] for i in parsed["issues"] if i["level"] == "warning"]
    inputs = dict(p.inputs_json or {})
    if kind == "bank":
        st, summary = parsed["statement"], parsed["summary"]
        inputs["bank"] = {
            "label": f"Bank statement: {filename}", "generated": False,
            "account_id": account["id"], "account_name": account["name"],
            "period_start": start.isoformat(), "period_end": end.isoformat(),
            "opening_balance": st["opening_balance"], "closing_balance": st["closing_balance"],
            "lines": st["lines"],
            "notes": [f"Uploaded by {who} on {now:%d %b %Y} from {filename}: {summary['lines']} transactions in "
                      f"{start:%B %Y}, closing balance {st['closing_balance']:,.2f} "
                      f"({'entered by hand' if summary['balance_from'] == 'entered' else 'from the file'})."] + warnings,
            "source": {**source, "balance_from": summary["balance_from"]},
        }
        summary_text = f"Used {filename} as the {account['name']} bank statement for {p.month} ({summary['lines']} transactions)."
    elif kind == "budget":
        b = parsed["budget"]
        inputs["budget"] = {
            "label": f"Budget: {filename}", "generated": False, "month": p.month,
            "basis": (f"Uploaded by {who} on {now:%d %b %Y} from {filename}, column “{parsed['mapping']['amount']}”. "
                      f"{len(b['lines'])} P&L accounts matched"
                      + (f"; {len(parsed['unmatched'])} rows didn't match an account and were left out." if parsed["unmatched"] else ".")),
            "lines": b["lines"], "unmatched": parsed["unmatched"], "notes": warnings, "source": source,
        }
        summary_text = f"Used {filename} as the {p.month} budget ({len(b['lines'])} accounts). Re-run the close to apply it."
    else:
        # The team's own signed-off numbers for a month they already closed:
        # compared with Sidwell's on read, so no re-run is needed.
        b = parsed["budget"]
        inputs["signoff"] = {
            "label": f"Signed-off close: {filename}", "month": p.month, "lines": b["lines"],
            "unmatched": parsed["unmatched"], "notes": warnings, "source": source,
        }
        summary_text = (f"Added {filename} as the team's signed-off {p.month} close to compare against "
                        f"({len(b['lines'])} accounts).")
    p.inputs_json = inputs
    _record(db, user, p, "close.input", summary_text if kind != "bank" else summary_text + " Re-run the close to apply it.",
            input=kind, filename=filename, sha256=source["sha256"])
    db.commit()
    return {"saved": True, "state": engine.period_state(db, p, user)}


@router.delete("/periods/{period_id}/inputs/{kind}")
def remove_input(period_id: int, kind: InputKind, db: Session = Depends(get_db),
                 user: models.User = Depends(get_current_user)):
    """Drop an uploaded input; the next run goes back to the generated demo one."""
    p = _period(db, user, period_id)
    _editable(p)
    inputs = dict(p.inputs_json or {})
    if inputs.pop(kind, None) is not None:
        p.inputs_json = inputs
        summary = {
            "bank": "Removed the uploaded bank statement; the next run uses the demo one.",
            "budget": "Removed the uploaded budget; the next run uses the demo one.",
            "signoff": "Removed the team's signed-off close from the comparison.",
        }[kind]
        _record(db, user, p, "close.input", summary, input=kind)
        db.commit()
    return engine.period_state(db, p, user)


@router.get("/periods/{period_id}/inputs/budget/template")
def budget_template(period_id: int, db: Session = Depends(get_db), user: models.User = Depends(get_current_user)):
    """A CSV of the ledger's P&L accounts to fill in, with last month's actual
    beside each for reference."""
    p = _period(db, user, period_id)
    ref = _ledger_ref(db, p)
    start, _ = engine.parse_month(p.month)
    prior = engine._months_back(start, 1).isoformat()[:7]
    prior_actual: dict = {}
    for r in ref["pnl"]:
        if r["month"] == prior:
            prior_actual[r["account_id"]] = prior_actual.get(r["account_id"], 0.0) + r["amount"]
    accounts = U.ledger_pnl_accounts(ref["accounts"], ref["pnl"])
    month_label = start.strftime("%b %Y")
    prior_label = date.fromisoformat(f"{prior}-01").strftime("%b %Y")
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["Account ID", "Account", "Section", f"Budget {month_label}", f"Actual {prior_label} (reference)"])
    for a in sorted(accounts.values(), key=lambda a: (a["section"], a["account_name"] or "")):
        actual = prior_actual.get(a["account_id"])
        w.writerow([a["account_id"], a["account_name"], a["section"], "", "" if actual is None else f"{actual:.2f}"])
    return Response(content=buf.getvalue(), media_type="text/csv",
                    headers={"Content-Disposition": f'attachment; filename="sidwell-budget-template-{p.month}.csv"'})


# --- ledgers Sidwell has no ready connector for: files, and NetSuite -------------------

LedgerFileKind = Literal["trial_balance", "gl_detail", "chart_of_accounts"]


class FileLedgerCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=100)
    currency: Optional[str] = Field(None, max_length=3)


class NetSuiteCreate(BaseModel):
    name: str = Field("NetSuite", max_length=100)
    account_id: str = Field(..., pattern=r"^[A-Za-z0-9_\-]{3,40}$")
    consumer_key: str = Field(..., min_length=10, max_length=200)
    consumer_secret: str = Field(..., min_length=10, max_length=200)
    token_id: str = Field(..., min_length=10, max_length=200)
    token_secret: str = Field(..., min_length=10, max_length=200)
    subsidiary_id: Optional[str] = Field(None, pattern=r"^\d{1,10}$")
    accounting_book_id: Optional[str] = Field(None, pattern=r"^\d{1,10}$")


def _ledger_source(db: Session, user: models.User, source_id: int, kind: str = "ledger_file") -> models.DataSource:
    src = db.get(models.DataSource, source_id)
    if not src or src.org_id != user.org_id or src.kind != kind:
        raise HTTPException(status_code=404, detail="Ledger not found")
    return src


def _serialize_ledger_files(db: Session, src: models.DataSource) -> dict:
    files = (db.query(models.LedgerFile).filter(models.LedgerFile.data_source_id == src.id)
             .order_by(models.LedgerFile.kind, models.LedgerFile.month).all())
    # Where the latest trial balance's account types come from, once the chart is applied.
    chart = next((f.rows_json for f in files if f.kind == "chart_of_accounts"), None)
    latest_tb = max((f for f in files if f.kind == "trial_balance"), key=lambda f: f.month, default=None)
    type_sources: dict = {}
    if latest_tb:
        typed, _ = LF.apply_chart(latest_tb.rows_json, chart)
        for a in typed:
            source = a.get("type_source") if a.get("account_type") else "unknown"
            type_sources[source or "unknown"] = type_sources.get(source or "unknown", 0) + 1
    return {
        "id": src.id, "name": src.name, "kind": src.kind,
        "files": [{"id": f.id, "kind": f.kind, "month": f.month, "filename": f.filename, "rows": f.row_count,
                   "sha256": f.sha256, "uploaded_by": engine._user_name(db, f.uploaded_by_user_id),
                   "uploaded_at": engine._iso(f.created_at)} for f in files],
        "trial_balance_months": [f.month for f in files if f.kind == "trial_balance"],
        "gl_months": [f.month for f in files if f.kind == "gl_detail"],
        "has_chart": chart is not None,
        "type_sources": type_sources,
    }


def _record_source(db, user, src, summary, **details):
    activity.record(db, org_id=user.org_id, event_type="close.ledger", result=activity.SUCCESS,
                    actor_type=activity.ACTOR_USER, actor_user_id=user.id, data_source_id=src.id,
                    connector_id=src.kind, summary=summary, details=details)


@router.post("/ledgers/file")
def create_file_ledger(body: FileLedgerCreate, db: Session = Depends(get_db),
                       user: models.User = Depends(get_current_user)):
    """A ledger made of the customer's own trial balance and GL exports."""
    src = models.DataSource(org_id=user.org_id, name=body.name.strip(), kind="ledger_file", status="connected",
                            config_json={"currency": (body.currency or "").upper() or None})
    db.add(src)
    db.flush()
    _record_source(db, user, src, f"Added '{src.name}', a ledger from uploaded files.")
    db.commit()
    return _serialize_ledger_files(db, src)


@router.get("/ledgers/{source_id}/files")
def list_ledger_files(source_id: int, db: Session = Depends(get_db), user: models.User = Depends(get_current_user)):
    return _serialize_ledger_files(db, _ledger_source(db, user, source_id))


@router.get("/ledgers/templates/{kind}")
def ledger_template(kind: LedgerFileKind, user: models.User = Depends(get_current_user)):
    body = {"trial_balance": LF.TB_TEMPLATE, "gl_detail": LF.GL_TEMPLATE, "chart_of_accounts": LF.CHART_TEMPLATE}[kind]
    return Response(content=body, media_type="text/csv",
                    headers={"Content-Disposition": f'attachment; filename="sidwell-{kind.replace("_", "-")}-template.csv"'})


@router.post("/ledgers/{source_id}/files/{kind}")
def upload_ledger_file(source_id: int, kind: LedgerFileKind, file: UploadFile = File(...),
                       mapping: Optional[str] = Form(None), month: Optional[str] = Form(None),
                       save: bool = Form(False), db: Session = Depends(get_db),
                       user: models.User = Depends(get_current_user)):
    """Preview (save=false) or store (save=true) a trial balance, a GL detail
    export or the chart of accounts. A trial balance needs the month end it's
    at; GL lines are stored by the month they fall in, replacing any earlier
    upload for those months; a new chart of accounts replaces the old one."""
    src = _ledger_source(db, user, source_id)
    content = _read_capped(file)
    filename = file.filename or "upload"
    existing = db.query(models.LedgerFile).filter(models.LedgerFile.data_source_id == src.id).all()
    chart = next((f.rows_json for f in existing if f.kind == "chart_of_accounts"), None)
    try:
        if kind == "chart_of_accounts":
            month = LF.CHART_MONTH
            parsed = LF.parse_chart_of_accounts(content, filename, _mapping(mapping))
            if parsed.get("accounts"):
                tbs = [f for f in existing if f.kind == "trial_balance"]
                if tbs:
                    latest = max(tbs, key=lambda f: f.month).rows_json
                    untyped = [a for a in latest if a.get("type_source") != "file"]
                    typed, applied = LF.apply_chart(untyped, parsed["accounts"])
                    parsed["summary"]["tb_accounts_typed"] = applied
                    parsed["summary"]["tb_accounts_needing_type"] = len(untyped)
                    missing = [a["name"] for a in typed if a.get("type_source") != "chart"]
                    if missing:
                        shown = ", ".join(missing[:4]) + ("…" if len(missing) > 4 else "")
                        parsed["issues"].append({"level": "warning", "message": (
                            f"{len(missing)} trial balance account{'s' if len(missing) != 1 else ''} aren't in this "
                            f"chart by number or name ({shown}); they keep their guessed type.")})
        elif kind == "trial_balance":
            if not month or not re.fullmatch(r"\d{4}-\d{2}", month):
                raise HTTPException(status_code=400, detail="Say which month end this trial balance is at (YYYY-MM).")
            engine.parse_month(month)
            parsed = LF.parse_trial_balance(content, filename, _mapping(mapping), chart=chart)
        else:
            accounts = {}
            for f in sorted((f for f in existing if f.kind == "trial_balance"), key=lambda f: f.month):
                for a in f.rows_json:
                    accounts[a["id"]] = a
            typed, _ = LF.apply_chart(list(accounts.values()), chart)
            parsed = LF.parse_gl_detail(content, filename, typed, _mapping(mapping))
            if not accounts:
                parsed["issues"].append({"level": "warning", "message": (
                    "There's no trial balance on file yet, so no account has a type. Upload a trial balance "
                    "first (or after) so the P&L and the bank match know which account is which.")})
    except U.UploadError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except engine.CloseError as e:
        raise HTTPException(status_code=400, detail=str(e))

    ok = not any(i["level"] == "error" for i in parsed["issues"])
    preview = {k: v for k, v in parsed.items() if k not in ("accounts", "lines")}
    preview.update(filename=filename, ok=ok, kind=kind, month=month)
    if kind == "gl_detail" and parsed.get("months"):
        on_file = {f.month for f in existing if f.kind == "gl_detail"}
        preview["replaces_months"] = [m for m in parsed["months"] if m in on_file]
    if kind in ("trial_balance", "chart_of_accounts"):
        preview["replaces_months"] = [month] if any(f.kind == kind and f.month == month for f in existing) else []
    if kind == "chart_of_accounts":
        preview["month"] = None
        preview["replaces_chart"] = bool(preview.pop("replaces_months"))
    if not save:
        return {"saved": False, "preview": preview}
    if not ok:
        raise HTTPException(status_code=400, detail=" ".join(i["message"] for i in parsed["issues"] if i["level"] == "error"))

    sha = U.file_fingerprint(content)
    if kind == "trial_balance":
        batches = {month: [{k: a[k] for k in ("id", "number", "name", "account_type", "balance", "type_source")}
                           for a in parsed["accounts"]]}
    elif kind == "chart_of_accounts":
        batches = {month: parsed["accounts"]}
    else:
        batches = {}
        for line in parsed["lines"]:
            batches.setdefault(line["txn_date"][:7], []).append(line)
    for m, rows in batches.items():
        db.query(models.LedgerFile).filter_by(data_source_id=src.id, kind=kind, month=m).delete()
        db.add(models.LedgerFile(org_id=user.org_id, data_source_id=src.id, kind=kind, month=m, filename=filename,
                                 sha256=sha, row_count=len(rows), rows_json=rows, uploaded_by_user_id=user.id))
    what = ("trial balance at " + month if kind == "trial_balance" else "chart of accounts"
            if kind == "chart_of_accounts" else f"GL detail for {', '.join(sorted(batches))}")
    _record_source(db, user, src, f"Uploaded {filename} as the {what}.", filename=filename, sha256=sha, kind=kind)
    db.commit()
    return {"saved": True, "ledger": _serialize_ledger_files(db, src)}


@router.delete("/ledgers/{source_id}/files/{file_id}")
def delete_ledger_file(source_id: int, file_id: int, db: Session = Depends(get_db),
                       user: models.User = Depends(get_current_user)):
    src = _ledger_source(db, user, source_id)
    f = db.get(models.LedgerFile, file_id)
    if not f or f.data_source_id != src.id:
        raise HTTPException(status_code=404, detail="File not found")
    _record_source(db, user, src, f"Removed {f.filename} ({f.kind.replace('_', ' ')}{', ' + f.month if f.month else ''}).",
                   kind=f.kind)
    db.delete(f)
    db.commit()
    return _serialize_ledger_files(db, src)


@router.post("/ledgers/netsuite")
def connect_netsuite(body: NetSuiteCreate, db: Session = Depends(get_db),
                     user: models.User = Depends(get_current_user)):
    """Connect a NetSuite account with token-based authentication (read-only).
    The connection is tested before it's kept; the four credentials are
    encrypted at rest and never returned."""
    creds = {k: getattr(body, k).strip() for k in ("consumer_key", "consumer_secret", "token_id", "token_secret")}
    config = {"account_id": body.account_id.strip(), "subsidiary_id": body.subsidiary_id,
              "accounting_book_id": body.accounting_book_id}
    src = models.DataSource(org_id=user.org_id, name=body.name.strip() or "NetSuite", kind="netsuite",
                            config_json=config, secret_ciphertext=encrypt(json.dumps(creds)), status="unverified")
    result = netsuite_connector(src).test_connection()
    if not result.ok:
        raise HTTPException(status_code=400, detail=f"Couldn't connect to NetSuite: {redact_secrets(result.message)}")
    src.status, src.status_detail, src.last_tested_at = "connected", result.message, datetime.utcnow()
    db.add(src)
    db.flush()
    _record_source(db, user, src, f"Connected NetSuite account {config['account_id']} (read-only).")
    db.commit()
    return {"id": src.id, "name": src.name, "kind": src.kind, "status": src.status, "message": result.message}


_ID = r"^[A-Za-z0-9_.\-]{1,80}$"
_GUID = r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
_FY = Field(1, ge=1, le=12)


class SageIntacctCreate(BaseModel):
    name: str = Field("Sage Intacct", max_length=100)
    sender_id: str = Field(..., pattern=_ID)
    sender_password: str = Field(..., min_length=1, max_length=200)
    company_id: str = Field(..., pattern=_ID)
    user_id: str = Field(..., pattern=_ID)
    user_password: str = Field(..., min_length=1, max_length=200)
    entity_id: Optional[str] = Field(None, pattern=_ID)
    fiscal_year_start_month: int = _FY


class BusinessCentralCreate(BaseModel):
    name: str = Field("Business Central", max_length=100)
    tenant_id: str = Field(..., pattern=r"^[A-Za-z0-9.\-]{3,100}$")
    client_id: str = Field(..., pattern=_GUID)
    client_secret: str = Field(..., min_length=10, max_length=200)
    environment: str = Field("Production", pattern=r"^[A-Za-z0-9_\-]{1,50}$")
    company_id: str = Field(..., pattern=_GUID)
    fiscal_year_start_month: int = _FY


class SapBusinessOneCreate(BaseModel):
    name: str = Field("SAP Business One", max_length=100)
    service_layer_url: str = Field(..., max_length=300)
    company_db: str = Field(..., pattern=_ID)
    username: str = Field(..., min_length=1, max_length=100)
    password: str = Field(..., min_length=1, max_length=200)


class SapS4HanaCreate(BaseModel):
    name: str = Field("SAP S/4HANA", max_length=100)
    host_url: str = Field(..., max_length=300)
    username: str = Field(..., min_length=1, max_length=100)
    password: str = Field(..., min_length=1, max_length=200)
    company_code: str = Field(..., pattern=r"^[A-Za-z0-9]{1,4}$")
    chart_of_accounts: str = Field("YCOA", pattern=r"^[A-Za-z0-9]{1,4}$")
    ledger: str = Field("0L", pattern=r"^[A-Za-z0-9]{1,2}$")
    fiscal_year_start_month: int = _FY


# kind -> (label, request fields stored encrypted, how the saved connection describes itself)
_ERP = {
    "sage_intacct": ("Sage Intacct", ("sender_password", "user_password"), lambda c: f"company {c['company_id']}"),
    "business_central": ("Business Central", ("client_secret",), lambda c: f"environment {c['environment']}"),
    "sap_business_one": ("SAP Business One", ("password",), lambda c: f"company {c['company_db']}"),
    "sap_s4hana": ("SAP S/4HANA", ("password",), lambda c: f"company code {c['company_code']}"),
}


def _connect_erp(kind: str, body: BaseModel, db: Session, user: models.User) -> dict:
    """Test an ERP connection before keeping it. Secrets are encrypted at rest
    and never returned; everything else is kept as plain config."""
    from app.connectors.erp_common import ErpError
    from app.connectors.factory import ERP_BUILDERS

    label, secret_keys, describe = _ERP[kind]
    data = body.model_dump() if hasattr(body, "model_dump") else body.dict()
    name = (data.pop("name") or "").strip() or label
    secrets_ = {k: data.pop(k) for k in secret_keys}
    config = {k: (v.strip() if isinstance(v, str) else v) for k, v in data.items()}
    src = models.DataSource(org_id=user.org_id, name=name, kind=kind, config_json=config,
                            secret_ciphertext=encrypt(json.dumps(secrets_)), status="unverified")
    try:
        result = ERP_BUILDERS[kind](src).test_connection()
    except ErpError as e:
        raise HTTPException(status_code=400, detail=f"Couldn't connect to {label}: {redact_secrets(str(e))}")
    if not result.ok:
        raise HTTPException(status_code=400, detail=f"Couldn't connect to {label}: {redact_secrets(result.message)}")
    src.status, src.status_detail, src.last_tested_at = "connected", result.message, datetime.utcnow()
    db.add(src)
    db.flush()
    _record_source(db, user, src, f"Connected {label} {describe(config)} (read-only).")
    db.commit()
    return {"id": src.id, "name": src.name, "kind": src.kind, "status": src.status, "message": result.message}


@router.post("/ledgers/sage-intacct")
def connect_sage_intacct(body: SageIntacctCreate, db: Session = Depends(get_db),
                         user: models.User = Depends(get_current_user)):
    return _connect_erp("sage_intacct", body, db, user)


@router.post("/ledgers/business-central")
def connect_business_central(body: BusinessCentralCreate, db: Session = Depends(get_db),
                             user: models.User = Depends(get_current_user)):
    return _connect_erp("business_central", body, db, user)


@router.post("/ledgers/sap-business-one")
def connect_sap_business_one(body: SapBusinessOneCreate, db: Session = Depends(get_db),
                             user: models.User = Depends(get_current_user)):
    return _connect_erp("sap_business_one", body, db, user)


@router.post("/ledgers/sap-s4hana")
def connect_sap_s4hana(body: SapS4HanaCreate, db: Session = Depends(get_db),
                       user: models.User = Depends(get_current_user)):
    return _connect_erp("sap_s4hana", body, db, user)


# --- close controls ------------------------------------------------------------------------

class PolicyUpdate(BaseModel):
    require_separate_approver: bool
    reason: Optional[str] = Field(None, max_length=1000)


@router.get("/policy")
def get_policy(db: Session = Depends(get_db), user: models.User = Depends(get_current_user)):
    return engine.close_policy(db, user.org_id)


@router.patch("/policy")
def update_policy(body: PolicyUpdate, db: Session = Depends(get_db), user: models.User = Depends(require_owner)):
    """Owner only. Turning separation of duties off needs a reason (a
    one-person finance team, say); it is logged and shown in every evidence pack."""
    reason = (body.reason or "").strip()
    if not body.require_separate_approver and len(reason) < 10:
        raise HTTPException(status_code=400, detail="Say why approval separation is being turned off (at least a sentence).")
    p = db.get(models.ClosePolicy, user.org_id) or models.ClosePolicy(org_id=user.org_id)
    p.require_separate_approver = body.require_separate_approver
    p.reason = None if body.require_separate_approver else reason
    p.updated_by_user_id, p.updated_at = user.id, datetime.utcnow()
    db.add(p)
    summary = ("Turned approval separation on: whoever runs a close can't approve it." if body.require_separate_approver
               else f"Turned approval separation off: {reason}")
    activity.record(db, org_id=user.org_id, event_type="close.policy", result=activity.SUCCESS,
                    actor_type=activity.ACTOR_USER, actor_user_id=user.id, summary=summary,
                    details={"require_separate_approver": body.require_separate_approver})
    db.commit()
    return engine.close_policy(db, user.org_id)


@router.patch("/exceptions/{exception_id}")
def update_exception(exception_id: int, body: ExceptionUpdate, db: Session = Depends(get_db),
                     user: models.User = Depends(get_current_user)):
    e = db.get(models.CloseException, exception_id)
    if not e or e.org_id != user.org_id:
        raise HTTPException(status_code=404, detail="Exception not found")
    p = db.get(models.ClosePeriod, e.period_id)
    _editable(p)
    if body.note is not None:
        e.note = body.note.strip() or None
    if body.status is not None:
        if body.status != "open" and not (e.note or "").strip():
            raise HTTPException(status_code=400, detail="Add a note saying why before clearing an exception.")
        e.status = body.status
        e.decided_by_user_id, e.decided_at = (user.id, datetime.utcnow()) if body.status != "open" else (None, None)
    label = {"open": "reopened", "known_item": "marked as a known item", "resolved": "resolved"}.get(e.status, e.status)
    _record(db, user, p, "close.exception", f"Exception {label}: {e.title}", exception_id=e.id)
    db.commit()
    return engine.serialize_exception(db, e)


@router.patch("/variances/{variance_id}")
def update_variance(variance_id: int, body: VarianceUpdate, db: Session = Depends(get_db),
                    user: models.User = Depends(get_current_user)):
    v = db.get(models.CloseVarianceLine, variance_id)
    if not v or v.org_id != user.org_id:
        raise HTTPException(status_code=404, detail="Variance line not found")
    p = db.get(models.ClosePeriod, v.period_id)
    _editable(p)
    if body.owner_comment is not None:
        v.owner_comment = body.owner_comment.strip() or None
        _record(db, user, p, "close.comment", f"Commented on {v.account_name}.", variance_id=v.id)
    if body.status == "approved" and body.status != v.status:
        conflict = engine.approval_conflict(db, p, user)
        if conflict:
            raise HTTPException(status_code=403, detail=conflict)
    if body.status is not None and body.status != v.status:
        v.status = body.status
        v.approved_by_user_id, v.approved_at = (user.id, datetime.utcnow()) if body.status == "approved" else (None, None)
        verb = "Approved" if body.status == "approved" else "Withdrew approval for"
        _record(db, user, p, "close.variance", f"{verb} the {v.account_name} variance.", variance_id=v.id)
    db.commit()
    return engine.serialize_variance(db, v)

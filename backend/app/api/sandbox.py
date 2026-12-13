"""/api/sandbox: the guided quarter review.

Sample-company sessions need no sign-in (rate-limited per IP). Sessions on
the user's own files, or on a ledger pulled from a connected system, need
sign-in and belong to whoever created them. Sessions live in
app/sandbox/store.py; the only database read is the connected ledger's
credentials, to pull it.

Uploads must be masked in the browser first (premasked): this API never
receives a file with real names in it, and refuses one with 422.
"""
from __future__ import annotations
from fastapi.concurrency import run_in_threadpool

import json
from typing import Dict, List, Literal, Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.core.auth import AuthenticatedUser, get_current_user, get_optional_current_user
from app.core.config import settings
from app.core.rate_limit import check_rate_limit
from app.db import models
from app.db.session import get_db
from app.sandbox import connect, pipeline, sample, store
from app.sandbox import scrub as masking

router = APIRouter(prefix="/api/sandbox", tags=["sandbox"])

LOCAL_DEV_UID = "local-dev-user"
SAMPLE_SESSIONS_PER_MINUTE = 10
CALLS_PER_SESSION_PER_MINUTE = 240


class NewSession(BaseModel):
    source: str = Field("sample", pattern="^(sample|upload)$")
    quarter: Optional[str] = None


class FromLedger(BaseModel):
    data_source_id: int
    quarter: Optional[str] = None


LEDGER_KINDS = ("quickbooks", "netsuite", "xero", "sage_intacct", "business_central", "sap_business_one",
                "sap_s4hana", "ledger_file")
KIND_NAMES = {"quickbooks": "QuickBooks", "netsuite": "NetSuite", "xero": "Xero", "sage_intacct": "Sage Intacct",
              "business_central": "Business Central", "sap_business_one": "SAP Business One",
              "sap_s4hana": "SAP S/4HANA", "ledger_file": "Saved ledger files"}


class Sensitive(BaseModel):
    sensitive: List[str] = []


class ContextIn(BaseModel):
    answers: Dict[str, str]


class RuleIn(BaseModel):
    params: Dict[str, float]


class AiIn(BaseModel):
    enabled: bool


class SignoffIn(BaseModel):
    key: str
    note: str = ""


class ActionIn(BaseModel):
    kind: Literal["flag", "tieout"]
    id: str = Field(..., max_length=2000)
    status: Literal["open", "investigating", "explained", "needs_adjustment"]
    note: str = Field("", max_length=2000)


class TxnQuery(BaseModel):
    txn_ids: List[str] = []
    bank_ids: List[str] = []


def _uid(user: Optional[AuthenticatedUser]) -> Optional[str]:
    if user:
        return user.uid
    return LOCAL_DEV_UID if settings.AUTH_OPTIONAL else None


def _who(user: Optional[AuthenticatedUser]) -> str:
    if user:
        return user.name or user.email or "Signed-in user"
    return "Demo reviewer"


def _expired() -> HTTPException:
    return HTTPException(status_code=410, detail={
        "code": "session_expired",
        "message": "Session expired. Your data was deleted. Reload the sample company or upload again."})


def _session(sid: str, user: Optional[AuthenticatedUser]) -> store.SandboxSession:
    try:
        s = store.get(sid)
    except store.SessionExpired:
        raise _expired()
    if s.source in ("upload", "connection"):
        uid = _uid(user)
        if uid is None:
            raise HTTPException(status_code=401, detail="Sign in to work with your own files.")
        if uid != s.owner_uid:
            raise _expired()  # don't confirm someone else's session exists
    check_rate_limit(f"sandbox-session:{sid}", CALLS_PER_SESSION_PER_MINUTE)
    return s


def _step(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except pipeline.MaskingRequired as e:
        raise HTTPException(status_code=422, detail={"code": "masking_required", "message": str(e)})
    except pipeline.StepError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.get("/masking-rules")
def masking_rules():
    """What the browser needs to mask files exactly as the server would:
    which column is which, the personal-data patterns, and the token format."""
    return masking.masking_rules()


@router.get("/ledgers")
def ledgers(db: Session = Depends(get_db), user: models.User = Depends(get_current_user)):
    """Connected ledgers this user's organisation can pull a quarter from."""
    rows = (db.query(models.DataSource)
            .filter(models.DataSource.org_id == user.org_id, models.DataSource.kind.in_(LEDGER_KINDS))
            .order_by(models.DataSource.id).all())
    return [{"id": d.id, "name": d.name, "kind": d.kind, "kind_name": KIND_NAMES.get(d.kind, d.kind),
             "status": d.status} for d in rows]


@router.post("/sessions/from-ledger")
async def create_from_ledger(body: FromLedger, db: Session = Depends(get_db),
                             user: models.User = Depends(get_current_user)):
    """A session whose general ledger is pulled from a connected system. The
    connector returns real names, so the server masks them straight away,
    before anything is stored, and returns the name list once so this
    browser can show real names. The server keeps no copy of that list."""
    from app.connectors.factory import get_connector
    src = db.get(models.DataSource, body.data_source_id)
    if not src or src.org_id != user.org_id or src.kind not in LEDGER_KINDS:
        raise HTTPException(status_code=404, detail="Connected ledger not found.")
    quarter = body.quarter or sample.QUARTER
    try:
        conn = get_connector(src)
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"Couldn't open {src.name}: {e}")
    source_name = f"{KIND_NAMES.get(src.kind, src.kind)} ({src.name})"
    try:
        gl, issues, preview = await run_in_threadpool(connect.pull_gl, conn, quarter, source_name)
    except connect.PullError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"Couldn't read the ledger: {e}")
    s = store.create("connection", quarter, user.firebase_uid)
    with s.lock:
        mapping = pipeline.add_pulled_gl(s, gl, issues, preview, source_name, by=user.name or user.email or "")
        out = pipeline.state(s)
    # Sent once, to this browser only; dropped here when the request ends.
    out["names"] = mapping
    return out


@router.post("/sessions")
def create_session(body: NewSession, request: Request,
                   user: Optional[AuthenticatedUser] = Depends(get_optional_current_user)):
    if body.source == "upload":
        uid = _uid(user)
        if uid is None:
            raise HTTPException(status_code=401, detail="Sign in to upload your own files. "
                                                        "The sample company works without signing in.")
        s = store.create("upload", body.quarter or sample.QUARTER, uid)
        return pipeline.state(s)
    ip = request.client.host if request.client else "unknown"
    check_rate_limit(f"sandbox-sample:{ip}", SAMPLE_SESSIONS_PER_MINUTE)
    s = store.create("sample", sample.QUARTER, _uid(user))
    with s.lock:
        pipeline.load_sample(s, by=_who(user))
        return pipeline.state(s)


@router.get("/sessions/{sid}")
def get_session(sid: str, user: Optional[AuthenticatedUser] = Depends(get_optional_current_user)):
    s = _session(sid, user)
    with s.lock:
        return pipeline.state(s)


@router.delete("/sessions/{sid}")
def end_session(sid: str, user: Optional[AuthenticatedUser] = Depends(get_optional_current_user)):
    try:
        _session(sid, user)
    except HTTPException as e:
        if e.status_code == 410:
            return {"ended": True}
        raise
    store.end(sid)
    return {"ended": True}


@router.post("/sessions/{sid}/files/{kind}")
async def upload_file(sid: str, kind: str, file: UploadFile = File(...),
                      premasked: bool = Form(False), original_sha256: str = Form(""),
                      mask_counts: str = Form("{}"), append: bool = Form(False),
                      user: Optional[AuthenticatedUser] = Depends(get_optional_current_user)):
    s = _session(sid, user)
    if s.source == "sample":
        raise HTTPException(status_code=403, detail="The sample company's files are fixed. "
                                                    "Sign in and start a new review to upload your own.")
    if s.source == "connection" and kind == "gl":
        raise HTTPException(status_code=400, detail="This review's ledger comes from the connected system.")
    if not premasked:
        raise HTTPException(status_code=422, detail={
            "code": "masking_required",
            "message": "Files must be masked in your browser before upload. Nothing was kept."})
    try:
        counts = json.loads(mask_counts or "{}")
    except ValueError:
        counts = {}
    content = await file.read(store.MAX_FILE_BYTES + 1)

    def _add():
        with s.lock:
            _step(pipeline.add_file, s, kind, file.filename or kind, content, by=_who(user), premasked=True,
                  mask_counts=counts if isinstance(counts, dict) else {}, original_sha256=original_sha256[:64],
                  append=append)
            return pipeline.state(s)

    # Parsing runs, and the session lock is waited on, off the event loop.
    return await run_in_threadpool(_add)


@router.post("/sessions/{sid}/scrub/preview")
def scrub_preview(sid: str, body: Sensitive, user: Optional[AuthenticatedUser] = Depends(get_optional_current_user)):
    s = _session(sid, user)
    with s.lock:
        return _step(pipeline.scrub_preview, s, body.sensitive)


@router.post("/sessions/{sid}/scrub")
def scrub(sid: str, body: Sensitive, user: Optional[AuthenticatedUser] = Depends(get_optional_current_user)):
    s = _session(sid, user)
    with s.lock:
        _step(pipeline.apply_scrub, s, body.sensitive, by=_who(user))
        return pipeline.state(s)


@router.put("/sessions/{sid}/context")
def save_context(sid: str, body: ContextIn, user: Optional[AuthenticatedUser] = Depends(get_optional_current_user)):
    s = _session(sid, user)
    with s.lock:
        _step(pipeline.save_context, s, body.answers, by=_who(user))
        return pipeline.state(s)


@router.post("/sessions/{sid}/run")
def run(sid: str, user: Optional[AuthenticatedUser] = Depends(get_optional_current_user)):
    s = _session(sid, user)
    with s.lock:
        _step(pipeline.run, s, by=_who(user))
        return pipeline.state(s)


@router.patch("/sessions/{sid}/rules/{rule_id}")
def set_rule(sid: str, rule_id: str, body: RuleIn,
             user: Optional[AuthenticatedUser] = Depends(get_optional_current_user)):
    s = _session(sid, user)
    with s.lock:
        _step(pipeline.set_rule, s, rule_id, body.params, by=_who(user))
        return pipeline.state(s)


@router.get("/sessions/{sid}/ai-payload")
def ai_payload(sid: str, user: Optional[AuthenticatedUser] = Depends(get_optional_current_user)):
    s = _session(sid, user)
    with s.lock:
        return _step(pipeline.ai_payload, s)


@router.patch("/sessions/{sid}/ai")
def set_ai(sid: str, body: AiIn, user: Optional[AuthenticatedUser] = Depends(get_optional_current_user)):
    s = _session(sid, user)
    with s.lock:
        _step(pipeline.set_ai, s, body.enabled, by=_who(user))
        return pipeline.state(s)


@router.post("/sessions/{sid}/signoff")
def sign_off(sid: str, body: SignoffIn, user: Optional[AuthenticatedUser] = Depends(get_optional_current_user)):
    s = _session(sid, user)
    with s.lock:
        _step(pipeline.sign_off, s, body.key, _who(user), body.note)
        return pipeline.state(s)


@router.post("/sessions/{sid}/actions")
def set_action(sid: str, body: ActionIn, user: Optional[AuthenticatedUser] = Depends(get_optional_current_user)):
    s = _session(sid, user)
    with s.lock:
        _step(pipeline.set_action, s, body.kind, body.id, body.status, body.note, _who(user))
        return pipeline.state(s)


@router.post("/sessions/{sid}/transactions")
def transactions(sid: str, body: TxnQuery, user: Optional[AuthenticatedUser] = Depends(get_optional_current_user)):
    s = _session(sid, user)
    with s.lock:
        return pipeline.transactions(s, body.txn_ids, body.bank_ids)


@router.post("/sessions/{sid}/export")
def export(sid: str, user: Optional[AuthenticatedUser] = Depends(get_optional_current_user)):
    s = _session(sid, user)
    with s.lock:
        pipeline.log_export(s, by=_who(user))
        return pipeline.state(s)

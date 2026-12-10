"""/api/sandbox: the guided quarter review.

Sample-company sessions need no sign-in (rate-limited per IP). Sessions on
the user's own files need sign-in and belong to whoever created them. Nothing
here touches the database: sessions live in app/sandbox/store.py.
"""
from __future__ import annotations
from fastapi.concurrency import run_in_threadpool

from typing import Dict, List, Optional

from fastapi import APIRouter, Depends, File, HTTPException, Request, UploadFile
from pydantic import BaseModel, Field

from app.core.auth import AuthenticatedUser, get_optional_current_user
from app.core.config import settings
from app.core.rate_limit import check_rate_limit
from app.sandbox import pipeline, sample, store

router = APIRouter(prefix="/api/sandbox", tags=["sandbox"])

LOCAL_DEV_UID = "local-dev-user"
SAMPLE_SESSIONS_PER_MINUTE = 10
CALLS_PER_SESSION_PER_MINUTE = 240


class NewSession(BaseModel):
    source: str = Field("sample", pattern="^(sample|upload)$")
    quarter: Optional[str] = None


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
    if s.source == "upload":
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
    except pipeline.StepError as e:
        raise HTTPException(status_code=400, detail=str(e))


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
                      user: Optional[AuthenticatedUser] = Depends(get_optional_current_user)):
    s = _session(sid, user)
    if s.source != "upload":
        raise HTTPException(status_code=403, detail="The sample company's files are fixed. "
                                                    "Sign in and start a new review to upload your own.")
    content = await file.read(store.MAX_FILE_BYTES + 1)

    def _add():
        with s.lock:
            _step(pipeline.add_file, s, kind, file.filename or kind, content, by=_who(user))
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

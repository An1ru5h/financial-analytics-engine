import json
import re
import asyncio
import logging
import threading
import time
from datetime import datetime
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field, field_validator
from sqlalchemy.orm import Session

from app.db import models
from app.db.session import SessionLocal, get_db
from app.core import llm
from app.core.auth import get_current_user
from app.core.config import settings
from app.core.rate_limit import check_rate_limit
from app.engine.events import DONE, NULL, STARTED, EventSink
from app.engine.orchestrator import Orchestrator
from app.engine.resolver import get_dataset_context

logger = logging.getLogger("sidwell.chat")

router = APIRouter(prefix="/api/chat", tags=["chat"])


MAX_MESSAGE_LENGTH = 4000


class ChatRequest(BaseModel):
    message: str = Field(..., min_length=1, max_length=MAX_MESSAGE_LENGTH)
    session_id: str = Field(default="default", max_length=128)
    dataset_id: Optional[int] = None

    @field_validator("message")
    @classmethod
    def _non_blank(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("message cannot be blank")
        return v


def _persist(db: Session, user: models.User, req: ChatRequest, result: dict,
             interrupted: bool = False):
    """Record the turn.

    The transcript is committed on its own, before the conversation metadata,
    and the two are deliberately not in one transaction. Conversation.id is a
    global primary key holding a client-supplied session_id that defaults to
    "default", so two organisations using the same session id collide on
    insert. That used to roll back the whole transaction and take the
    transcript with it -- and because the failure is caught and logged rather
    than raised, the user simply lost their history with no sign that anything
    had gone wrong. The transcript is the part that matters, so it is no longer
    hostage to the metadata row. (The collision itself wants a composite
    (org_id, id) key, which is a migration.)
    """
    now = datetime.utcnow()
    try:
        db.add(
            models.ChatMessageRow(
                org_id=user.org_id, user_id=user.id, session_id=req.session_id,
                role="user", content=req.message, created_at=now,
            )
        )
        db.add(
            models.ChatMessageRow(
                org_id=user.org_id, user_id=user.id, session_id=req.session_id,
                role="assistant", content=result.get("text", ""), created_at=now,
                payload_json={
                    "data": result.get("data"),
                    "plan": result.get("plan"),
                    "pushdown_sql": result.get("pushdown_sql"),
                    "audit_metadata": result.get("audit_metadata"),
                    "dataset_id": req.dataset_id,
                    # Only set when the answer was cut short, so history
                    # never replays a truncated answer as a complete one.
                    **({"interrupted": True} if interrupted else {}),
                },
            )
        )
        db.commit()
    except Exception:
        db.rollback()
        logger.exception("Failed to persist chat message for org_id=%s session_id=%s",
                         user.org_id, req.session_id)
        return

    try:
        conv = (
            db.query(models.Conversation)
            .filter(
                models.Conversation.id == req.session_id,
                models.Conversation.org_id == user.org_id,
            )
            .first()
        )
        if not conv:
            title = req.message.strip().replace("\n", " ")[:60] or "New Analysis"
            db.add(
                models.Conversation(
                    id=req.session_id,
                    org_id=user.org_id,
                    user_id=user.id,
                    title=title,
                    is_archived=False,
                    created_at=now,
                    updated_at=now,
                )
            )
        else:
            conv.updated_at = now
        db.commit()
    except Exception:
        db.rollback()
        logger.exception(
            "Kept the transcript but could not record conversation metadata for "
            "org_id=%s session_id=%s (is the session id already taken by another "
            "organisation?)", user.org_id, req.session_id,
        )


def _load_history(
    db: Session, user: models.User, req: ChatRequest, limit: int = 6
) -> list[dict]:
    """Return the last `limit` messages for this session as plain dicts.

    Only user turns carry useful context for the planner; assistant turns are
    long narratives the planner model doesn't need. We include both roles so
    the planner can see what was asked AND what was answered, but we cap
    assistant content at 300 chars to keep the prompt small.
    """
    rows = (
        db.query(models.ChatMessageRow)
        .filter(
            models.ChatMessageRow.org_id == user.org_id,
            models.ChatMessageRow.session_id == req.session_id,
        )
        .order_by(models.ChatMessageRow.id.desc())
        .limit(limit)
        .all()
    )
    rows.reverse()
    out = []
    for r in rows:
        content = r.content or ""
        if r.role == "assistant":
            content = content[:300] + ("…" if len(content) > 300 else "")
            # The prose alone lost the previous answer's filters: "what is the %
            # increase from September to October?" after a COGS-by-month answer
            # was planned with no account filter and no dates. The plan that was
            # actually run says exactly what "it" and "that" refer to.
            plan = (r.payload_json or {}).get("plan") if isinstance(r.payload_json, dict) else None
            if isinstance(plan, dict):
                used = {k: v for k, v in plan.items()
                        if k in ("analysis", "measure", "group_by", "date_field", "period", "filters") and v}
                if used:
                    content = f"[Plan used for this answer: {json.dumps(used, default=str)}]\n{content}"
        out.append({"role": r.role, "content": content})
    return out


# A question that names a document is about the document, not the ledger.
_DOC_REFERENCE = re.compile(
    r"\b(board (note|paper|pack|minutes|report)s?|minutes|documents?|contracts?|polic(y|ies)|"
    r"agreements?|letters?|the note|uploaded (file|note|pdf)|pdf|according to)\b", re.I)


def _route(
    db: Session, user: models.User, req: ChatRequest, events: EventSink = NULL
) -> tuple[dict, Optional[str]]:
    """Answer the question, returning (result, dataset_label).

    Priority (no dataset_id selected):
      1. Journal entry draft — "draft a JE to accrue..." produces lines, posts nothing
      2. Close period — catches exception/variance/bank-rec/approval questions
      3. Consolidation — catches intercompany/translation/group-TB questions
      4. Dataset engine (SQL + freeform + document RAG)

    The specific answerers run first because each one owns a vocabulary the
    dataset engine would otherwise try, and fail, to turn into SQL.
    """
    # Which answerer owns the question is a real fact, not a guess: each one
    # returns a result or None, so `tried` records what was genuinely attempted
    # and `answered_by` who actually claimed it.
    events.stage("routing", STARTED)
    tried = []

    # These three run whatever dataset is selected. The UI nearly always sends
    # one, so behind `dataset_id is None` they were unreachable from the app:
    # "open the Data sources tab" was answered as a row count, a question about
    # the board note was answered from the GL, and "draft a JE" got a template.
    from app.engine.app_actions import try_answer as action_try_answer
    tried.append("app_action")
    act = action_try_answer(req.message)
    if act:
        events.stage("routing", DONE, detail={"tried": tried, "answered_by": "app_action"})
        return act, None

    from app.engine.je_draft import try_answer as je_try_answer
    tried.append("journal_entry")
    try:
        je = je_try_answer(db, user, req.message)
    except Exception:
        logger.exception("Journal entry draft failed for org_id=%s", user.org_id)
        je = None
    if je:
        events.stage("routing", DONE,
                     detail={"tried": tried, "answered_by": "journal_entry"})
        return je, None

    if _DOC_REFERENCE.search(req.message) and db.query(models.Document.id).filter(
            models.Document.org_id == user.org_id).first():
        tried.append("documents")
        doc_ans = Orchestrator(db, events=events)._run_rag(req.message, user.org_id)
        if doc_ans:
            events.stage("routing", DONE, detail={"tried": tried, "answered_by": "documents"})
            return doc_ans, None

    if req.dataset_id is None:
        from app.close.ask import try_answer as close_try_answer
        tried.append("close")
        try:
            close_ans = close_try_answer(db, user, req.message)
        except Exception:
            logger.exception("Close answer failed for org_id=%s", user.org_id)
            close_ans = None
        if close_ans:
            events.stage("routing", DONE, detail={"tried": tried, "answered_by": "close"})
            return close_ans, None

        from app.consolidation.ask import try_answer
        tried.append("consolidation")
        try:
            cons = try_answer(db, user, req.message)
        except Exception:
            logger.exception("Consolidation answer failed for org_id=%s", user.org_id)
            cons = None
        if cons:
            events.stage("routing", DONE,
                         detail={"tried": tried, "answered_by": "consolidation"})
            return cons, None
    tried.append("dataset_engine")
    events.stage("routing", DONE, detail={"tried": tried, "answered_by": "dataset_engine"})

    events.stage("resolving", STARTED)
    try:
        ctx = get_dataset_context(db, user.org_id, req.dataset_id)
    except ValueError as e:
        # A dataset the client still remembers but the org no longer has:
        # a deleted dataset, or a selection carried over from another
        # organisation. The code lets the client drop its stale selection
        # and ask again against the default instead of dead-ending the
        # conversation, which is what it did before.
        logger.warning("Stale dataset reference org_id=%s dataset_id=%s", user.org_id, req.dataset_id)
        raise HTTPException(
            status_code=404,
            detail={"code": "dataset_not_found",
                    "message": "That dataset is no longer available in this workspace. "
                               "Ask again to use your default data, or pick another dataset."},
        )
    label = None if ctx is None else (
        "Sample Data" if ctx.is_legacy_financial else ctx.dataset.display_name
    )
    events.stage(
        "resolving", DONE,
        detail={
            "dataset": label,
            "source": None if ctx is None else ctx.data_source.name,
            "source_kind": None if ctx is None else ctx.data_source.kind,
        },
    )
    history = _load_history(db, user, req)
    try:
        return (
            Orchestrator(db, events=events).execute_and_explain(
                req.message, dataset_ctx=ctx, history=history
            ),
            label,
        )
    except Exception as exc:
        logger.exception("Chat orchestration failed for org_id=%s dataset_id=%s", user.org_id, req.dataset_id)
        raise _orchestration_http_error(exc)


def _orchestration_http_error(exc: Exception) -> HTTPException:
    """The HTTPException to raise for a failed analysis.

    "Please try again" is the right advice for a transient fault and the wrong
    advice for an exhausted provider account: no number of retries clears a
    402, so telling the user to retry sends them round a loop that cannot end.
    402 is passed through rather than collapsed into 502, which also makes the
    streaming path's `retryable = status >= 500` come out false by itself.
    """
    status, _ = llm._classify(exc)
    if status == "insufficient_credit":
        return HTTPException(
            status_code=402,
            detail="The AI provider account is out of credit, so the analysis could not run. "
                   "Retrying will not help until credit is added.",
        )
    return HTTPException(status_code=502, detail="Analysis failed — please try again in a moment.")


def _answer(
    db: Session, user: models.User, req: ChatRequest, events: EventSink = NULL
) -> dict:
    """Answer the question, packaging it as a document when one was asked for."""
    from app.engine import report

    wants_report = report.is_report_request(req.message)
    result, dataset_label = _route(db, user, req, events)
    if wants_report:
        org = db.query(models.Organization).filter(models.Organization.id == user.org_id).first()
        report.decorate(result, req.message, dataset_label, org.name if org else None)
    return result


@router.post("/message")
def send_message(
    req: ChatRequest,
    db: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    check_rate_limit(f"chat:{user.org_id}", settings.CHAT_RATE_LIMIT_PER_MINUTE)
    result = _answer(db, user, req)
    _persist(db, user, req, result)
    return result


# -- Streaming -------------------------------------------------------------
#
# The answer is produced by running the ordinary synchronous pipeline on a
# worker thread and forwarding what it reports into an asyncio queue. The
# pipeline stays synchronous deliberately: it interleaves blocking SQLAlchemy
# with blocking `requests` connector calls -- profiling a dataset reads the
# live source on every single question -- so making it async would move all of
# that onto the event loop. Deployments run one uvicorn worker, because the
# scheduler lives in-process, so that would stall every other request, health
# checks included.
#
# Which is exactly what this endpoint used to do. The previous version was
# `async def`, ran the whole pipeline inline on the event loop, and then faked
# streaming by splitting the finished answer on spaces and sleeping 15ms
# between words. Nothing streamed, and one request froze the worker. The
# frontend never called it, which is the only reason it never showed.
#
# So the async side now does almost nothing: drain a queue, send a keep-alive
# while the worker is busy, and notice when the reader goes away.

_STREAM_SLOTS = threading.Semaphore(settings.CHAT_STREAM_MAX_CONCURRENT)


class StreamCancelled(Exception):
    """The reader has gone. Unwind the worker at the next safe point."""


class _SseSink:
    """Forwards the engine's events to an asyncio queue.

    Every method here runs on the worker thread, so each hand-off goes through
    `loop.call_soon_threadsafe`: an asyncio.Queue is not thread-safe.
    """

    wants_tokens = True

    def __init__(self, loop, queue, cancelled):
        self._loop = loop
        self._queue = queue
        self._cancelled = cancelled
        # Kept so a cancelled turn can still be recorded as what it was -- a
        # partial answer -- rather than vanishing from the conversation.
        self.text_parts = []

    def _put(self, event: dict) -> None:
        # Cancellation is cooperative, and checked here because this is the one
        # place every event passes through.
        if self._cancelled.is_set():
            raise StreamCancelled()
        self._loop.call_soon_threadsafe(self._queue.put_nowait, event)

    def stage(self, key, status, label=None, detail=None, ms=None) -> None:
        event = {"type": "stage", "key": key, "status": status}
        if label is not None:
            event["label"] = label
        if detail is not None:
            event["detail"] = detail
        if ms is not None:
            event["ms"] = ms
        self._put(event)

    def token(self, text: str) -> None:
        self.text_parts.append(text)
        self._put({"type": "token", "content": text})

    def payload(self, type: str, **fields) -> None:
        self._put(dict(type=type, **fields))


def _frame(seq: int, event: dict) -> str:
    """One SSE frame. The id lets a client notice a gap.

    There is deliberately no Last-Event-ID resume: nothing in this pipeline is
    replayable, and offering resume would imply otherwise.
    """
    return "id: %d\ndata: %s\n\n" % (seq, json.dumps(event, default=str))


async def _stream_answer(request: Request, req: ChatRequest, user_id: int):
    loop = asyncio.get_running_loop()
    queue: asyncio.Queue = asyncio.Queue()
    cancelled = threading.Event()
    finished = object()

    def work():
        # A dedicated session, opened on this thread. The request-scoped
        # session from Depends(get_db) must not be used here: a SQLAlchemy
        # Session is not thread-safe, and this runs while the event loop is
        # still holding the response open.
        db = SessionLocal()
        sink = _SseSink(loop, queue, cancelled)
        result = None
        interrupted = False
        try:
            user = db.get(models.User, user_id)
            if user is None:
                sink.payload("error", code="unknown_user", retryable=False,
                             message="That sign-in is no longer valid. Please sign in again.")
                return
            result = _answer(db, user, req, events=sink)
            sink.payload(
                "done",
                text=result.get("text", ""),
                evidence=result.get("evidence"),
                used_fallback_plan=result.get("used_fallback_plan", False),
                # Repeated here so a client that ignored the earlier events
                # still ends up with everything.
                data=result.get("data"),
                plan=result.get("plan"),
                pushdown_sql=result.get("pushdown_sql"),
                audit_metadata=result.get("audit_metadata"),
            )
        except StreamCancelled:
            interrupted = True
            partial = "".join(sink.text_parts)
            if partial and result is None:
                result = {"text": partial}
        except HTTPException as e:
            detail = e.detail
            code, message = "request_failed", str(detail)
            retryable = e.status_code >= 500
            if isinstance(detail, dict):
                code = detail.get("code", code)
                message = detail.get("message", message)
                # A stale dataset is recoverable: the client clears the
                # selection and the same question runs on the default.
                retryable = detail.get("retryable", code == "dataset_not_found")
            try:
                sink.payload("error", code=code, message=message, retryable=retryable)
            except StreamCancelled:
                pass
        except Exception as exc:
            logger.exception("Streamed chat failed for user_id=%s", user_id)
            err = _orchestration_http_error(exc)
            try:
                sink.payload("error", code="analysis_failed",
                             retryable=err.status_code >= 500,
                             message=str(err.detail))
            except StreamCancelled:
                pass
        finally:
            if result is not None:
                u = db.get(models.User, user_id)
                if u is not None:
                    _persist(db, u, req, result, interrupted=interrupted)
            db.close()
            loop.call_soon_threadsafe(queue.put_nowait, finished)

    loop.run_in_executor(None, work)
    deadline = time.monotonic() + settings.CHAT_STREAM_BUDGET_SECONDS
    seq = 0
    try:
        while True:
            try:
                event = await asyncio.wait_for(
                    queue.get(), timeout=settings.CHAT_STREAM_PING_SECONDS
                )
            except asyncio.TimeoutError:
                # Starlette only learns of a disconnect when it writes, and a
                # long ledger read produces nothing to write, so the quiet
                # moments are exactly when this has to be checked.
                if await request.is_disconnected():
                    break
                if time.monotonic() > deadline:
                    seq += 1
                    yield _frame(seq, {
                        "type": "error", "code": "timeout", "retryable": True,
                        "message": "This question took too long and was stopped.",
                    })
                    seq += 1
                    yield _frame(seq, {"type": "done", "text": ""})
                    break
                yield ": ping\n\n"
                continue

            if event is finished:
                break
            seq += 1
            yield _frame(seq, event)
    finally:
        # The worker cannot be killed: a blocking connector call or an
        # in-flight completion runs to the end regardless, and that model call
        # is still billed. Setting this unwinds it at the next event boundary,
        # which is the most that can honestly be promised.
        cancelled.set()
        _STREAM_SLOTS.release()


@router.post("/stream")
async def stream_message(
    req: ChatRequest,
    request: Request,
    db: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    if not settings.CHAT_STREAMING_ENABLED:
        raise HTTPException(status_code=503,
                            detail="Streaming is turned off in this deployment.")

    # Checked before the response starts, so a breach is a real 429 the client
    # can tell apart from a 200 that happens to carry an error frame.
    check_rate_limit(f"chat:{user.org_id}", settings.CHAT_RATE_LIMIT_PER_MINUTE)

    if not _STREAM_SLOTS.acquire(blocking=False):
        raise HTTPException(
            status_code=503,
            detail="Too many answers are being written at once. Please try again in a moment.",
        )

    # Only plain values cross into the worker thread, never ORM instances.
    return StreamingResponse(
        _stream_answer(request, req, user.id),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache, no-transform",
            "X-Accel-Buffering": "no",
            "Connection": "keep-alive",
        },
    )


@router.get("/history")
def get_history(
    session_id: Optional[str] = None,
    limit: int = 100,
    db: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    q = db.query(models.ChatMessageRow).filter(models.ChatMessageRow.org_id == user.org_id)
    if session_id:
        q = q.filter(models.ChatMessageRow.session_id == session_id)
    rows = q.order_by(models.ChatMessageRow.id.desc()).limit(min(limit, 500)).all()
    rows.reverse()
    return [
        {
            "id": r.id,
            "session_id": r.session_id,
            "role": r.role,
            "content": r.content,
            "payload": r.payload_json,
            "created_at": r.created_at.isoformat() if r.created_at else None,
        }
        for r in rows
    ]


class CreateConversationRequest(BaseModel):
    id: str = Field(..., min_length=1, max_length=128)
    title: Optional[str] = Field(default="New Analysis", max_length=200)


class UpdateConversationRequest(BaseModel):
    title: Optional[str] = Field(default=None, max_length=200)
    is_archived: Optional[bool] = None


@router.get("/conversations")
def list_conversations(
    db: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    convs = (
        db.query(models.Conversation)
        .filter(models.Conversation.org_id == user.org_id)
        .order_by(models.Conversation.updated_at.desc())
        .all()
    )
    return [
        {
            "id": c.id,
            "title": c.title,
            "is_archived": c.is_archived,
            "created_at": c.created_at.isoformat() if c.created_at else None,
            "updated_at": c.updated_at.isoformat() if c.updated_at else None,
        }
        for c in convs
    ]


@router.post("/conversations")
def create_conversation(
    req: CreateConversationRequest,
    db: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    now = datetime.utcnow()
    conv = (
        db.query(models.Conversation)
        .filter(
            models.Conversation.id == req.id,
            models.Conversation.org_id == user.org_id,
        )
        .first()
    )
    if not conv:
        conv = models.Conversation(
            id=req.id,
            org_id=user.org_id,
            user_id=user.id,
            title=(req.title or "New Analysis").strip(),
            is_archived=False,
            created_at=now,
            updated_at=now,
        )
        db.add(conv)
        db.commit()
        db.refresh(conv)
    return {
        "id": conv.id,
        "title": conv.title,
        "is_archived": conv.is_archived,
        "created_at": conv.created_at.isoformat() if conv.created_at else None,
        "updated_at": conv.updated_at.isoformat() if conv.updated_at else None,
    }


@router.patch("/conversations/{session_id}")
def update_conversation(
    session_id: str,
    req: UpdateConversationRequest,
    db: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    conv = (
        db.query(models.Conversation)
        .filter(
            models.Conversation.id == session_id,
            models.Conversation.org_id == user.org_id,
        )
        .first()
    )
    if not conv:
        raise HTTPException(status_code=404, detail="Conversation not found")

    if req.title is not None:
        title = req.title.strip()
        if not title:
            raise HTTPException(status_code=400, detail="Title cannot be blank")
        conv.title = title

    if req.is_archived is not None:
        conv.is_archived = req.is_archived

    conv.updated_at = datetime.utcnow()
    db.commit()
    db.refresh(conv)
    return {
        "id": conv.id,
        "title": conv.title,
        "is_archived": conv.is_archived,
        "created_at": conv.created_at.isoformat() if conv.created_at else None,
        "updated_at": conv.updated_at.isoformat() if conv.updated_at else None,
    }


@router.delete("/conversations")
def delete_all_conversations(
    db: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    # Every message in the org goes too, including legacy rows that predate the
    # conversations table — otherwise the frontend would rebuild chats from them.
    messages_deleted = db.query(models.ChatMessageRow).filter(
        models.ChatMessageRow.org_id == user.org_id,
    ).delete(synchronize_session=False)

    conversations_deleted = db.query(models.Conversation).filter(
        models.Conversation.org_id == user.org_id,
    ).delete(synchronize_session=False)

    db.commit()
    return {
        "status": "deleted",
        "conversations": conversations_deleted,
        "messages": messages_deleted,
    }


@router.delete("/conversations/{session_id}")
def delete_conversation(
    session_id: str,
    db: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    # Delete associated chat messages
    db.query(models.ChatMessageRow).filter(
        models.ChatMessageRow.session_id == session_id,
        models.ChatMessageRow.org_id == user.org_id,
    ).delete(synchronize_session=False)

    # Delete conversation row
    db.query(models.Conversation).filter(
        models.Conversation.id == session_id,
        models.Conversation.org_id == user.org_id,
    ).delete(synchronize_session=False)

    db.commit()
    return {"status": "deleted", "id": session_id}

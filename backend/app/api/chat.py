import json
import asyncio
import logging
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field, field_validator
from sqlalchemy.orm import Session

from app.db import models
from app.db.session import get_db
from app.core.auth import get_current_user
from app.core.client_scope import get_current_client_id
from app.core.config import settings
from app.core.rate_limit import check_rate_limit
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


def _persist(db: Session, user: models.User, client_id: int, req: ChatRequest, result: dict):
    try:
        db.add(
            models.ChatMessageRow(
                org_id=user.org_id, client_id=client_id, user_id=user.id, session_id=req.session_id,
                role="user", content=req.message,
            )
        )
        db.add(
            models.ChatMessageRow(
                org_id=user.org_id, client_id=client_id, user_id=user.id, session_id=req.session_id,
                role="assistant", content=result.get("text", ""),
                payload_json={
                    "data": result.get("data"),
                    "plan": result.get("plan"),
                    "pushdown_sql": result.get("pushdown_sql"),
                    "audit_metadata": result.get("audit_metadata"),
                    "dataset_id": req.dataset_id,
                },
            )
        )
        db.commit()
    except Exception:
        db.rollback()
        logger.exception("Failed to persist chat message for org_id=%s session_id=%s", user.org_id, req.session_id)


@router.post("/message")
def send_message(
    req: ChatRequest,
    db: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
    client_id: int = Depends(get_current_client_id),
):
    check_rate_limit(f"chat:{user.org_id}", settings.CHAT_RATE_LIMIT_PER_MINUTE)

    try:
        ctx = get_dataset_context(db, user.org_id, client_id, req.dataset_id)
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))

    try:
        result = Orchestrator(db).execute_and_explain(req.message, dataset_ctx=ctx)
    except Exception:
        logger.exception("Chat orchestration failed for org_id=%s dataset_id=%s", user.org_id, req.dataset_id)
        raise HTTPException(status_code=502, detail="Analysis failed — please try again in a moment.")

    _persist(db, user, client_id, req, result)
    return result


@router.post("/stream")
async def stream_message(
    req: ChatRequest,
    db: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
    client_id: int = Depends(get_current_client_id),
):
    check_rate_limit(f"chat:{user.org_id}", settings.CHAT_RATE_LIMIT_PER_MINUTE)

    try:
        ctx = get_dataset_context(db, user.org_id, client_id, req.dataset_id)
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))

    try:
        result = Orchestrator(db).execute_and_explain(req.message, dataset_ctx=ctx)
    except Exception:
        logger.exception("Chat orchestration failed for org_id=%s dataset_id=%s", user.org_id, req.dataset_id)
        raise HTTPException(status_code=502, detail="Analysis failed — please try again in a moment.")

    _persist(db, user, client_id, req, result)

    async def event_generator():
        text = result.get("text", "")
        words = text.split(" ")
        for i, word in enumerate(words):
            chunk = word + (" " if i < len(words) - 1 else "")
            yield f"data: {json.dumps({'type': 'token', 'content': chunk})}\n\n"
            await asyncio.sleep(0.015)
        yield "data: " + json.dumps(
            {
                "type": "done",
                "data": result.get("data"),
                "plan": result.get("plan"),
                "pushdown_sql": result.get("pushdown_sql"),
                "audit_metadata": result.get("audit_metadata"),
                "evidence": result.get("evidence"),
            }
        ) + "\n\n"

    return StreamingResponse(event_generator(), media_type="text/event-stream")


@router.get("/history")
def get_history(
    session_id: Optional[str] = None,
    limit: int = 100,
    db: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
    client_id: int = Depends(get_current_client_id),
):
    q = db.query(models.ChatMessageRow).filter(
        models.ChatMessageRow.org_id == user.org_id, models.ChatMessageRow.client_id == client_id
    )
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

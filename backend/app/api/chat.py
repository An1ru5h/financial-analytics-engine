import json
import asyncio
from typing import Optional
from fastapi import APIRouter, Depends, Query
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from sqlalchemy.orm import Session
from app.db.session import get_db
from app.engine.orchestrator import Orchestrator
from app.core.auth import get_optional_current_user, AuthenticatedUser

router = APIRouter(prefix="/api/chat", tags=["chat"])

class ChatRequest(BaseModel):
    message: str
    session_id: str = "default"

@router.post("/message")
def send_message(
    req: ChatRequest,
    db: Session = Depends(get_db),
    user: Optional[AuthenticatedUser] = Depends(get_optional_current_user)
):
    orchestrator = Orchestrator(db)
    result = orchestrator.execute_and_explain(req.message)
    return result

@router.post("/stream")
async def stream_message(
    req: ChatRequest,
    db: Session = Depends(get_db),
    user: Optional[AuthenticatedUser] = Depends(get_optional_current_user)
):
    """
    Server-Sent Events (SSE) streaming endpoint for live token streaming.
    """
    orchestrator = Orchestrator(db)
    
    async def event_generator():
        # 1. Run execution
        result = orchestrator.execute_and_explain(req.message)
        text = result.get("text", "")
        
        # Stream text words/tokens with subtle pacing for typewriter effect
        words = text.split(" ")
        for i, word in enumerate(words):
            chunk = word + (" " if i < len(words) - 1 else "")
            yield f"data: {json.dumps({'type': 'token', 'content': chunk})}\n\n"
            await asyncio.sleep(0.015)
        
        # Send final metadata and chart payload
        yield f"data: {json.dumps({'type': 'done', 'data': result.get('data'), 'plan': result.get('plan'), 'pushdown_sql': result.get('pushdown_sql'), 'audit_metadata': result.get('audit_metadata'), 'evidence': result.get('evidence')})}\n\n"

    return StreamingResponse(event_generator(), media_type="text/event-stream")

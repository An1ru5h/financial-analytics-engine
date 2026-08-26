from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy.orm import Session
from app.db.session import get_db
from app.engine.orchestrator import Orchestrator

router = APIRouter(prefix="/api/chat", tags=["chat"])

class ChatRequest(BaseModel):
    message: str
    session_id: str = "default"

@router.post("/message")
def send_message(
    req: ChatRequest,
    db: Session = Depends(get_db)
):
    orchestrator = Orchestrator(db)
    # In a real app, we'd load conversation history from the DB based on session_id
    # For now, we'll just pass the single message
    result = orchestrator.execute_and_explain(req.message)
    return result

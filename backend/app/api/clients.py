from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.core.auth import get_current_user
from app.core.client_scope import ensure_default_client
from app.db import models
from app.db.session import get_db

router = APIRouter(prefix="/api/clients", tags=["clients"])


class ClientCreate(BaseModel):
    name: str = ""


def _serialize(c: models.Client) -> dict:
    return {"id": c.id, "name": c.name, "created_at": c.created_at.isoformat() if c.created_at else None}


@router.get("")
def list_clients(db: Session = Depends(get_db), user: models.User = Depends(get_current_user)):
    ensure_default_client(db, user.org_id)
    rows = (
        db.query(models.Client)
        .filter(models.Client.org_id == user.org_id)
        .order_by(models.Client.created_at)
        .all()
    )
    return [_serialize(c) for c in rows]


@router.post("")
def create_client(
    req: ClientCreate, db: Session = Depends(get_db), user: models.User = Depends(get_current_user)
):
    c = models.Client(org_id=user.org_id, name=req.name.strip() or "New Client")
    db.add(c)
    db.commit()
    db.refresh(c)
    return _serialize(c)

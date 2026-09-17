"""Per-request "current client" resolution.

A firm's Organization can hold several Clients (its end clients). Every
source/dataset/ingestion/chat request needs to know which Client it's
scoped to; this is threaded via an `X-Client-Id` header rather than a
query/body param since it's cross-cutting — the frontend's apiFetch attaches
it once, centrally, instead of every call site having to pass it along.
"""
import logging
from typing import Optional

from fastapi import Depends, Header, HTTPException, status
from sqlalchemy.orm import Session

from app.core.auth import get_current_user
from app.db.session import get_db
from app.db import models

logger = logging.getLogger(__name__)


def ensure_default_client(db: Session, org_id: int) -> models.Client:
    """Returns the org's most-recently-created client, creating one if none
    exist yet. Defensive: every org gets a "Primary Client" via the Item-1
    migration backfill, so this should only fire for orgs created after a
    partial/rolled-back deploy or in AUTH_OPTIONAL local-dev edge cases."""
    client = (
        db.query(models.Client)
        .filter(models.Client.org_id == org_id)
        .order_by(models.Client.created_at.desc())
        .first()
    )
    if client:
        return client
    client = models.Client(org_id=org_id, name="Primary Client")
    db.add(client)
    db.commit()
    db.refresh(client)
    return client


async def get_current_client_id(
    x_client_id: Optional[str] = Header(None, alias="X-Client-Id"),
    db: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
) -> int:
    if x_client_id:
        try:
            requested_id = int(x_client_id)
        except ValueError:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Unknown client.")
        client = (
            db.query(models.Client)
            .filter(models.Client.id == requested_id, models.Client.org_id == user.org_id)
            .first()
        )
        if client is None:
            # Fail loud rather than silently falling back to a different
            # client — a stale/bad header silently writing to the wrong
            # client would be a data-integrity footgun.
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Unknown client.")
        return client.id

    return ensure_default_client(db, user.org_id).id

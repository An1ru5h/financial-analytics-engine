"""Managing public API keys, from the app (signed-in owners only).

POST   /api/api-keys        create a key; the secret is in this response only
GET    /api/api-keys        the organisation's keys (never their secrets)
DELETE /api/api-keys/{id}   revoke a key (it stays listed, marked revoked)
GET    /api/api-keys/scopes what each scope allows
"""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, field_validator
from sqlalchemy.orm import Session

from app.core import api_keys as K
from app.core.auth import require_owner
from app.db import models
from app.db.session import get_db
from app.workflows import activity

router = APIRouter(prefix="/api/api-keys", tags=["api-keys"])
MAX_ACTIVE_KEYS = 20


class KeyCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=80)
    scopes: List[str] = Field(..., min_length=1)
    expires_in_days: Optional[int] = Field(None, ge=1, le=730)

    @field_validator("scopes")
    @classmethod
    def known_scopes(cls, v: List[str]) -> List[str]:
        unknown = [s for s in v if s not in K.SCOPES]
        if unknown:
            raise ValueError(f"Unknown scope(s): {', '.join(unknown)}. Choose from {', '.join(K.SCOPES)}.")
        return sorted(set(v))


@router.get("/scopes")
def list_scopes(user: models.User = Depends(require_owner)):
    return [{"scope": k, "description": v} for k, v in K.SCOPES.items()]


@router.get("")
def list_keys(db: Session = Depends(get_db), user: models.User = Depends(require_owner)):
    keys = (db.query(models.ApiKey).filter(models.ApiKey.org_id == user.org_id)
            .order_by(models.ApiKey.revoked_at.isnot(None), models.ApiKey.created_at.desc()).all())
    return [K.serialize(k, db) for k in keys]


@router.post("", status_code=201)
def create_key(body: KeyCreate, db: Session = Depends(get_db), user: models.User = Depends(require_owner)):
    active = db.query(models.ApiKey).filter(models.ApiKey.org_id == user.org_id,
                                            models.ApiKey.revoked_at.is_(None)).count()
    if active >= MAX_ACTIVE_KEYS:
        raise HTTPException(status_code=409, detail=f"An organisation can have {MAX_ACTIVE_KEYS} active keys. "
                                                    "Revoke one you no longer use first.")
    secret, prefix, digest = K.generate()
    key = models.ApiKey(org_id=user.org_id, name=body.name.strip(), prefix=prefix, secret_hash=digest,
                        scopes=body.scopes, created_by_user_id=user.id,
                        expires_at=datetime.utcnow() + timedelta(days=body.expires_in_days)
                        if body.expires_in_days else None)
    db.add(key)
    db.flush()
    activity.record(db, org_id=user.org_id, event_type="api_key.created", result=activity.SUCCESS,
                    actor_type=activity.ACTOR_USER, actor_user_id=user.id,
                    summary=f"Created API key '{key.name}' ({prefix}…) with {', '.join(body.scopes)}.",
                    details={"api_key_id": key.id, "prefix": prefix, "scopes": body.scopes})
    db.commit()
    db.refresh(key)
    return {**K.serialize(key, db), "secret": secret}


@router.delete("/{key_id}")
def revoke_key(key_id: int, db: Session = Depends(get_db), user: models.User = Depends(require_owner)):
    key = db.get(models.ApiKey, key_id)
    if not key or key.org_id != user.org_id:
        raise HTTPException(status_code=404, detail="API key not found")
    if not key.revoked_at:
        key.revoked_at, key.revoked_by_user_id = datetime.utcnow(), user.id
        activity.record(db, org_id=user.org_id, event_type="api_key.revoked", result=activity.SUCCESS,
                        actor_type=activity.ACTOR_USER, actor_user_id=user.id,
                        summary=f"Revoked API key '{key.name}' ({key.prefix}…).",
                        details={"api_key_id": key.id, "prefix": key.prefix})
        db.commit()
        db.refresh(key)
    return K.serialize(key, db)

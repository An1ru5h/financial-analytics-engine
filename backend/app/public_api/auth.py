"""Who is calling the public API: an API key, checked on every request.

The public API never falls back to the dev user (AUTH_OPTIONAL doesn't apply
here): no key, no access, in every environment.
"""
from __future__ import annotations

import contextvars
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Optional

from fastapi import Depends, HTTPException, Security
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from app.core import api_keys as K
from app.core.config import settings
from app.core.rate_limit import check_rate_limit
from app.db import models
from app.db.session import get_db

bearer = HTTPBearer(auto_error=False, scheme_name="API key",
                    description="Your API key, sent as `Authorization: Bearer sid_live_...`.")

# The key behind the current request, so the activity log can say an action came
# through the API (app/workflows/activity.py reads it).
current_key: contextvars.ContextVar[Optional[dict]] = contextvars.ContextVar("api_key", default=None)


@dataclass
class Principal:
    key: models.ApiKey
    user: models.User


async def principal(creds: Optional[HTTPAuthorizationCredentials] = Security(bearer),
                    db: Session = Depends(get_db)) -> Principal:
    # async on purpose: the context variable set here is then visible to the
    # (threaded) endpoint, whose context is copied from this one.
    if not creds or not creds.credentials:
        raise HTTPException(status_code=401, detail="Send your API key as `Authorization: Bearer sid_live_...`.")
    try:
        key, user = K.authenticate(db, creds.credentials.strip())
    except K.KeyRejected as e:
        raise HTTPException(status_code=401, detail=str(e))
    check_rate_limit(f"api-key:{key.id}", settings.API_RATE_LIMIT_PER_MINUTE)
    now = datetime.utcnow()
    if not key.last_used_at or now - key.last_used_at > timedelta(minutes=1):
        key.last_used_at = now
        db.commit()
    current_key.set({"id": key.id, "prefix": key.prefix, "name": key.name})
    return Principal(key=key, user=user)


def require(scope: str):
    """A dependency that lets the request through only if the key has `scope`."""
    async def check(p: Principal = Depends(principal)) -> Principal:
        if scope not in (p.key.scopes or []):
            raise HTTPException(status_code=403, detail=f"This API key doesn't have the '{scope}' scope. "
                                                        "An owner can create a key that does, in Settings.")
        return p
    check.__name__ = f"require_{scope.replace(':', '_')}"
    return check

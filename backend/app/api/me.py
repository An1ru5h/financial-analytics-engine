from fastapi import APIRouter, Depends

from app.core.auth import get_current_user
from app.core.config import settings
from app.db import models

router = APIRouter(prefix="/api/me", tags=["me"])


@router.get("")
def get_me(user: models.User = Depends(get_current_user)):
    return {
        "email": user.email,
        "name": user.name,
        "role": user.role,
        "org_name": user.organization.name if user.organization else None,
        # What this deployment can actually do, as opposed to what this user is
        # allowed to do. The sync frequency menu is built from it, so the UI
        # never offers a cadence the host would skip. Reported here because the
        # frontend already loads /api/me on sign-in.
        "capabilities": {
            "sub_hourly_sync": settings.SUB_HOURLY_SYNC_ENABLED,
        },
    }

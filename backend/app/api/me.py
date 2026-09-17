from fastapi import APIRouter, Depends

from app.core.auth import get_current_user
from app.db import models

router = APIRouter(prefix="/api/me", tags=["me"])


@router.get("")
def get_me(user: models.User = Depends(get_current_user)):
    return {
        "email": user.email,
        "name": user.name,
        "role": user.role,
        "org_name": user.organization.name if user.organization else None,
    }

"""Second-seat invites.

A firm owner invites a teammate by email; the teammate signs in (email OTP or
Google) and then calls POST /accept with the token to join the *inviting*
org as role="member" instead of getting a brand-new Organization of their
own. See app/core/auth.py::require_owner and app/api/auth.py's
`invite_token`-gated OTP flow for how a brand-new firebase_uid is kept from
auto-provisioning its own org before accept runs.
"""
import logging
import secrets
from datetime import datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, field_validator
from sqlalchemy.orm import Session

from app.api.auth import _validate_email, _normalise
from app.core.auth import AuthenticatedUser, get_optional_current_user, require_owner
from app.core.client_scope import ensure_default_client
from app.core.config import settings
from app.core.email import send_email
from app.db import models
from app.db.session import get_db
from app.engine.resolver import ensure_sample_source

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/invites", tags=["invites"])

INVITE_TTL_DAYS = 7


class InviteCreate(BaseModel):
    email: str

    @field_validator("email")
    @classmethod
    def _check_email(cls, v: str) -> str:
        return _validate_email(v)


class InviteAccept(BaseModel):
    token: str


@router.post("")
def create_invite(
    req: InviteCreate,
    db: Session = Depends(get_db),
    user: models.User = Depends(require_owner),
):
    email = _normalise(req.email)
    token = secrets.token_urlsafe(24)
    invite = models.OrganizationInvite(
        org_id=user.org_id,
        email=email,
        token=token,
        invited_by_user_id=user.id,
        expires_at=datetime.utcnow() + timedelta(days=INVITE_TTL_DAYS),
    )
    db.add(invite)
    db.commit()
    db.refresh(invite)

    link = f"{settings.FRONTEND_BASE_URL.rstrip('/')}/invite/{token}"
    try:
        send_email(
            to=email,
            subject="You've been invited to Sidwell",
            text=(
                f"You've been invited to join a Sidwell workspace.\n\n"
                f"Accept the invite: {link}\n\n"
                f"This link expires in {INVITE_TTL_DAYS} days."
            ),
        )
    except Exception as e:
        # The link itself (returned below) is the real deliverable for this
        # PoC — an email-provider outage shouldn't block the invite.
        logger.warning("invite email send failed (link is still valid): %s: %s", type(e).__name__, e)

    return {
        "token": token,
        "link": link,
        "email": invite.email,
        "expires_at": invite.expires_at.isoformat(),
    }


@router.post("/accept")
def accept_invite(
    req: InviteAccept,
    db: Session = Depends(get_db),
    auth_user: AuthenticatedUser = Depends(get_optional_current_user),
):
    if auth_user is None:
        raise HTTPException(status_code=401, detail="Sign in first, then accept the invite.")

    now = datetime.utcnow()
    invite = db.query(models.OrganizationInvite).filter(models.OrganizationInvite.token == req.token).first()
    if invite is None or invite.accepted_at is not None or invite.expires_at < now:
        raise HTTPException(status_code=400, detail="That invite link is invalid or has expired.")

    existing = db.query(models.User).filter(models.User.firebase_uid == auth_user.uid).first()
    if existing is not None:
        raise HTTPException(
            status_code=400,
            detail="This account is already part of a different organization.",
        )

    member = models.User(
        firebase_uid=auth_user.uid,
        email=auth_user.email,
        name=auth_user.name,
        org_id=invite.org_id,
        role=invite.role or "member",
    )
    db.add(member)
    invite.accepted_at = now
    db.commit()
    db.refresh(member)

    client = ensure_default_client(db, invite.org_id)
    ensure_sample_source(db, invite.org_id, client.id)

    return {"org_id": member.org_id, "role": member.role}

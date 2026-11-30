"""Passwordless email sign-in.

Two endpoints:

    POST /api/auth/otp/request  {email}         -> emails a 6-digit code
    POST /api/auth/otp/verify   {email, code}   -> returns a Firebase custom token

The client exchanges that custom token for a real session with
`signInWithCustomToken()`, after which every other endpoint sees a normal
Firebase ID token and nothing else in the codebase has to change.

Design notes:
  * The code is never stored — only an HMAC of it, keyed with APP_SECRET_KEY.
  * Verification is constant-time, attempt-capped, and single-use.
  * Requests for the same address are rate-limited by a resend cooldown.
  * Responses never reveal whether an address already has an account.
"""

import hmac
import logging
import re
import secrets
from datetime import datetime, timedelta
from hashlib import sha256
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, field_validator
from sqlalchemy.orm import Session

from app.core import auth as core_auth
from app.core.config import settings
from app.core.email import EmailNotConfigured, send_email
from app.db import models
from app.db.session import get_db

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/auth", tags=["auth"])

CODE_LENGTH = 6

# Deliberately a regex rather than pydantic's EmailStr: that pulls in the
# optional `email-validator` package, and a missing optional dependency would
# take the whole API down at import time. Deliverability is the real check here
# anyway — you cannot sign in without receiving the code.
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s.]+(\.[^@\s.]+)+$")


def _validate_email(v: str) -> str:
    v = (v or "").strip()
    if len(v) > 254 or not EMAIL_RE.match(v):
        raise ValueError("Enter a valid email address")
    return v


class OtpRequest(BaseModel):
    email: str

    @field_validator("email")
    @classmethod
    def _check_email(cls, v: str) -> str:
        return _validate_email(v)


class OtpVerify(BaseModel):
    email: str
    code: str
    # Set when the user arrived via an invite link. When present, org
    # provisioning is deferred to POST /api/invites/accept (called by the
    # frontend right after this returns) instead of happening here — otherwise
    # a brand-new firebase_uid would already have its own Organization by the
    # time the invite-accept call runs, and accept would have nothing to do.
    invite_token: Optional[str] = None

    @field_validator("email")
    @classmethod
    def _check_email(cls, v: str) -> str:
        return _validate_email(v)

    @field_validator("code")
    @classmethod
    def _digits_only(cls, v: str) -> str:
        v = v.strip().replace(" ", "").replace("-", "")
        if not (v.isdigit() and len(v) == CODE_LENGTH):
            raise ValueError(f"Code must be {CODE_LENGTH} digits")
        return v


def _normalise(email: str) -> str:
    return email.strip().lower()


def _hash_code(email: str, code: str) -> str:
    """HMAC the code so a database leak cannot be replayed into a login."""
    key = (settings.APP_SECRET_KEY or "sidwell-dev-otp-key").encode()
    return hmac.new(key, f"{email}:{code}".encode(), sha256).hexdigest()


def _generate_code() -> str:
    return f"{secrets.randbelow(10 ** CODE_LENGTH):0{CODE_LENGTH}d}"


@router.get("/config")
def auth_config():
    """Which sign-in the app should show. Public: it holds nothing secret."""
    from app.core import oidc
    return oidc.public_config()


@router.post("/otp/request")
def request_otp(payload: OtpRequest, db: Session = Depends(get_db)):
    email = _normalise(payload.email)
    now = datetime.utcnow()

    latest = (
        db.query(models.EmailOtp)
        .filter(models.EmailOtp.email == email, models.EmailOtp.consumed_at.is_(None))
        .order_by(models.EmailOtp.created_at.desc())
        .first()
    )
    if latest:
        age = (now - latest.created_at).total_seconds()
        if age < settings.OTP_RESEND_COOLDOWN_SECONDS:
            raise HTTPException(
                status_code=429,
                detail=f"Please wait {int(settings.OTP_RESEND_COOLDOWN_SECONDS - age)}s before requesting another code.",
            )

    # Supersede any outstanding codes for this address.
    db.query(models.EmailOtp).filter(
        models.EmailOtp.email == email, models.EmailOtp.consumed_at.is_(None)
    ).update({models.EmailOtp.consumed_at: now}, synchronize_session=False)

    code = _generate_code()
    db.add(
        models.EmailOtp(
            email=email,
            code_hash=_hash_code(email, code),
            expires_at=now + timedelta(seconds=settings.OTP_TTL_SECONDS),
        )
    )
    db.commit()

    minutes = max(1, settings.OTP_TTL_SECONDS // 60)
    try:
        send_email(
            to=email,
            subject=f"{code} is your Sidwell sign-in code",
            text=(
                f"Your Sidwell sign-in code is {code}\n\n"
                f"It expires in {minutes} minutes and can only be used once.\n\n"
                "If you didn't try to sign in, you can ignore this email — "
                "nobody can get into your account with this alone."
            ),
        )
    except EmailNotConfigured:
        logger.error("Sign-in code requested but no email provider is configured.")
        raise HTTPException(
            status_code=503,
            detail="Sign-in by email is temporarily unavailable. Please try again later.",
        )
    except Exception as e:  # provider outage / rejected address
        logger.error("Failed to send sign-in code: %s: %s", type(e).__name__, e)
        raise HTTPException(status_code=502, detail="We couldn't send that email. Please try again.")

    return {"sent": True, "expires_in": settings.OTP_TTL_SECONDS}


@router.post("/otp/verify")
def verify_otp(payload: OtpVerify, db: Session = Depends(get_db)):
    email = _normalise(payload.email)
    now = datetime.utcnow()

    record = (
        db.query(models.EmailOtp)
        .filter(models.EmailOtp.email == email, models.EmailOtp.consumed_at.is_(None))
        .order_by(models.EmailOtp.created_at.desc())
        .first()
    )

    invalid = HTTPException(status_code=400, detail="That code is not right, or it has expired.")

    if record is None or record.expires_at < now:
        raise invalid

    if record.attempts >= settings.OTP_MAX_ATTEMPTS:
        record.consumed_at = now
        db.commit()
        raise HTTPException(
            status_code=429, detail="Too many attempts. Request a new code to try again."
        )

    if not hmac.compare_digest(record.code_hash, _hash_code(email, payload.code)):
        record.attempts += 1
        db.commit()
        raise invalid

    # Mint before consuming: if Firebase is briefly unavailable we do not want to
    # have burned a code the user typed correctly and make them request another.
    # Brute force is already bounded by the attempt cap above.
    token = _mint_custom_token(email, db, skip_provisioning=bool(payload.invite_token))

    record.consumed_at = datetime.utcnow()
    db.commit()

    return {"token": token, "email": email}


def _mint_custom_token(email: str, db: Session, skip_provisioning: bool = False) -> str:
    """Find or create the Firebase user for this address and mint a custom token.

    Requires a real service-account credential (FIREBASE_CREDENTIALS_JSON) —
    custom tokens are signed with its private key, so unlike ID-token
    verification there is no credential-free fallback.
    """
    if not core_auth._try_init_firebase_admin():
        logger.error("Cannot mint a custom token: firebase-admin has no service-account credential.")
        raise HTTPException(
            status_code=503,
            detail="Sign-in is temporarily unavailable. Please try again later.",
        )

    from firebase_admin import auth as fb_auth

    try:
        try:
            fb_user = fb_auth.get_user_by_email(email)
        except fb_auth.UserNotFoundError:
            fb_user = fb_auth.create_user(email=email, email_verified=True)

        token = fb_auth.create_custom_token(fb_user.uid)
    except HTTPException:
        raise
    except Exception as e:
        logger.error("Firebase custom-token minting failed: %s: %s", type(e).__name__, e)
        raise HTTPException(
            status_code=503, detail="Sign-in is temporarily unavailable. Please try again later."
        )

    # Mirror the app-side provisioning the ID-token path already does, so the
    # user has an Organization before their first authenticated request.
    # Skipped when arriving via an invite link — the frontend calls
    # POST /api/invites/accept immediately after this, which creates the User
    # row on the *inviting* org instead of a brand-new one.
    if not skip_provisioning:
        try:
            core_auth._get_or_create_org_user(
                db, core_auth.AuthenticatedUser(uid=fb_user.uid, email=email)
            )
        except Exception as e:  # non-fatal: the ID-token path will provision on first call
            logger.warning("Org provisioning after OTP sign-in failed: %s: %s", type(e).__name__, e)
            db.rollback()

    return token.decode() if isinstance(token, bytes) else token

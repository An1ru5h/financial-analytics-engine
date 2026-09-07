"""Authentication + tenancy.

Primary path: verify Firebase ID tokens with the firebase-admin SDK (used when a
service account is available via GOOGLE_APPLICATION_CREDENTIALS or
FIREBASE_CREDENTIALS_JSON).

Fallback path (no service account, e.g. local dev / PoC): verify the token via
Google's tokeninfo endpoint AND explicitly check `aud == FIREBASE_PROJECT_ID`,
issuer and expiry. This needs no secret but does one network call per request.

`AUTH_OPTIONAL=true` (default in dev) lets unauthenticated calls through, mapped
to a shared local organisation so the sample dataset keeps working offline.
"""
import json
import time
import urllib.request
import logging
from typing import Optional

from fastapi import Depends, Header, HTTPException, status
from sqlalchemy.orm import Session

from app.core.config import settings
from app.db.session import get_db
from app.db import models

logger = logging.getLogger(__name__)

_firebase_ready = False


def _try_init_firebase_admin() -> bool:
    global _firebase_ready
    if _firebase_ready:
        return True
    try:
        import os
        import firebase_admin
        from firebase_admin import credentials

        if firebase_admin._apps:
            _firebase_ready = True
            return True

        cred = None
        if os.getenv("FIREBASE_CREDENTIALS_JSON"):
            cred = credentials.Certificate(json.loads(os.environ["FIREBASE_CREDENTIALS_JSON"]))
        elif os.getenv("GOOGLE_APPLICATION_CREDENTIALS"):
            cred = credentials.ApplicationDefault()

        # ID-token verification only needs the project id + Google's public keys;
        # a service-account credential is optional. Initialise with just the
        # project id when none is available.
        if not settings.FIREBASE_PROJECT_ID:
            return False
        options = {"projectId": settings.FIREBASE_PROJECT_ID}
        if cred is not None:
            firebase_admin.initialize_app(cred, options)
        else:
            firebase_admin.initialize_app(options=options)
        _firebase_ready = True
        return True
    except Exception as e:  # pragma: no cover - depends on deploy env
        logger.warning("firebase-admin unavailable, using tokeninfo fallback: %s", e)
        return False


class AuthenticatedUser:
    def __init__(self, uid: str, email: Optional[str] = None, name: Optional[str] = None):
        self.uid = uid
        self.email = email
        self.name = name


def _verify_with_admin(token: str) -> Optional[AuthenticatedUser]:
    try:
        from firebase_admin import auth as fb_auth

        decoded = fb_auth.verify_id_token(token)
        return AuthenticatedUser(
            uid=decoded["uid"],
            email=decoded.get("email"),
            name=decoded.get("name"),
        )
    except Exception as e:
        logger.warning("firebase-admin token verification failed (%s): %s", type(e).__name__, e)
        return None


def _verify_with_tokeninfo(token: str) -> Optional[AuthenticatedUser]:
    try:
        url = f"https://oauth2.googleapis.com/tokeninfo?id_token={token}"
        req = urllib.request.Request(url, headers={"User-Agent": "Sidwell-Backend/1.0"})
        with urllib.request.urlopen(req, timeout=5) as response:
            payload = json.loads(response.read().decode("utf-8"))

        # Audience must match this Firebase project.
        if settings.FIREBASE_PROJECT_ID and payload.get("aud") != settings.FIREBASE_PROJECT_ID:
            logger.warning("Rejected token: aud mismatch")
            return None
        # Issuer must be this project's secure token service.
        expected_iss = f"https://securetoken.google.com/{settings.FIREBASE_PROJECT_ID}"
        if settings.FIREBASE_PROJECT_ID and payload.get("iss") not in (expected_iss,):
            logger.warning("Rejected token: iss mismatch")
            return None
        # Expiry.
        try:
            if int(payload.get("exp", 0)) < int(time.time()):
                return None
        except (TypeError, ValueError):
            return None

        uid = payload.get("user_id") or payload.get("sub")
        if not uid:
            logger.warning("Rejected token: tokeninfo payload had no user_id/sub")
            return None
        return AuthenticatedUser(uid=uid, email=payload.get("email"), name=payload.get("name"))
    except Exception as e:
        logger.warning("tokeninfo verification failed (%s): %s", type(e).__name__, e)
        return None


def verify_token(token: str) -> Optional[AuthenticatedUser]:
    admin_ready = _try_init_firebase_admin()
    logger.warning(
        "verify_token: admin_ready=%s project_id=%r token_prefix=%s...",
        admin_ready, settings.FIREBASE_PROJECT_ID, token[:12],
    )
    if admin_ready:
        user = _verify_with_admin(token)
        if user:
            return user
    user = _verify_with_tokeninfo(token)
    if not user:
        logger.warning("verify_token: both admin and tokeninfo verification failed")
    return user


async def get_optional_current_user(
    authorization: Optional[str] = Header(None),
) -> Optional[AuthenticatedUser]:
    if not authorization or not authorization.startswith("Bearer "):
        return None
    token = authorization.split("Bearer ", 1)[1].strip()
    if not token:
        return None
    return verify_token(token)


_LOCAL_DEV_UID = "local-dev-user"


def _get_or_create_org_user(db: Session, auth_user: AuthenticatedUser) -> models.User:
    user = db.query(models.User).filter(models.User.firebase_uid == auth_user.uid).first()
    if user:
        # keep email/name fresh
        changed = False
        if auth_user.email and user.email != auth_user.email:
            user.email = auth_user.email
            changed = True
        if auth_user.name and user.name != auth_user.name:
            user.name = auth_user.name
            changed = True
        if changed:
            db.commit()
        return user

    org_name = (auth_user.email or auth_user.name or "My Organization")
    org = models.Organization(name=f"{org_name}'s Workspace")
    db.add(org)
    db.flush()
    user = models.User(
        firebase_uid=auth_user.uid,
        email=auth_user.email,
        name=auth_user.name,
        org_id=org.id,
        role="owner",
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


async def get_current_user(
    db: Session = Depends(get_db),
    auth_user: Optional[AuthenticatedUser] = Depends(get_optional_current_user),
) -> models.User:
    """Resolve the request to a persisted User row, creating org+user on first sight.

    Raises 401 when a token is required (AUTH_OPTIONAL=false) and missing/invalid.
    """
    if auth_user is None:
        if not settings.AUTH_OPTIONAL:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Authentication required. Sign in and send a Firebase ID token.",
                headers={"WWW-Authenticate": "Bearer"},
            )
        auth_user = AuthenticatedUser(uid=_LOCAL_DEV_UID, email="local@sidwell.dev", name="Local Dev")

    return _get_or_create_org_user(db, auth_user)


async def get_current_org_id(user: models.User = Depends(get_current_user)) -> int:
    return user.org_id

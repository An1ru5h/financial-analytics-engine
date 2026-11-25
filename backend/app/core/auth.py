"""Authentication + tenancy.

Primary path (service account available via FIREBASE_CREDENTIALS_FILE,
FIREBASE_CREDENTIALS_JSON or GOOGLE_APPLICATION_CREDENTIALS): verify Firebase ID
tokens with the firebase-admin SDK. A service account is also the *only* way to
mint the custom tokens the email-OTP sign-in hands to the app (see api/auth.py).

Default path (no service account — this deployment): verify the ID token's RS256
signature ourselves against Google's public certs, and check aud/iss/exp/sub.
This is the standard credential-free verification method Firebase's own docs
describe, and needs no Application Default Credentials.
(firebase-admin's `verify_id_token` was tried first but requires ADC even
without a service account in this SDK version — ADC isn't available here, so
it always raised `DefaultCredentialsError`. Google's `oauth2.googleapis.com/
tokeninfo` endpoint was also tried as a fallback but returns 400 for Firebase
ID tokens — it isn't the right endpoint for them.)

`AUTH_OPTIONAL=true` (default in dev) lets unauthenticated calls through, mapped
to a shared local organisation so the sample dataset keeps working offline.
"""
import json
import os
import time
import urllib.request
import logging
from typing import Optional

import jwt
from cryptography import x509
from cryptography.hazmat.backends import default_backend
from fastapi import Depends, Header, HTTPException, status
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core import egress
from app.db.session import get_db
from app.db import models

logger = logging.getLogger(__name__)

_firebase_ready = False

GOOGLE_CERTS_URL = (
    "https://www.googleapis.com/robot/v1/metadata/x509/securetoken@system.gserviceaccount.com"
)
_certs_cache: dict = {}
_certs_fetched_at: float = 0.0
_CERTS_TTL_SECONDS = 3600


def _credential_file_path() -> Optional[str]:
    """Absolute path to the service-account JSON, if one is configured.

    Relative paths are resolved against the backend root rather than the
    process CWD, so it does not matter where uvicorn was launched from.
    """
    raw = os.getenv("FIREBASE_CREDENTIALS_FILE", "").strip()
    if not raw:
        return None
    if os.path.isabs(raw):
        return raw
    backend_root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    return os.path.join(backend_root, raw)


def _try_init_firebase_admin() -> bool:
    """Only attempts firebase-admin when a real service-account credential is
    configured — without one this SDK needs ADC (unavailable here) even just
    to verify a token, so there is no point initialising it.

    Three ways to supply it, checked in this order:
      FIREBASE_CREDENTIALS_FILE      path to the downloaded JSON (easiest locally)
      FIREBASE_CREDENTIALS_JSON      the JSON inline (one line — for Render etc.)
      GOOGLE_APPLICATION_CREDENTIALS standard ADC path
    """
    global _firebase_ready
    if _firebase_ready:
        return True

    cred_file = _credential_file_path()
    if not (
        cred_file
        or os.getenv("FIREBASE_CREDENTIALS_JSON")
        or os.getenv("GOOGLE_APPLICATION_CREDENTIALS")
    ):
        return False
    try:
        import firebase_admin
        from firebase_admin import credentials

        if firebase_admin._apps:
            _firebase_ready = True
            return True

        if cred_file:
            if not os.path.isfile(cred_file):
                # Loud, because the symptom otherwise is a generic 503 at sign-in.
                logger.error("FIREBASE_CREDENTIALS_FILE points at a missing file: %s", cred_file)
                return False
            cred = credentials.Certificate(cred_file)
        elif os.getenv("FIREBASE_CREDENTIALS_JSON"):
            cred = credentials.Certificate(json.loads(os.environ["FIREBASE_CREDENTIALS_JSON"]))
        else:
            cred = credentials.ApplicationDefault()

        options = {"projectId": settings.FIREBASE_PROJECT_ID} if settings.FIREBASE_PROJECT_ID else None
        firebase_admin.initialize_app(cred, options)
        _firebase_ready = True
        return True
    except Exception as e:  # pragma: no cover - depends on deploy env
        logger.warning("firebase-admin init failed: %s: %s", type(e).__name__, e)
        return False


class AuthenticatedUser:
    def __init__(self, uid: str, email: Optional[str] = None, name: Optional[str] = None,
                 groups: Optional[list] = None, sso: bool = False):
        self.uid = uid
        self.email = email
        self.name = name
        self.groups = groups or []
        self.sso = sso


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


def _fetch_google_certs(force: bool = False) -> dict:
    global _certs_cache, _certs_fetched_at
    if not force and _certs_cache and (time.time() - _certs_fetched_at) < _CERTS_TTL_SECONDS:
        return _certs_cache
    egress.check(GOOGLE_CERTS_URL, "sign-in token keys")
    req = urllib.request.Request(GOOGLE_CERTS_URL, headers={"User-Agent": "Sidwell-Backend/1.0"})
    with urllib.request.urlopen(req, timeout=5) as response:
        _certs_cache = json.loads(response.read().decode("utf-8"))
        _certs_fetched_at = time.time()
    return _certs_cache


def _verify_manual(token: str) -> Optional[AuthenticatedUser]:
    """Verify a Firebase ID token's RS256 signature against Google's public
    certs, plus aud/iss/exp — no service account required."""
    if not settings.FIREBASE_PROJECT_ID:
        logger.warning("Cannot verify token: FIREBASE_PROJECT_ID is not set")
        return None
    try:
        header = jwt.get_unverified_header(token)
        kid = header.get("kid")
        if not kid:
            logger.warning("Rejected token: no 'kid' in header")
            return None

        certs = _fetch_google_certs()
        cert_pem = certs.get(kid)
        if cert_pem is None:
            # kid rotated since our last fetch — refresh once and retry.
            certs = _fetch_google_certs(force=True)
            cert_pem = certs.get(kid)
        if cert_pem is None:
            logger.warning("Rejected token: kid %s not found in Google's certs", kid)
            return None

        public_key = x509.load_pem_x509_certificate(
            cert_pem.encode("utf-8"), default_backend()
        ).public_key()

        payload = jwt.decode(
            token,
            key=public_key,
            algorithms=["RS256"],
            audience=settings.FIREBASE_PROJECT_ID,
            issuer=f"https://securetoken.google.com/{settings.FIREBASE_PROJECT_ID}",
        )
        uid = payload.get("sub") or payload.get("user_id")
        if not uid:
            logger.warning("Rejected token: no 'sub'/'user_id' claim")
            return None
        return AuthenticatedUser(uid=uid, email=payload.get("email"), name=payload.get("name"))
    except jwt.ExpiredSignatureError:
        logger.info("Rejected token: expired")
        return None
    except Exception as e:
        logger.warning("Manual token verification failed (%s): %s", type(e).__name__, e)
        return None


def _verify_oidc(token: str) -> Optional[AuthenticatedUser]:
    from app.core import oidc
    claims = oidc.verify(token)
    if not claims:
        return None
    return AuthenticatedUser(uid=f"oidc|{claims['sub']}", email=claims.get("email") or claims.get("preferred_username"),
                             name=claims.get("name"), groups=oidc.groups_from(claims), sso=True)


def verify_token(token: str) -> Optional[AuthenticatedUser]:
    if settings.AUTH_PROVIDER == "oidc":
        return _verify_oidc(token)
    if _try_init_firebase_admin():
        user = _verify_with_admin(token)
        if user:
            return user
    return _verify_manual(token)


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


def _sso_user(db: Session, auth_user: AuthenticatedUser) -> models.User:
    """SSO users all belong to the deployment's one organisation; their role and
    entity scope follow their directory groups at every sign-in."""
    from app.consolidation.access import set_codes
    from app.core import oidc

    org = db.query(models.Organization).filter(models.Organization.name == settings.OIDC_ORG_NAME).first()
    if org is None:
        org = models.Organization(name=settings.OIDC_ORG_NAME)
        db.add(org)
        db.flush()
    user = db.query(models.User).filter(models.User.firebase_uid == auth_user.uid).first()
    if user is None:
        first = db.query(models.User).filter(models.User.org_id == org.id).first() is None
        user = models.User(firebase_uid=auth_user.uid, org_id=org.id, role="owner" if first else "member")
        db.add(user)
    user.email = auth_user.email or user.email
    user.name = auth_user.name or user.name
    role = oidc.role_for(auth_user.groups)
    if role:
        user.role = role
    db.flush()
    set_codes(db, user, oidc.entity_codes_for(auth_user.groups), source="sso")
    db.commit()
    db.refresh(user)
    return user


def _get_or_create_org_user(db: Session, auth_user: AuthenticatedUser) -> models.User:
    if getattr(auth_user, "sso", False):
        return _sso_user(db, auth_user)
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


async def require_owner(user: models.User = Depends(get_current_user)) -> models.User:
    """Gate for owner-only actions (e.g. inviting a teammate).

    `role` isn't checked anywhere else in the codebase today — this is scoped
    narrowly to the one action that needs it, not a general RBAC system.
    """
    if user.role != "owner":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only the organization owner can do this.",
        )
    return user

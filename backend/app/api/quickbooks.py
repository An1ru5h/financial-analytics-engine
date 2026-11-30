"""QuickBooks Online OAuth2 flow: start it authenticated (GET /connect),
finish it unauthenticated (GET /callback -- Intuit's redirect can't carry our
bearer token, so `state` attributes the result to an org instead).

GET /callback is the endpoint that actually creates/initializes the
QuickBooks DataSource from the OAuth result -- everything else in the app
(list_tables, dataset registration, scheduled pulls, chat) then works
against it exactly like any other connector, via the normal
app.connectors.factory.get_connector() dispatch.
"""
import json
from datetime import datetime, timedelta
from typing import Optional
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import RedirectResponse
from sqlalchemy.orm import Session

from app.connectors.catalog import apply_test_result
from app.connectors.factory import get_connector
from app.connectors.quickbooks_connector import build_authorize_url, exchange_code_for_tokens
from app.core.auth import get_current_user
from app.core.config import settings
from app.core.crypto import decrypt, encrypt
from app.db import models
from app.db.session import get_db

router = APIRouter(prefix="/api/sources/quickbooks", tags=["quickbooks"])

# How long a user has to complete the Intuit consent screen before the state
# token (and therefore the callback) is refused.
STATE_TTL_SECONDS = 600


def _encode_state(org_id: int, user_id: int) -> str:
    payload = json.dumps({"org_id": org_id, "user_id": user_id, "iat": datetime.utcnow().isoformat()})
    return encrypt(payload)


def _decode_state(state: str) -> Optional[dict]:
    raw = decrypt(state)
    if raw is None:
        return None
    try:
        payload = json.loads(raw)
        iat = datetime.fromisoformat(payload["iat"])
    except (ValueError, KeyError, TypeError):
        return None
    if datetime.utcnow() - iat > timedelta(seconds=STATE_TTL_SECONDS):
        return None
    return payload


@router.get("/connect")
def connect(user: models.User = Depends(get_current_user)):
    """Return the Intuit consent URL; the frontend redirects the browser
    there. Requires the normal bearer-token auth -- state carries the
    resulting org/user identity through to the unauthenticated callback."""
    if not settings.QBO_CLIENT_ID or not settings.QBO_REDIRECT_URI:
        raise HTTPException(
            status_code=500,
            detail="QuickBooks integration is not configured (QBO_CLIENT_ID / QBO_REDIRECT_URI missing).",
        )
    state = _encode_state(user.org_id, user.id)
    return {"authorize_url": build_authorize_url(state, settings.QBO_REDIRECT_URI)}


@router.get("/callback")
def callback(
    code: Optional[str] = None,
    realmId: Optional[str] = None,
    state: Optional[str] = None,
    error: Optional[str] = None,
    db: Session = Depends(get_db),
):
    # Lands on the app's Connectors tab, which reads these query params.
    landing = f"{settings.FRONTEND_BASE_URL.rstrip('/')}/connectors"

    if error:
        return RedirectResponse(f"{landing}?quickbooks_error={quote(error[:64], safe='')}")
    if not code or not realmId or not state:
        return RedirectResponse(f"{landing}?quickbooks_error=missing_params")

    payload = _decode_state(state)
    if payload is None:
        return RedirectResponse(f"{landing}?quickbooks_error=invalid_state")

    try:
        tokens = exchange_code_for_tokens(code, settings.QBO_REDIRECT_URI)
    except Exception:
        return RedirectResponse(f"{landing}?quickbooks_error=token_exchange_failed")

    org_id = payload["org_id"]
    org_qb_sources = (
        db.query(models.DataSource)
        .filter(models.DataSource.org_id == org_id, models.DataSource.kind == "quickbooks")
        .all()
    )
    # Reconnecting the same company (e.g. after a revoked grant) updates its
    # existing DataSource rather than creating a duplicate; a different
    # realm (a second QBO company) gets its own row.
    ds = next((s for s in org_qb_sources if (s.config_json or {}).get("realm_id") == realmId), None)

    expires_at = datetime.utcnow() + timedelta(seconds=int(tokens.get("expires_in", 3600)))
    secret = encrypt(
        json.dumps(
            {
                "access_token": tokens["access_token"],
                "refresh_token": tokens["refresh_token"],
                "access_token_expires_at": expires_at.isoformat(),
            }
        )
    )

    if ds is not None:
        ds.secret_ciphertext = secret
        ds.config_json = {
            **(ds.config_json or {}),
            "realm_id": realmId,
            "environment": settings.QBO_ENVIRONMENT,
        }
    else:
        ds = models.DataSource(
            org_id=org_id,
            name="QuickBooks Online",
            kind="quickbooks",
            config_json={"realm_id": realmId, "environment": settings.QBO_ENVIRONMENT},
            secret_ciphertext=secret,
            status="unverified",
        )
        db.add(ds)
    db.flush()

    result = get_connector(ds).test_connection()
    apply_test_result(ds, result)
    from app.workflows import activity

    activity.record(db, org_id=org_id, event_type="connector_connected",
                    result=activity.SUCCESS if result.ok else activity.FAILURE,
                    actor_type=activity.ACTOR_USER, actor_user_id=payload.get("user_id"), data_source_id=ds.id,
                    connector_id="quickbooks",
                    summary=f"Authorised QuickBooks company {realmId}" + (
                        "." if result.ok else f", but reading it failed: {result.message}"))
    db.commit()

    return RedirectResponse(f"{landing}?quickbooks_connected={ds.id}")

"""Xero OAuth2: start it signed in (GET /connect), finish it unauthenticated
(GET /callback -- Xero's redirect can't carry our bearer token, so the
encrypted `state` says which org and user it's for).

One consent can grant several Xero organisations; each becomes (or updates)
its own ledger DataSource, so a group's entities can each be a Xero file.
"""
import json
from datetime import datetime, timedelta
from typing import Optional
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import RedirectResponse
from sqlalchemy.orm import Session

from app.api.quickbooks import _decode_state, _encode_state
from app.connectors.catalog import apply_test_result
from app.connectors.factory import xero_connector
from app.connectors.xero_connector import (build_authorize_url, exchange_code_for_tokens, list_tenants,
                                           tokens_json)
from app.core.auth import get_current_user
from app.core.config import settings
from app.core.crypto import encrypt
from app.db import models
from app.db.session import get_db
from app.workflows import activity

router = APIRouter(prefix="/api/sources/xero", tags=["xero"])


@router.get("/connect")
def connect(user: models.User = Depends(get_current_user)):
    if not (settings.XERO_CLIENT_ID and settings.XERO_CLIENT_SECRET and settings.XERO_REDIRECT_URI):
        raise HTTPException(status_code=500, detail="Xero isn't configured on this Sidwell server "
                                                    "(XERO_CLIENT_ID / XERO_CLIENT_SECRET / XERO_REDIRECT_URI).")
    return {"authorize_url": build_authorize_url(_encode_state(user.org_id, user.id), settings.XERO_REDIRECT_URI)}


@router.get("/callback")
def callback(code: Optional[str] = None, state: Optional[str] = None, error: Optional[str] = None,
             db: Session = Depends(get_db)):
    landing = f"{settings.FRONTEND_BASE_URL.rstrip('/')}/connectors"
    if error:
        return RedirectResponse(f"{landing}?xero_error={quote(error[:64], safe='')}")
    if not code or not state:
        return RedirectResponse(f"{landing}?xero_error=missing_params")
    payload = _decode_state(state)
    if payload is None:
        return RedirectResponse(f"{landing}?xero_error=invalid_state")
    try:
        tokens = exchange_code_for_tokens(code, settings.XERO_REDIRECT_URI)
        tenants = list_tenants(tokens["access_token"])
    except Exception:
        return RedirectResponse(f"{landing}?xero_error=token_exchange_failed")
    if not tenants:
        return RedirectResponse(f"{landing}?xero_error=no_organisation")

    org_id = payload["org_id"]
    expires_at = datetime.utcnow() + timedelta(seconds=int(tokens.get("expires_in", 1800)))
    secret = encrypt(json.dumps(tokens_json(tokens["access_token"], tokens.get("refresh_token"), expires_at)))
    existing = {(s.config_json or {}).get("tenant_id"): s for s in
                db.query(models.DataSource).filter_by(org_id=org_id, kind="xero")}
    first = None
    for t in tenants:
        ds = existing.get(t["tenantId"])
        cfg = {"tenant_id": t["tenantId"], "tenant_name": t.get("tenantName")}
        if ds is None:
            ds = models.DataSource(org_id=org_id, name=f"Xero: {t.get('tenantName') or t['tenantId']}", kind="xero",
                                   config_json=cfg, status="unverified")
            db.add(ds)
        else:
            ds.config_json = {**(ds.config_json or {}), **cfg}
        # Xero tokens cover every organisation the user granted; each source keeps a copy.
        ds.secret_ciphertext = secret
        db.flush()
        conn = xero_connector(ds)
        result = conn.test_connection()
        if result.ok and conn.currency:
            ds.config_json = {**ds.config_json, "currency": conn.currency}
        apply_test_result(ds, result)
        activity.record(db, org_id=org_id, event_type="connector_connected",
                        result=activity.SUCCESS if result.ok else activity.FAILURE,
                        actor_type=activity.ACTOR_USER, actor_user_id=payload.get("user_id"), data_source_id=ds.id,
                        connector_id="xero", summary=f"Authorised Xero organisation {t.get('tenantName')}" + (
                            "." if result.ok else f", but reading it failed: {result.message}"))
        first = first or ds
    db.commit()
    return RedirectResponse(f"{landing}?xero_connected={first.id}")

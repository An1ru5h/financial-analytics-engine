"""Firm single sign-on over OpenID Connect (Microsoft Entra ID, Okta, any
standards-compliant IdP), for deployments where people sign in with their
company account instead of Firebase.

The browser does the authorization-code + PKCE flow against the IdP and sends
the ID token as the bearer token. Here we verify it: signature against the
IdP's published keys (JWKS), issuer, audience (our client id) and expiry.

Directory groups (or app roles) in the token decide, at every sign-in:
- the Sidwell role: anyone in OIDC_ADMIN_GROUPS is an owner, everyone else a member;
- consolidation entity scope: a group named OIDC_ENTITY_GROUP_PREFIX + code
  (e.g. "sidwell-entity-IN01") limits the user to that entity. Users with no
  such group see the whole group (CFO, group controller).
"""
from __future__ import annotations

import json
import logging
import time
import urllib.request
from typing import List, Optional

import jwt

from app.core import egress
from app.core.config import settings

logger = logging.getLogger("sidwell.oidc")

_discovery: dict = {}
_discovered_at = 0.0
_jwks_client: Optional[jwt.PyJWKClient] = None
_TTL = 3600


def _fetch_json(url: str) -> dict:
    egress.check(url, "single sign-on")
    req = urllib.request.Request(url, headers={"User-Agent": "Sidwell-Backend/1.0", "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=5) as r:
        return json.loads(r.read().decode("utf-8"))


def discovery() -> dict:
    global _discovery, _discovered_at
    if _discovery and time.time() - _discovered_at < _TTL:
        return _discovery
    issuer = settings.OIDC_ISSUER.rstrip("/")
    _discovery = _fetch_json(f"{issuer}/.well-known/openid-configuration")
    _discovered_at = time.time()
    return _discovery


def _jwks() -> jwt.PyJWKClient:
    global _jwks_client
    if _jwks_client is None:
        url = settings.OIDC_JWKS_URL or discovery()["jwks_uri"]
        egress.check(url, "single sign-on keys")
        _jwks_client = jwt.PyJWKClient(url, cache_keys=True, lifespan=_TTL)
    return _jwks_client


def groups_from(claims: dict) -> List[str]:
    raw = claims.get(settings.OIDC_GROUPS_CLAIM) or []
    if isinstance(raw, str):
        raw = [raw]
    return [str(g) for g in raw]


def verify(token: str, key=None) -> Optional[dict]:
    """The verified claims, or None. `key` is for tests (skips the JWKS fetch)."""
    try:
        signing_key = key if key is not None else _jwks().get_signing_key_from_jwt(token).key
        return jwt.decode(token, key=signing_key, algorithms=["RS256", "ES256", "PS256"],
                          audience=settings.OIDC_CLIENT_ID, issuer=settings.OIDC_ISSUER.rstrip("/"),
                          options={"require": ["exp", "iat", "sub"]}, leeway=30)
    except jwt.ExpiredSignatureError:
        logger.info("Rejected SSO token: expired")
    except Exception as e:
        logger.warning("SSO token verification failed (%s): %s", type(e).__name__, e)
    return None


def role_for(groups: List[str]) -> Optional[str]:
    """owner/member from directory groups, or None when no admin groups are configured."""
    if not settings.OIDC_ADMIN_GROUPS:
        return None
    return "owner" if set(groups) & set(settings.OIDC_ADMIN_GROUPS) else "member"


def entity_codes_for(groups: List[str]) -> List[str]:
    prefix = settings.OIDC_ENTITY_GROUP_PREFIX
    return sorted({g[len(prefix):].upper() for g in groups if prefix and g.startswith(prefix) and len(g) > len(prefix)})


def public_config() -> dict:
    """What the browser needs to start sign-in. Nothing secret: PKCE needs no client secret."""
    if settings.AUTH_PROVIDER != "oidc":
        return {"provider": settings.AUTH_PROVIDER}
    return {"provider": "oidc", "issuer": settings.OIDC_ISSUER.rstrip("/"), "client_id": settings.OIDC_CLIENT_ID,
            "scopes": settings.OIDC_SCOPES, "label": settings.OIDC_LABEL}

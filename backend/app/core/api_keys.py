"""Keys for Sidwell's public API.

A key looks like `sid_live_` followed by 43 random characters (256 bits).
Only its SHA-256 hash is stored, which is safe for a secret this long and
random (no salt or slow hash needed: there's nothing to guess). The first
characters are kept as `prefix` so a key can be recognised in lists and logs.

Scopes limit what a key can do. Signing off a close is deliberately not a
scope: approval stays with a person, in the app.
"""
from __future__ import annotations

import hashlib
import hmac
import secrets
from datetime import datetime
from typing import Optional, Tuple

from sqlalchemy.orm import Session

from app.db import models

KEY_PREFIX = "sid_live_"
PREFIX_LENGTH = len(KEY_PREFIX) + 6  # what's shown: "sid_live_Ab3dE9"

SCOPES = {
    "close:read": "Read ledgers, close periods, tie-outs, variances with their explanations, and evidence packs.",
    "close:run": "Open close periods and run the close.",
    "files:write": "Upload ledger exports (trial balance, GL detail, chart of accounts), bank statements, budgets "
                   "and signed-off numbers.",
}


def generate() -> Tuple[str, str, str]:
    """A new key: (secret, prefix, hash). The secret is shown once and never stored."""
    secret = KEY_PREFIX + secrets.token_urlsafe(32)
    return secret, secret[:PREFIX_LENGTH], hash_secret(secret)


def hash_secret(secret: str) -> str:
    return hashlib.sha256(secret.encode("utf-8")).hexdigest()


def looks_like_key(value: Optional[str]) -> bool:
    return bool(value) and value.startswith(KEY_PREFIX) and 40 <= len(value) <= 80


class KeyRejected(Exception):
    """The key can't be used; the message says why, without revealing whether it exists elsewhere."""


def authenticate(db: Session, secret: str) -> Tuple[models.ApiKey, models.User]:
    """The key and the person it acts for, or KeyRejected."""
    if not looks_like_key(secret):
        raise KeyRejected("That isn't a Sidwell API key. Keys start with sid_live_.")
    digest = hash_secret(secret)
    key = db.query(models.ApiKey).filter(models.ApiKey.secret_hash == digest).first()
    if not key or not hmac.compare_digest(key.secret_hash, digest):
        raise KeyRejected("This API key isn't valid.")
    if key.revoked_at:
        raise KeyRejected("This API key was revoked.")
    if key.expires_at and key.expires_at <= datetime.utcnow():
        raise KeyRejected("This API key has expired.")
    user = db.get(models.User, key.created_by_user_id)
    if not user or user.org_id != key.org_id:
        raise KeyRejected("The person who created this API key is no longer in the organisation, so it stopped "
                          "working. Create a new key.")
    return key, user


def serialize(key: models.ApiKey, db: Session) -> dict:
    creator = db.get(models.User, key.created_by_user_id)
    return {
        "id": key.id, "name": key.name, "prefix": key.prefix, "scopes": list(key.scopes or []),
        "created_by": (creator.name or creator.email) if creator else None,
        "created_at": _iso(key.created_at), "expires_at": _iso(key.expires_at),
        "last_used_at": _iso(key.last_used_at), "revoked_at": _iso(key.revoked_at),
        "status": "revoked" if key.revoked_at else (
            "expired" if key.expires_at and key.expires_at <= datetime.utcnow() else "active"),
    }


def _iso(d: Optional[datetime]) -> Optional[str]:
    return d.isoformat() + "Z" if d else None

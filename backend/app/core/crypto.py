"""Symmetric encryption for data-source credentials at rest.

Uses Fernet (AES-128-CBC + HMAC). The key comes from APP_SECRET_KEY. If it is
unset we fall back to a process-local ephemeral key so local dev still runs —
credentials then simply do not survive a restart, which is acceptable for dev
but must never happen in production (set APP_SECRET_KEY).
"""
import base64
import hashlib
import logging
from typing import Optional

from cryptography.fernet import Fernet, InvalidToken

from app.core.config import settings

logger = logging.getLogger(__name__)


def _derive_key(raw: str) -> bytes:
    """Accept either a real Fernet key or an arbitrary string (hashed to 32 bytes)."""
    try:
        if len(raw) == 44 and raw.endswith("="):
            Fernet(raw.encode())  # validates
            return raw.encode()
    except Exception:
        pass
    digest = hashlib.sha256(raw.encode()).digest()
    return base64.urlsafe_b64encode(digest)


if settings.APP_SECRET_KEY:
    _fernet = Fernet(_derive_key(settings.APP_SECRET_KEY))
else:
    logger.warning(
        "APP_SECRET_KEY is not set — using an ephemeral key. "
        "Stored data-source credentials will not survive a restart."
    )
    _fernet = Fernet(Fernet.generate_key())


def encrypt(plaintext: Optional[str]) -> Optional[str]:
    if plaintext is None or plaintext == "":
        return None
    return _fernet.encrypt(plaintext.encode()).decode()


def decrypt(ciphertext: Optional[str]) -> Optional[str]:
    if not ciphertext:
        return None
    try:
        return _fernet.decrypt(ciphertext.encode()).decode()
    except InvalidToken:
        logger.error("Failed to decrypt a stored credential (key rotated or corrupt).")
        return None

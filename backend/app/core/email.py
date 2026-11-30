"""Transactional email.

Uses Resend's HTTP API when RESEND_API_KEY is set. Without a key (local dev)
the message is logged instead of sent, so the OTP flow is testable end-to-end
without an email provider — the code is printed to the server log.

That dev fallback is deliberately refused in production: a sign-in code that
only appears in the server log is not a login anyone should be able to use.
"""

import logging

import requests

from app.core import egress

from app.core.config import settings

logger = logging.getLogger(__name__)

RESEND_ENDPOINT = "https://api.resend.com/emails"


class EmailNotConfigured(RuntimeError):
    pass


def send_email(to: str, subject: str, text: str, html: str | None = None) -> None:
    """Send one email. Raises EmailNotConfigured in prod when no provider is set."""
    if not settings.RESEND_API_KEY:
        if settings.ENVIRONMENT.lower() in {"production", "prod"}:
            raise EmailNotConfigured(
                "RESEND_API_KEY is not set — cannot send sign-in codes in production."
            )
        logger.warning("[dev email — not actually sent] to=%s subject=%s\n%s", to, subject, text)
        return

    payload = {
        "from": settings.OTP_FROM_EMAIL,
        "to": [to],
        "subject": subject,
        "text": text,
    }
    if html:
        payload["html"] = html

    resp = requests.post(
        egress.check(RESEND_ENDPOINT, "sign-in code email"),
        json=payload,
        headers={"Authorization": f"Bearer {settings.RESEND_API_KEY}"},
        timeout=10,
    )
    if resp.status_code >= 400:
        # Never log the body of an OTP email; the provider error is enough.
        logger.error("Resend rejected the message (%s): %s", resp.status_code, resp.text[:300])
        resp.raise_for_status()

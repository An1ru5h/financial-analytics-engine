"""Outbound network calls, checked against what the deployment allows.

In Sidwell's hosted service (DEPLOYMENT_MODE=cloud) every call is allowed. In a
customer's environment (DEPLOYMENT_MODE=private) a call may go only to:

- a host the customer named in EGRESS_ALLOWLIST (exact host, or ".example.com"
  for a domain and its subdomains), or
- a host that is plainly inside their network: a bare service name, a private
  IP address, or an internal DNS suffix (.internal, .local, .corp, .svc ...).

Everything else raises EgressBlocked and is logged, so a blocked call is
visible to the customer's operators rather than failing as a vague timeout.
This is a second line of defence: the customer's network policy should
enforce the same list.

Every outbound HTTP call in the backend goes through `check()` (or the
`get`/`post` helpers here), so this file is the one place to review what
Sidwell can reach.
"""
from __future__ import annotations

import logging
from typing import Iterable, Optional
from urllib.parse import urlparse

import requests

from app.core import config

logger = logging.getLogger("sidwell.egress")


class EgressBlocked(RuntimeError):
    """An outbound call to a host this deployment doesn't allow."""


def _host(url: str) -> str:
    return (urlparse(url).hostname or "").lower()


def host_allowed(host: str, allowlist: Optional[Iterable[str]] = None) -> bool:
    s = config.settings
    if not s.is_private:
        return True
    host = (host or "").lower().rstrip(".")
    if not host:
        return False
    if config._is_internal(host):
        return True
    for entry in (allowlist if allowlist is not None else s.EGRESS_ALLOWLIST):
        entry = entry.lower().strip()
        if entry.startswith("."):
            if host == entry[1:] or host.endswith(entry):
                return True
        elif host == entry:
            return True
    return False


def check(url: str, purpose: str) -> str:
    """Return `url` if this deployment may call it, else raise EgressBlocked."""
    host = _host(url)
    if host_allowed(host):
        return url
    logger.error("Blocked outbound call to %s (%s): not in EGRESS_ALLOWLIST", host or url, purpose)
    raise EgressBlocked(
        f"Sidwell isn't allowed to reach {host or url} ({purpose}) in this environment. "
        "An administrator can add it to EGRESS_ALLOWLIST."
    )


def get(url: str, purpose: str, **kwargs) -> requests.Response:
    return requests.get(check(url, purpose), **kwargs)


def post(url: str, purpose: str, **kwargs) -> requests.Response:
    return requests.post(check(url, purpose), **kwargs)

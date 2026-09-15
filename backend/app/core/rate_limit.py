"""Simple in-memory per-user sliding-window rate limiter.

Single-process only — fine for the current single-node deployment. If/when
the backend goes multi-node, replace the store with Redis (same interface).
"""
import time
import threading
from collections import defaultdict, deque

from fastapi import HTTPException

_lock = threading.Lock()
_hits: dict[str, deque] = defaultdict(deque)


def check_rate_limit(key: str, limit_per_minute: int) -> None:
    """Raise HTTP 429 if `key` has exceeded `limit_per_minute` in the last 60s."""
    now = time.monotonic()
    window_start = now - 60
    with _lock:
        hits = _hits[key]
        while hits and hits[0] < window_start:
            hits.popleft()
        if len(hits) >= limit_per_minute:
            raise HTTPException(
                status_code=429,
                detail="Rate limit exceeded — please slow down and try again shortly.",
            )
        hits.append(now)

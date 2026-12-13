"""In-memory sandbox sessions.

Nothing here touches disk or the database. A session ends when the user ends
it or after IDLE_SECONDS without use; then everything in it is dropped. A
restart of the server drops every session, which the API reports as
`session_expired`. Single-process only, like app/core/rate_limit.py.
"""
from __future__ import annotations

import secrets
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

IDLE_SECONDS = 2 * 60 * 60
MAX_FILE_BYTES = 10 * 1024 * 1024
MAX_SESSION_BYTES = 25 * 1024 * 1024
MAX_SESSIONS = 500


class SessionExpired(KeyError):
    pass


@dataclass
class SandboxSession:
    id: str
    source: str  # "sample" | "upload" | "connection"
    quarter: str
    owner_uid: Optional[str]
    created_at: float = field(default_factory=time.time)
    created_iso: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat(timespec="seconds"))
    last_used: float = field(default_factory=time.time)
    files: Dict[str, dict] = field(default_factory=dict)      # kind -> filename, sha256, size, rows, issues, preview
    raw: Dict[str, Any] = field(default_factory=dict)         # parsed, NOT yet scrubbed; dropped on scrub
    data: Dict[str, Any] = field(default_factory=dict)        # scrubbed working data
    bytes_total: int = 0
    scrub_report: Optional[dict] = None
    masked_in: Optional[str] = None  # "browser" (uploads), "server" (sample and pulled ledgers)
    context: Dict[str, str] = field(default_factory=dict)
    context_saved: bool = False
    params: Dict[str, Dict[str, float]] = field(default_factory=dict)
    ai_enabled: bool = False
    results: Optional[dict] = None
    first_results_at: Optional[float] = None
    signoffs: Dict[str, dict] = field(default_factory=dict)
    actions: Dict[str, dict] = field(default_factory=dict)  # "flag:<id>" or "tieout:<entity|month|figure>"
    audit: List[dict] = field(default_factory=list)
    lock: threading.RLock = field(default_factory=threading.RLock)


_sessions: Dict[str, SandboxSession] = {}
_lock = threading.Lock()


def _sweep(now: float) -> None:
    for sid in [s for s, v in _sessions.items() if now - v.last_used > IDLE_SECONDS]:
        _sessions.pop(sid, None)


def create(source: str, quarter: str, owner_uid: Optional[str]) -> SandboxSession:
    now = time.time()
    with _lock:
        _sweep(now)
        if len(_sessions) >= MAX_SESSIONS:
            oldest = min(_sessions.values(), key=lambda s: s.last_used)
            _sessions.pop(oldest.id, None)
        s = SandboxSession(id=secrets.token_urlsafe(24), source=source, quarter=quarter, owner_uid=owner_uid)
        _sessions[s.id] = s
        return s


def get(sid: str) -> SandboxSession:
    now = time.time()
    with _lock:
        s = _sessions.get(sid)
        if s is None or now - s.last_used > IDLE_SECONDS:
            _sessions.pop(sid, None)
            raise SessionExpired(sid)
        s.last_used = now
        return s


def end(sid: str) -> bool:
    with _lock:
        return _sessions.pop(sid, None) is not None


def clear() -> None:
    with _lock:
        _sessions.clear()

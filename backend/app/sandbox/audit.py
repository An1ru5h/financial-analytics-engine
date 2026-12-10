"""The session's audit log: what was done, when, on which data, and the rule or
reason behind it. Hash-chained like app/consolidation/audit.py, but kept in
the session only."""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from typing import List, Optional


def _digest(prev: str, entry: dict) -> str:
    body = json.dumps({k: entry[k] for k in ("seq", "at", "step", "action", "data", "rule", "reason", "outcome")},
                      sort_keys=True, default=str)
    return hashlib.sha256((prev + body).encode()).hexdigest()


def append(log: List[dict], step: str, action: str, *, data: Optional[dict] = None, rule: Optional[dict] = None,
           reason: str = "", outcome: str = "", by: str = "") -> dict:
    prev = log[-1]["hash"] if log else "0" * 64
    entry = {"seq": len(log) + 1, "at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "step": step,
             "action": action, "data": data or {}, "rule": rule, "reason": reason, "outcome": outcome, "by": by}
    entry["prev_hash"] = prev
    entry["hash"] = _digest(prev, entry)
    log.append(entry)
    return entry


def verify(log: List[dict]) -> bool:
    prev = "0" * 64
    for e in log:
        if e["prev_hash"] != prev or _digest(prev, e) != e["hash"]:
            return False
        prev = e["hash"]
    return True

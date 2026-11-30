"""Hash-chained audit trail.

Every entry stores sha256(prev_hash + canonical JSON of its own content). The
first entry chains from GENESIS. verify() recomputes the chain, so any edit,
deletion or reordering of an earlier row is found and pinpointed.
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime
from typing import Any, Dict, Optional

from sqlalchemy.orm import Session

from app.db import models

GENESIS = "0" * 64


def _digest(prev_hash: str, seq: int, event_type: str, actor_user_id: Optional[int],
            payload: Dict[str, Any], created_at: str) -> str:
    body = json.dumps({"seq": seq, "event_type": event_type, "actor_user_id": actor_user_id,
                       "payload": payload, "created_at": created_at},
                      sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256((prev_hash + body).encode()).hexdigest()


def append(db: Session, org_id: int, event_type: str, actor_user_id: Optional[int],
           payload: Dict[str, Any]) -> models.AuditChainEntry:
    """Add an entry (flushes, doesn't commit). Concurrent appends for one org
    collide on the (org_id, seq) unique constraint rather than forking the chain."""
    last = (db.query(models.AuditChainEntry).filter_by(org_id=org_id)
            .order_by(models.AuditChainEntry.seq.desc()).first())
    seq = (last.seq + 1) if last else 1
    prev = last.hash if last else GENESIS
    payload = json.loads(json.dumps(payload, default=str))  # store exactly what was hashed
    created_at = datetime.utcnow().isoformat(timespec="microseconds")
    row = models.AuditChainEntry(org_id=org_id, seq=seq, event_type=event_type, actor_user_id=actor_user_id,
                                 payload_json=payload, created_at=created_at, prev_hash=prev,
                                 hash=_digest(prev, seq, event_type, actor_user_id, payload, created_at))
    db.add(row)
    db.flush()
    return row


def verify(db: Session, org_id: int) -> Dict[str, Any]:
    rows = (db.query(models.AuditChainEntry).filter_by(org_id=org_id)
            .order_by(models.AuditChainEntry.seq).all())
    prev = GENESIS
    for i, r in enumerate(rows, 1):
        if r.seq != i:
            return {"ok": False, "entries": len(rows), "broken_at": i, "reason": f"Entry {i} is missing"}
        if r.prev_hash != prev:
            return {"ok": False, "entries": len(rows), "broken_at": r.seq,
                    "reason": f"Entry {r.seq} doesn't chain from entry {r.seq - 1}"}
        if _digest(prev, r.seq, r.event_type, r.actor_user_id, r.payload_json, r.created_at) != r.hash:
            return {"ok": False, "entries": len(rows), "broken_at": r.seq,
                    "reason": f"Entry {r.seq} was changed after it was written"}
        prev = r.hash
    return {"ok": True, "entries": len(rows), "head": prev, "broken_at": None, "reason": None}

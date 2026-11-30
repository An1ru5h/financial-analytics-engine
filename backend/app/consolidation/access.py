"""Entity-scoped access for consolidation.

A user with no EntityAccess rows has group-wide access (CFO, group
controller). A user with rows sees and works on only those entities: their
mappings, their translated figures, the intercompany pairs and eliminations
they're part of. Group-wide actions -- running and approving the
consolidation, rates, the consolidated TB, the evidence pack -- need
group-wide access.
"""
from __future__ import annotations

from typing import Iterable, Optional, Set

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.db import models


def allowed_codes(db: Session, user: models.User) -> Optional[Set[str]]:
    """None for group-wide access, else the entity codes this user may see."""
    rows = db.query(models.EntityAccess).filter_by(user_id=user.id).all()
    return {r.entity_code for r in rows} if rows else None


def require_group_wide(db: Session, user: models.User, what: str = "do this") -> None:
    if allowed_codes(db, user) is not None:
        raise HTTPException(status_code=403, detail=f"You have access to some entities only, so you can't {what}. "
                                                    "Ask a group-wide user.")


def require_entity(db: Session, user: models.User, entity: models.GroupEntity) -> None:
    codes = allowed_codes(db, user)
    if codes is not None and entity.code not in codes:
        raise HTTPException(status_code=404, detail="Entity not found")


def set_codes(db: Session, user: models.User, codes: Iterable[str], source: str) -> None:
    """Replace the user's rows from `source` with `codes` (rows from the other source are kept)."""
    want = {c.strip().upper() for c in codes if c and c.strip()}
    have = {r.entity_code: r for r in db.query(models.EntityAccess).filter_by(user_id=user.id, source=source)}
    for code, row in have.items():
        if code not in want:
            db.delete(row)
    for code in want - set(have):
        db.add(models.EntityAccess(org_id=user.org_id, user_id=user.id, entity_code=code, source=source))
    db.flush()


def scope_run(run: dict, codes: Optional[Set[str]]) -> dict:
    """The run as an entity-scoped user may see it."""
    if codes is None:
        return run
    tb = run["consolidated_tb"]
    rows = []
    for r in tb["rows"]:
        by = {k: v for k, v in r["by_entity"].items() if k in codes}
        if by:
            rows.append({**r, "by_entity": by, "aggregate": None, "eliminations_approved": None,
                         "eliminations_proposed": None, "consolidated": None, "pro_forma": None})
    return {
        **run,
        "scoped_to": sorted(codes),
        "translations": [t for t in run["translations"] if t["code"] in codes],
        "intercompany": [m for m in run["intercompany"] if m["entity_a"] in codes or m["entity_b"] in codes],
        "eliminations": [e for e in run["eliminations"]
                         if {l.get("entity_code") for l in e["lines"]} & codes],
        "consolidated_tb": {"rows": rows, "out_of_balance": None, "pro_forma_out_of_balance": None},
        "summary": {**run["summary"], "cta_total": None},
        "blockers": [], "warnings": [w for w in run["warnings"] if any(c in w for c in codes)],
    }

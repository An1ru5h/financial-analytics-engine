"""The Connectors hub: one call returns the connector catalog (what can be
connected, how, and with what access) joined with this org's existing
connections, so the frontend renders entirely from data.

Connection lifecycle actions stay on the existing per-source endpoints
(app/api/sources.py, app/api/quickbooks.py, app/api/ingestion.py) -- this
router is read-only and adds no second way to mutate a DataSource.
"""
from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.api.sources import _serialize as serialize_source
from app.connectors.catalog import CATALOG, CATEGORIES, spec_for_kind
from app.core.auth import get_current_user
from app.db import models
from app.db.session import get_db
from app.engine.resolver import ensure_sample_source

router = APIRouter(prefix="/api/connectors", tags=["connectors"])


# Not shown on the Connectors page: roadmap cards that can't be connected, and
# Slack, which isn't part of the finance workflow yet.
HIDDEN = {s.id for s in CATALOG if s.status == "planned"} | {"slack"}


@router.get("")
def list_connectors(db: Session = Depends(get_db), user: models.User = Depends(get_current_user)):
    ensure_sample_source(db, user.org_id)
    sources = (
        db.query(models.DataSource)
        .filter(models.DataSource.org_id == user.org_id)
        .order_by(models.DataSource.id)
        .all()
    )
    by_connector = {}
    for src in sources:
        spec = spec_for_kind(src.kind)
        if spec is not None:
            by_connector.setdefault(spec.id, []).append(serialize_source(src))

    connectors = []
    for spec in CATALOG:
        if spec.id in HIDDEN and spec.id not in by_connector:
            continue
        d = spec.as_dict()
        d["connections"] = by_connector.get(spec.id, [])
        connectors.append(d)

    return {
        "categories": CATEGORIES,
        "connectors": connectors,
        "viewer": {"role": user.role, "can_manage_permissions": user.role == "owner"},
    }

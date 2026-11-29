"""Append-only activity-event recording for connectors and workflows."""

from __future__ import annotations

import logging
from datetime import datetime
from typing import Any, Dict, List, Optional

from sqlalchemy.orm import Session

from app.db import models

logger = logging.getLogger("sidwell.workflows.activity")

# Result constants
SUCCESS = "success"
FAILURE = "failure"
PENDING = "pending"
INFO = "info"

# Actor-type constants
ACTOR_SIDWELL = "sidwell"
ACTOR_USER = "user"
ACTOR_API_KEY = "api_key"  # a public API call; actor_user_id is the key's creator
ACTOR_SYSTEM = "system"


def record(
    db: Session,
    *,
    org_id: int,
    event_type: str,
    result: str = INFO,
    actor_type: str = ACTOR_SYSTEM,
    actor_user_id: Optional[int] = None,
    workflow_id: Optional[int] = None,
    run_id: Optional[int] = None,
    step_key: Optional[str] = None,
    data_source_id: Optional[int] = None,
    connector_id: Optional[str] = None,
    summary: str = "",
    details: Optional[Dict[str, Any]] = None,
) -> models.ActivityEvent:
    """Write a single activity event row and flush (but don't commit)."""
    # An action taken through the public API is recorded as the API key's, with
    # the key named, though the person it acts for is still actor_user_id.
    from app.public_api.auth import current_key

    key = current_key.get()
    if key and actor_type == ACTOR_USER:
        actor_type = ACTOR_API_KEY
        details = {**(details or {}), "api_key": {"id": key["id"], "prefix": key["prefix"], "name": key["name"]}}
        if summary:
            summary = f"{summary} (via API key {key['prefix']}…)"
    evt = models.ActivityEvent(
        org_id=org_id,
        event_type=event_type,
        result=result,
        actor_type=actor_type,
        actor_user_id=actor_user_id,
        workflow_id=workflow_id,
        run_id=run_id,
        step_key=step_key,
        data_source_id=data_source_id,
        connector_id=connector_id,
        summary=summary,
        details_json=details,
    )
    db.add(evt)
    db.flush()
    logger.debug("activity %s %s org=%s ds=%s", event_type, result, org_id, data_source_id)
    return evt


def list_events(
    db: Session,
    *,
    org_id: int,
    data_source_id: Optional[int] = None,
    workflow_id: Optional[int] = None,
    limit: int = 50,
    since_id: Optional[int] = None,
) -> List[models.ActivityEvent]:
    """Return recent activity events, newest first.

    `since_id` returns only events newer than that id, which is what a poller
    wants: it cannot miss an event the way a timestamp cursor can when two
    events share a second, and it stays cheap no matter how long a tab is left
    open. Ids are monotonic, so "newer" is well defined.
    """
    q = db.query(models.ActivityEvent).filter(models.ActivityEvent.org_id == org_id)
    if data_source_id is not None:
        q = q.filter(models.ActivityEvent.data_source_id == data_source_id)
    if workflow_id is not None:
        q = q.filter(models.ActivityEvent.workflow_id == workflow_id)
    if since_id is not None:
        q = q.filter(models.ActivityEvent.id > since_id)
    return q.order_by(models.ActivityEvent.created_at.desc()).limit(limit).all()

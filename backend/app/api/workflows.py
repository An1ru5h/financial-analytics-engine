"""Workflows and Activity Events API endpoints."""

from typing import Optional
from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.core.auth import get_current_user
from app.db import models
from app.db.session import get_db
from app.workflows import activity

router = APIRouter(prefix="/api/workflows", tags=["workflows"])
activity_router = APIRouter(prefix="/api/activity", tags=["activity"])


@router.get("")
def list_workflows(
    db: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    """List workflows for the user's organization. Recipes are the only kind
    that can be created today (see app/api/workbench.py)."""
    from app.api.workbench import list_recipes  # local import avoids a cycle at startup
    return list_recipes(db, user)


@activity_router.get("")
def get_activity_events(
    data_source_id: Optional[int] = Query(None),
    workflow_id: Optional[int] = Query(None),
    limit: int = Query(50, ge=1, le=200),
    since_id: Optional[int] = Query(
        None, ge=0, description="Only events newer than this id. For polling."),
    db: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    """Retrieve audit/activity events for the current organization."""
    events = activity.list_events(
        db,
        org_id=user.org_id,
        data_source_id=data_source_id,
        workflow_id=workflow_id,
        limit=limit,
        since_id=since_id,
    )
    return {
        "events": [
            {
                "id": evt.id,
                "event_type": evt.event_type,
                "type": evt.event_type,
                "result": evt.result,
                "actor_type": evt.actor_type,
                "actor_user_id": evt.actor_user_id,
                "workflow_id": evt.workflow_id,
                "run_id": evt.run_id,
                "step_key": evt.step_key,
                "data_source_id": evt.data_source_id,
                "connector_id": evt.connector_id,
                "summary": evt.summary,
                "message": evt.summary,
                "details": evt.details_json,
                "timestamp": evt.created_at.isoformat() if evt.created_at else None,
                "created_at": evt.created_at.isoformat() if evt.created_at else None,
            }
            for evt in events
        ]
    }

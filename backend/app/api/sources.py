import datetime
import json
import logging
from typing import Any, Dict, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, field_validator
from sqlalchemy.orm import Session

from app.connectors.catalog import CAP_EDIT, apply_test_result, redact_secrets, spec_for_kind
from app.connectors.factory import ACTION_KINDS, SUPPORTED_KINDS, connector_from_params, get_connector
from app.connectors.mcp_server import SESSION_TTL_SECONDS, TOOL_NAMES, spawn_mcp_server
from app.core.auth import get_current_user, require_owner
from app.core.crypto import decrypt, encrypt
from app.db import models
from app.db.session import get_db
from app.engine.resolver import ensure_sample_source
from app.tasks.pull import FREQUENCIES, run_pull, sub_hourly_refusal
from app.tasks.scheduler import sync_jobs_from_db
from app.workflows import activity

logger = logging.getLogger("sidwell.api.sources")

router = APIRouter(prefix="/api/sources", tags=["sources"])


class SourceConfig(BaseModel):
    host: Optional[str] = Field(None, max_length=255)
    port: Optional[int] = Field(None, ge=1, le=65535)
    database: Optional[str] = Field(None, max_length=255)
    username: Optional[str] = Field(None, max_length=255)
    schema_name: Optional[str] = Field(None, max_length=255)  # maps to config["schema"]
    # Whitelisted: the value is spliced into the connection URL's query string.
    sslmode: Optional[Literal["disable", "allow", "prefer", "require", "verify-ca", "verify-full"]] = None


class SourceCreate(BaseModel):
    name: str = Field(..., max_length=100)
    kind: str  # postgres | mysql
    config: SourceConfig
    password: Optional[str] = Field(None, max_length=1024)
    enable_mcp: bool = False


class SourceUpdate(BaseModel):
    name: Optional[str] = Field(None, max_length=100)
    config: Optional[SourceConfig] = None
    # Omitted/empty keeps the stored password.
    password: Optional[str] = Field(None, max_length=1024)


class TestRequest(BaseModel):
    kind: str
    config: SourceConfig
    password: Optional[str] = Field(None, max_length=1024)


class ScheduleRequest(BaseModel):
    table_name: str
    frequency: str  # 5min | 15min | hourly | daily | weekly
    is_active: bool = True

    @field_validator("frequency")
    @classmethod
    def _check_frequency(cls, v: str) -> str:
        if v not in FREQUENCIES:
            raise ValueError(f"frequency must be one of {sorted(FREQUENCIES)}")
        return v


def _config_dict(cfg: SourceConfig) -> Dict[str, Any]:
    d = cfg.model_dump(exclude_none=True)
    if "schema_name" in d:
        d["schema"] = d.pop("schema_name")
    return d


def _serialize(src: models.DataSource) -> dict:
    cfg = dict(src.config_json or {})
    spec = spec_for_kind(src.kind)
    return {
        "id": src.id,
        "name": src.name,
        "kind": src.kind,
        "connector_id": spec.id if spec else None,
        "status": src.status,
        "status_detail": src.status_detail,
        "host": cfg.get("host"),
        "port": cfg.get("port"),
        "database": cfg.get("database"),
        "schema": cfg.get("schema"),
        "username": cfg.get("username"),
        "realm_id": cfg.get("realm_id"),
        "environment": cfg.get("environment"),
        "tenant_name": cfg.get("tenant_name"),
        "currency": cfg.get("currency"),
        "original_filename": cfg.get("original_filename"),
        "webhook_hint": cfg.get("webhook_hint"),
        "verified_at": cfg.get("verified_at"),
        "has_credentials": bool(src.secret_ciphertext),
        "last_tested_at": src.last_tested_at.isoformat() if src.last_tested_at else None,
        "created_at": src.created_at.isoformat() if src.created_at else None,
        "dataset_count": len(src.datasets),
        "built_in": src.kind == "sample",
        "write_enabled": src.write_enabled,
        "schedule": _serialize_pull(src.scheduled_pull) if src.scheduled_pull else None,
    }


@router.get("")
def list_sources(db: Session = Depends(get_db), user: models.User = Depends(get_current_user)):
    ensure_sample_source(db, user.org_id)
    sources = (
        db.query(models.DataSource)
        .filter(models.DataSource.org_id == user.org_id, models.DataSource.kind.notin_(ACTION_KINDS))
        .order_by(models.DataSource.id)
        .all()
    )
    return [_serialize(s) for s in sources]


@router.post("/test")
def test_unsaved(req: TestRequest, user: models.User = Depends(get_current_user)):
    if req.kind not in SUPPORTED_KINDS:
        raise HTTPException(status_code=400, detail=f"Unsupported kind. Supported: {SUPPORTED_KINDS}")
    connector = connector_from_params(req.kind, _config_dict(req.config), req.password)
    result = connector.test_connection()
    result.message = redact_secrets(result.message)
    return result.as_dict()


@router.post("")
def create_source(
    req: SourceCreate, db: Session = Depends(get_db), user: models.User = Depends(get_current_user)
):
    if req.kind not in ("postgres", "postgresql", "mysql"):
        raise HTTPException(status_code=400, detail="kind must be 'postgres' or 'mysql'")

    src = models.DataSource(
        org_id=user.org_id,
        name=req.name.strip() or f"{req.kind} source",
        kind=req.kind,
        config_json=_config_dict(req.config),
        secret_ciphertext=encrypt(req.password),
        status="unverified",
    )
    db.add(src)
    db.flush()

    result = get_connector(src).test_connection()
    apply_test_result(src, result)
    spec = spec_for_kind(src.kind)
    activity.record(db, org_id=user.org_id, event_type="connector_connected",
                    result=activity.SUCCESS if result.ok else activity.FAILURE,
                    actor_type=activity.ACTOR_USER, actor_user_id=user.id, data_source_id=src.id,
                    connector_id=spec.id if spec else src.kind,
                    summary=f"Connected '{src.name}'" + ("." if result.ok else f", but the first test failed: {result.message}"))
    db.commit()
    db.refresh(src)

    payload = _serialize(src)
    payload["test_result"] = result.as_dict()
    if req.enable_mcp:
        session = spawn_mcp_server(src)
        payload["mcp"] = {
            "session_token": session.token,
            "url": f"/api/mcp/{session.token}",
            "tools": list(TOOL_NAMES),
            "expires_in_seconds": SESSION_TTL_SECONDS,
        }
    return payload


@router.post("/{source_id}/test")
def test_saved(
    source_id: int, db: Session = Depends(get_db), user: models.User = Depends(get_current_user)
):
    src = _owned_source(db, user, source_id)
    was = src.status
    result = get_connector(src).test_connection()
    apply_test_result(src, result)
    if src.status != was:
        spec = spec_for_kind(src.kind)
        activity.record(db, org_id=user.org_id,
                        event_type="connector_restored" if result.ok else f"connector_{src.status}",
                        result=activity.SUCCESS if result.ok else activity.FAILURE,
                        actor_type=activity.ACTOR_USER, actor_user_id=user.id, data_source_id=src.id,
                        connector_id=spec.id if spec else src.kind,
                        summary=f"'{src.name}' is now {src.status.replace('_', ' ')}" + (
                            "." if result.ok else f": {result.message}"))
    db.commit()
    return result.as_dict()


# Changing where a stored password is sent must re-enter it -- otherwise
# anyone in the org could point an existing connection at a host they
# control and have Sidwell hand it the saved credential.
_CREDENTIAL_BOUND_KEYS = ("host", "port", "username")


@router.patch("/{source_id}")
def update_source(
    source_id: int,
    req: SourceUpdate,
    db: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    """Rename a connection, or update its connection settings / credentials
    in place (re-authenticate). Settings changes are re-tested immediately."""
    src = _owned_source(db, user, source_id)
    if src.kind == "sample":
        raise HTTPException(status_code=400, detail="The built-in sample source cannot be edited.")

    if req.name is not None:
        name = req.name.strip()
        if not name:
            raise HTTPException(status_code=400, detail="Name cannot be empty.")
        src.name = name

    retest = False
    if req.config is not None or req.password:
        spec = spec_for_kind(src.kind)
        if spec is None or CAP_EDIT not in spec.capabilities:
            raise HTTPException(
                status_code=400,
                detail=f"'{src.kind}' connections can't be edited here — reconnect instead.",
            )
        if req.config is not None:
            new_cfg = _config_dict(req.config)
            old_cfg = dict(src.config_json or {})
            if not new_cfg.get("host") or not new_cfg.get("database"):
                raise HTTPException(status_code=400, detail="Host and database are required.")
            moved = any(new_cfg.get(k) != old_cfg.get(k) for k in _CREDENTIAL_BOUND_KEYS)
            if moved and src.secret_ciphertext and not req.password:
                raise HTTPException(
                    status_code=400,
                    detail="Re-enter the password when changing the host, port or username.",
                )
            src.config_json = new_cfg
        if req.password:
            src.secret_ciphertext = encrypt(req.password)
        retest = True

    result = None
    if retest:
        result = get_connector(src).test_connection()
        apply_test_result(src, result)
    db.commit()
    db.refresh(src)
    payload = _serialize(src)
    if result is not None:
        payload["test_result"] = result.as_dict()
    return payload


@router.get("/{source_id}/tables")
def list_source_tables(
    source_id: int, db: Session = Depends(get_db), user: models.User = Depends(get_current_user)
):
    src = _owned_source(db, user, source_id)
    try:
        tables = get_connector(src).list_tables()
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"Introspection failed: {e}")
    registered = {
        d.physical_name
        for d in db.query(models.Dataset).filter(models.Dataset.data_source_id == src.id).all()
    }
    return [{**t.as_dict(), "registered": t.name in registered} for t in tables]


def _serialize_pull(pull: models.ScheduledPull) -> dict:
    return {
        "id": pull.id,
        "data_source_id": pull.data_source_id,
        "table_name": pull.table_name,
        "frequency": pull.frequency,
        "is_active": pull.is_active,
        "last_run": pull.last_run.isoformat() if pull.last_run else None,
        "last_status": pull.last_status,
        "last_error": pull.last_error,
        "next_run": pull.next_run.isoformat() if pull.next_run else None,
        "consecutive_failures": pull.consecutive_failures,
        "staging_table_name": pull.staging_table_name,
    }


@router.post("/{source_id}/schedule")
def create_or_update_schedule(
    source_id: int,
    req: ScheduleRequest,
    db: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    """Create or update the recurring pull for this source (one per source --
    scheduling a different table replaces which table this row pulls)."""
    src = _owned_source(db, user, source_id)
    if src.kind in ("sample", "file") or src.kind in ACTION_KINDS:
        raise HTTPException(
            status_code=400,
            detail=f"'{src.kind}' sources have no live table to re-pull on a schedule.",
        )
    # Checked here rather than on the model: whether a frequency is safe
    # depends on the source, which the request body does not know about.
    refusal = sub_hourly_refusal(req.frequency, src.kind)
    if refusal:
        raise HTTPException(status_code=400, detail=refusal)

    pull = (
        db.query(models.ScheduledPull)
        .filter(models.ScheduledPull.data_source_id == src.id)
        .first()
    )
    if pull is None:
        pull = models.ScheduledPull(org_id=user.org_id, data_source_id=src.id)
        db.add(pull)

    now = datetime.datetime.utcnow()
    pull.table_name = req.table_name
    pull.frequency = req.frequency
    pull.is_active = req.is_active
    # A deliberate edit is a fresh start -- don't carry over an old auto-pause.
    pull.consecutive_failures = 0
    pull.next_run = now + FREQUENCIES[req.frequency] if req.is_active else None
    db.commit()
    db.refresh(pull)

    sync_jobs_from_db()
    return _serialize_pull(pull)


@router.post("/{source_id}/sync")
def sync_now(
    source_id: int, db: Session = Depends(get_db), user: models.User = Depends(get_current_user)
):
    """Run this source's scheduled pull right now, outside its schedule."""
    src = _owned_source(db, user, source_id)
    pull = src.scheduled_pull
    if pull is None:
        raise HTTPException(status_code=400, detail="Set up a sync schedule for this connection first.")
    pull_id = pull.id
    run_pull(pull_id, manual=True)  # own session; commits its own result
    db.expire_all()
    pull = db.query(models.ScheduledPull).filter(models.ScheduledPull.id == pull_id).first()
    if pull is not None and pull.is_active:
        sync_jobs_from_db()  # the run moved next_run; keep the live job in step
    return _serialize_pull(pull)


class WriteEnableRequest(BaseModel):
    enabled: bool


@router.post("/{source_id}/write-enable")
def set_write_enabled(
    source_id: int,
    req: WriteEnableRequest,
    db: Session = Depends(get_db),
    user: models.User = Depends(require_owner),
):
    """Grant or revoke POST /api/datasets/{id}/write access for this source.

    Owner-only: this is a consent decision (Sidwell gets to mutate a
    customer's live database), not a routine config change, so it's held to
    a higher bar than reading -- which every org member can already do.
    """
    src = _owned_source(db, user, source_id)
    if req.enabled and (src.kind in ("sample", "file") or src.kind in ACTION_KINDS):
        raise HTTPException(
            status_code=400, detail=f"'{src.kind}' sources cannot be write-enabled."
        )
    src.write_enabled = req.enabled
    db.commit()
    db.refresh(src)
    return _serialize(src)


@router.delete("/{source_id}")
def delete_source(
    source_id: int, db: Session = Depends(get_db), user: models.User = Depends(get_current_user)
):
    src = _owned_source(db, user, source_id)
    if src.kind == "sample":
        raise HTTPException(status_code=400, detail="The built-in sample source cannot be deleted.")
    revoked = _revoke_remote_grant(src)
    had_schedule = src.scheduled_pull is not None
    name = src.name
    spec = spec_for_kind(src.kind)
    db.delete(src)
    activity.record(db, org_id=user.org_id, event_type="connector_disconnected", result=activity.INFO,
                    actor_type=activity.ACTOR_USER, actor_user_id=user.id, data_source_id=source_id,
                    connector_id=spec.id if spec else None,
                    summary=f"Disconnected '{name}'" + (
                        " and revoked Sidwell's access at the provider." if revoked else "."),
                    details={"remote_access_revoked": revoked})
    db.commit()
    if had_schedule:
        sync_jobs_from_db()
    return {"success": True, "message": f"Source '{name}' removed.", "remote_access_revoked": revoked}


def _revoke_remote_grant(src: models.DataSource) -> Optional[bool]:
    """Best-effort: end Sidwell's OAuth grant at the provider so a removed
    connection can't be used even if a token copy survived somewhere.
    Returns None when there's nothing to revoke. Never logs token material."""
    if src.kind != "quickbooks":
        return None
    from app.connectors.quickbooks_connector import revoke_token

    try:
        tokens = json.loads(decrypt(src.secret_ciphertext) or "{}")
        token = tokens.get("refresh_token") or tokens.get("access_token")
        if not token:
            return None
        revoke_token(token)
        return True
    except Exception as e:
        logger.warning(
            "Could not revoke QuickBooks grant for source %s: %s", src.id, redact_secrets(str(e))
        )
        return False


def _owned_source(db: Session, user: models.User, source_id: int) -> models.DataSource:
    src = (
        db.query(models.DataSource)
        .filter(models.DataSource.id == source_id, models.DataSource.org_id == user.org_id)
        .first()
    )
    if src is None:
        raise HTTPException(status_code=404, detail="Data source not found")
    return src

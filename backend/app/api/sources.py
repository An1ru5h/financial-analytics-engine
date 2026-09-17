import datetime
from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.connectors.factory import SUPPORTED_KINDS, connector_from_params, get_connector
from app.core.auth import get_current_user
from app.core.client_scope import get_current_client_id
from app.core.crypto import encrypt
from app.db import models
from app.db.session import get_db
from app.engine.resolver import ensure_sample_source

router = APIRouter(prefix="/api/sources", tags=["sources"])


class SourceConfig(BaseModel):
    host: Optional[str] = None
    port: Optional[int] = None
    database: Optional[str] = None
    username: Optional[str] = None
    schema_name: Optional[str] = None  # maps to config["schema"]
    sslmode: Optional[str] = None


class SourceCreate(BaseModel):
    name: str
    kind: str  # postgres | mysql
    config: SourceConfig
    password: Optional[str] = None


class TestRequest(BaseModel):
    kind: str
    config: SourceConfig
    password: Optional[str] = None


def _config_dict(cfg: SourceConfig) -> Dict[str, Any]:
    d = cfg.model_dump(exclude_none=True)
    if "schema_name" in d:
        d["schema"] = d.pop("schema_name")
    return d


def _serialize(src: models.DataSource) -> dict:
    cfg = dict(src.config_json or {})
    return {
        "id": src.id,
        "name": src.name,
        "kind": src.kind,
        "status": src.status,
        "status_detail": src.status_detail,
        "host": cfg.get("host"),
        "database": cfg.get("database"),
        "schema": cfg.get("schema"),
        "username": cfg.get("username"),
        "has_credentials": bool(src.secret_ciphertext),
        "last_tested_at": src.last_tested_at.isoformat() if src.last_tested_at else None,
        "dataset_count": len(src.datasets),
        "built_in": src.kind == "sample",
    }


@router.get("")
def list_sources(
    db: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
    client_id: int = Depends(get_current_client_id),
):
    ensure_sample_source(db, user.org_id, client_id)
    sources = (
        db.query(models.DataSource)
        .filter(models.DataSource.org_id == user.org_id, models.DataSource.client_id == client_id)
        .order_by(models.DataSource.id)
        .all()
    )
    return [_serialize(s) for s in sources]


@router.post("/test")
def test_unsaved(req: TestRequest, user: models.User = Depends(get_current_user)):
    if req.kind not in SUPPORTED_KINDS:
        raise HTTPException(status_code=400, detail=f"Unsupported kind. Supported: {SUPPORTED_KINDS}")
    connector = connector_from_params(req.kind, _config_dict(req.config), req.password)
    return connector.test_connection().as_dict()


@router.post("")
def create_source(
    req: SourceCreate,
    db: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
    client_id: int = Depends(get_current_client_id),
):
    if req.kind not in ("postgres", "postgresql", "mysql"):
        raise HTTPException(status_code=400, detail="kind must be 'postgres' or 'mysql'")

    src = models.DataSource(
        org_id=user.org_id,
        client_id=client_id,
        name=req.name.strip() or f"{req.kind} source",
        kind=req.kind,
        config_json=_config_dict(req.config),
        secret_ciphertext=encrypt(req.password),
        status="unverified",
    )
    db.add(src)
    db.flush()

    result = get_connector(src).test_connection()
    src.status = "connected" if result.ok else "error"
    src.status_detail = result.message
    src.last_tested_at = datetime.datetime.utcnow()
    db.commit()
    db.refresh(src)

    payload = _serialize(src)
    payload["test_result"] = result.as_dict()
    return payload


@router.post("/{source_id}/test")
def test_saved(
    source_id: int,
    db: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
    client_id: int = Depends(get_current_client_id),
):
    src = _owned_source(db, user, client_id, source_id)
    result = get_connector(src).test_connection()
    src.status = "connected" if result.ok else "error"
    src.status_detail = result.message
    src.last_tested_at = datetime.datetime.utcnow()
    db.commit()
    return result.as_dict()


@router.get("/{source_id}/tables")
def list_source_tables(
    source_id: int,
    db: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
    client_id: int = Depends(get_current_client_id),
):
    src = _owned_source(db, user, client_id, source_id)
    try:
        tables = get_connector(src).list_tables()
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"Introspection failed: {e}")
    registered = {
        d.physical_name
        for d in db.query(models.Dataset).filter(models.Dataset.data_source_id == src.id).all()
    }
    return [{**t.as_dict(), "registered": t.name in registered} for t in tables]


@router.delete("/{source_id}")
def delete_source(
    source_id: int,
    db: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
    client_id: int = Depends(get_current_client_id),
):
    src = _owned_source(db, user, client_id, source_id)
    if src.kind == "sample":
        raise HTTPException(status_code=400, detail="The built-in sample source cannot be deleted.")
    db.delete(src)
    db.commit()
    return {"success": True, "message": f"Source '{src.name}' removed."}


def _owned_source(db: Session, user: models.User, client_id: int, source_id: int) -> models.DataSource:
    src = (
        db.query(models.DataSource)
        .filter(
            models.DataSource.id == source_id,
            models.DataSource.org_id == user.org_id,
            models.DataSource.client_id == client_id,
        )
        .first()
    )
    if src is None:
        raise HTTPException(status_code=404, detail="Data source not found")
    return src

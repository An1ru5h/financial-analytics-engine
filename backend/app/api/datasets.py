from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.connectors.factory import get_connector
from app.core.auth import get_current_user
from app.core.client_scope import get_current_client_id
from app.db import models
from app.db.session import get_db
from app.engine.resolver import ensure_sample_source

router = APIRouter(prefix="/api/datasets", tags=["datasets"])

VALID_ROLES = {"dimension", "measure", "date", "identifier", "target", "ignore"}


class DatasetCreate(BaseModel):
    data_source_id: int
    physical_name: str
    display_name: Optional[str] = None


class FieldUpdate(BaseModel):
    name: str
    semantic_role: Optional[str] = None
    display_name: Optional[str] = None
    description: Optional[str] = None


class FieldsUpdate(BaseModel):
    fields: List[FieldUpdate]


def _default_role(col_name: str, ntype: str) -> str:
    lname = col_name.lower()
    if lname == "id" or lname.endswith("_id"):
        return "identifier"
    if ntype == "date":
        return "date"
    if ntype == "number":
        return "measure"
    return "dimension"


def _serialize(ds: models.Dataset) -> dict:
    return {
        "id": ds.id,
        "data_source_id": ds.data_source_id,
        "physical_name": ds.physical_name,
        "display_name": ds.display_name,
        "kind": ds.kind,
        "source_name": ds.data_source.name if ds.data_source else None,
        "source_kind": ds.data_source.kind if ds.data_source else None,
        "columns": [
            {
                "name": f.name,
                "data_type": f.data_type,
                "semantic_role": f.semantic_role,
                "display_name": f.display_name,
                "description": f.description,
            }
            for f in sorted(ds.fields, key=lambda x: x.id)
        ],
    }


@router.get("")
def list_datasets(
    db: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
    client_id: int = Depends(get_current_client_id),
):
    ensure_sample_source(db, user.org_id, client_id)
    rows = (
        db.query(models.Dataset)
        .filter(models.Dataset.org_id == user.org_id, models.Dataset.client_id == client_id)
        .order_by(models.Dataset.id)
        .all()
    )
    return [_serialize(d) for d in rows]


@router.post("")
def register_dataset(
    req: DatasetCreate,
    db: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
    client_id: int = Depends(get_current_client_id),
):
    src = (
        db.query(models.DataSource)
        .filter(
            models.DataSource.id == req.data_source_id,
            models.DataSource.org_id == user.org_id,
            models.DataSource.client_id == client_id,
        )
        .first()
    )
    if src is None:
        raise HTTPException(status_code=404, detail="Data source not found")

    existing = (
        db.query(models.Dataset)
        .filter(
            models.Dataset.data_source_id == src.id,
            models.Dataset.physical_name == req.physical_name,
        )
        .first()
    )
    if existing:
        raise HTTPException(status_code=400, detail="That table is already registered as a dataset.")

    try:
        columns = get_connector(src).introspect(req.physical_name)
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"Could not introspect '{req.physical_name}': {e}")
    if not columns:
        raise HTTPException(status_code=400, detail="Table has no columns or does not exist.")

    ds = models.Dataset(
        org_id=user.org_id,
        client_id=client_id,
        data_source_id=src.id,
        physical_name=req.physical_name,
        display_name=req.display_name or req.physical_name.replace("_", " ").title(),
        kind="table",
        schema_snapshot_json={"columns": [c.as_dict() for c in columns]},
    )
    db.add(ds)
    db.flush()
    for c in columns:
        db.add(
            models.Field(
                dataset_id=ds.id,
                name=c.name,
                data_type=c.normalized_type,
                semantic_role=_default_role(c.name, c.normalized_type),
                display_name=c.name.replace("_", " ").title(),
            )
        )
    db.commit()
    db.refresh(ds)
    return _serialize(ds)


@router.get("/{dataset_id}")
def get_dataset(
    dataset_id: int,
    db: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
    client_id: int = Depends(get_current_client_id),
):
    return _serialize(_owned(db, user, client_id, dataset_id))


@router.put("/{dataset_id}/fields")
def update_fields(
    dataset_id: int,
    req: FieldsUpdate,
    db: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
    client_id: int = Depends(get_current_client_id),
):
    ds = _owned(db, user, client_id, dataset_id)
    by_name = {f.name: f for f in ds.fields}
    for upd in req.fields:
        f = by_name.get(upd.name)
        if not f:
            continue
        if upd.semantic_role is not None:
            if upd.semantic_role not in VALID_ROLES:
                raise HTTPException(status_code=400, detail=f"Invalid role '{upd.semantic_role}'")
            f.semantic_role = upd.semantic_role
        if upd.display_name is not None:
            f.display_name = upd.display_name
        if upd.description is not None:
            f.description = upd.description
    db.commit()
    db.refresh(ds)
    return _serialize(ds)


@router.get("/{dataset_id}/preview")
def preview_dataset(
    dataset_id: int,
    limit: int = 50,
    db: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
    client_id: int = Depends(get_current_client_id),
):
    ds = _owned(db, user, client_id, dataset_id)
    src = db.get(models.DataSource, ds.data_source_id)
    try:
        df = get_connector(src).read_table(ds.physical_name, limit=min(max(limit, 1), 500))
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"Preview failed: {e}")
    return df.to_dicts() if df.height else []


@router.delete("/{dataset_id}")
def delete_dataset(
    dataset_id: int,
    db: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
    client_id: int = Depends(get_current_client_id),
):
    ds = _owned(db, user, client_id, dataset_id)
    if ds.data_source and ds.data_source.kind == "sample":
        raise HTTPException(status_code=400, detail="Built-in sample datasets cannot be removed.")
    db.delete(ds)
    db.commit()
    return {"success": True, "message": f"Dataset '{ds.display_name}' removed."}


def _owned(db: Session, user: models.User, client_id: int, dataset_id: int) -> models.Dataset:
    ds = (
        db.query(models.Dataset)
        .filter(
            models.Dataset.id == dataset_id,
            models.Dataset.org_id == user.org_id,
            models.Dataset.client_id == client_id,
        )
        .first()
    )
    if ds is None:
        raise HTTPException(status_code=404, detail="Dataset not found")
    return ds

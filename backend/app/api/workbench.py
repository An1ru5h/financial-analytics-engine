"""Workbench API: upload several files, check them, combine, export, and save
the steps as a recipe to rerun next period.

All endpoints are org-scoped through get_dataset_context / Workflow.org_id.
"""
import re
from typing import Dict, List, Literal, Optional

from fastapi.concurrency import run_in_threadpool
from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.ingestion import _read_upload_capped, register_upload
from app.core.auth import get_current_user
from app.db import models
from app.db.session import get_db
from app.workbench import combine, export, profile, recipes
from app.workbench.frames import DatasetTooLarge, dataset_label, load_frame

router = APIRouter(prefix="/api/workbench", tags=["workbench"])

MAX_FILES = 10


def _frame(db, user, dataset_id: int):
    try:
        return load_frame(db, user.org_id, dataset_id)
    except DatasetTooLarge as e:
        raise HTTPException(status_code=413, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))


def _frames_for(db, user, spec: combine.CombineSpec):
    frames, labels = {}, {}
    for s in spec.sources:
        if s.dataset_id is None:
            raise HTTPException(status_code=422, detail=f"Choose a file or dataset for '{s.label or s.alias}'.")
        frames[s.alias] = _frame(db, user, s.dataset_id)
        labels[s.alias] = s.label or dataset_label(db, user.org_id, s.dataset_id)
    return frames, labels


def _run(spec, frames, labels):
    try:
        return combine.run(spec, frames, labels)
    except combine.CombineError as e:
        raise HTTPException(status_code=422, detail=str(e))


def _file_response(result: dict, fmt: str, name: str) -> Response:
    safe = re.sub(r"[^A-Za-z0-9 _.-]+", "", name).strip() or "sidwell-output"
    if fmt == "csv":
        body, media, ext = export.to_csv(result), export.CSV, "csv"
    else:
        body, media, ext = export.to_xlsx(result), export.XLSX, "xlsx"
    return Response(content=body, media_type=media, headers={
        "Content-Disposition": f'attachment; filename="{safe}.{ext}"',
        "X-Sidwell-Reconciliation": result["status"],
    })


# ---------------------------------------------------------------- files

@router.post("/upload")
async def upload_files(
    files: List[UploadFile] = File(...),
    db: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    """Load several CSV/XLSX files at once; identify and quality-check each."""
    if len(files) > MAX_FILES:
        raise HTTPException(status_code=400, detail=f"Upload at most {MAX_FILES} files at a time.")
    results = []
    for f in files:
        content = await _read_upload_capped(f)
        try:
            ds, _, n_rows = await run_in_threadpool(register_upload, db, user, content, f.filename)
        except ValueError as e:
            results.append({"filename": f.filename, "error": str(e)})
            continue
        df = await run_in_threadpool(load_frame, db, user.org_id, ds.id)
        prof = await run_in_threadpool(profile.profile, df)
        results.append({"filename": f.filename, "dataset_id": ds.id, "name": ds.display_name,
                        "profile": prof})
    return {"files": results}


@router.get("/datasets/{dataset_id}/profile")
def dataset_profile(dataset_id: int, db: Session = Depends(get_db),
                    user: models.User = Depends(get_current_user)):
    df = _frame(db, user, dataset_id)
    return {"dataset_id": dataset_id, "name": dataset_label(db, user.org_id, dataset_id),
            "profile": profile.profile(df)}


class SuggestJoinsRequest(BaseModel):
    primary_dataset_id: int
    other_dataset_id: int


@router.post("/suggest-joins")
def suggest_joins(req: SuggestJoinsRequest, db: Session = Depends(get_db),
                  user: models.User = Depends(get_current_user)):
    left, right = _frame(db, user, req.primary_dataset_id), _frame(db, user, req.other_dataset_id)
    return {"suggestions": combine.suggest_joins(
        left, right, profile.key_candidates(left) or list(left.columns),
        profile.key_candidates(right) or list(right.columns))}


# ---------------------------------------------------------------- combine

class PreviewRequest(BaseModel):
    spec: combine.CombineSpec


@router.post("/preview")
def preview(req: PreviewRequest, db: Session = Depends(get_db),
            user: models.User = Depends(get_current_user)):
    frames, labels = _frames_for(db, user, req.spec)
    return combine.preview_payload(_run(req.spec, frames, labels))


class ExportRequest(BaseModel):
    spec: combine.CombineSpec
    format: Literal["xlsx", "csv"] = "xlsx"
    filename: str = "Sidwell output"


@router.post("/export")
def export_output(req: ExportRequest, db: Session = Depends(get_db),
                  user: models.User = Depends(get_current_user)):
    frames, labels = _frames_for(db, user, req.spec)
    return _file_response(_run(req.spec, frames, labels), req.format, req.filename)


# ---------------------------------------------------------------- recipes

class SaveRecipeRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=120)
    description: Optional[str] = Field(None, max_length=1000)
    spec: combine.CombineSpec
    output_format: Literal["xlsx", "csv"] = "xlsx"


def _recipe(db, user, recipe_id: int) -> models.Workflow:
    wf = (db.query(models.Workflow)
          .filter(models.Workflow.id == recipe_id, models.Workflow.org_id == user.org_id,
                  models.Workflow.template_id == recipes.RECIPE)
          .first())
    if wf is None:
        raise HTTPException(status_code=404, detail="Recipe not found.")
    return wf


def _last_run(db, wf):
    return (db.query(models.WorkflowRun).filter(models.WorkflowRun.workflow_id == wf.id)
            .order_by(models.WorkflowRun.id.desc()).first())


def list_recipes(db: Session, user: models.User) -> list:
    rows = (db.query(models.Workflow)
            .filter(models.Workflow.org_id == user.org_id, models.Workflow.template_id == recipes.RECIPE)
            .order_by(models.Workflow.updated_at.desc()).all())
    return [recipes.serialize(wf, _last_run(db, wf)) for wf in rows]


@router.get("/recipes")
def get_recipes(db: Session = Depends(get_db), user: models.User = Depends(get_current_user)):
    return {"recipes": list_recipes(db, user)}


@router.post("/recipes")
def save_recipe(req: SaveRecipeRequest, db: Session = Depends(get_db),
                user: models.User = Depends(get_current_user)):
    frames, labels = _frames_for(db, user, req.spec)
    _run(req.spec, frames, labels)  # only save steps that actually run
    for s in req.spec.sources:
        s.label = s.label or labels[s.alias]
    wf = recipes.save(db, user, req.name, req.description, req.spec, frames, req.output_format)
    return recipes.serialize(wf)


@router.get("/recipes/{recipe_id}")
def get_recipe(recipe_id: int, db: Session = Depends(get_db), user: models.User = Depends(get_current_user)):
    wf = _recipe(db, user, recipe_id)
    runs = (db.query(models.WorkflowRun).filter(models.WorkflowRun.workflow_id == wf.id)
            .order_by(models.WorkflowRun.id.desc()).limit(20).all())
    out = recipes.serialize(wf, runs[0] if runs else None)
    out["runs"] = [{"id": r.id, "status": r.status, "detail": r.status_detail,
                    "period": (r.period_json or {}).get("label"),
                    "at": r.created_at.isoformat() if r.created_at else None} for r in runs]
    return out


@router.delete("/recipes/{recipe_id}")
def delete_recipe(recipe_id: int, db: Session = Depends(get_db), user: models.User = Depends(get_current_user)):
    wf = _recipe(db, user, recipe_id)
    # Keep the run history for audit; just stop listing the recipe.
    wf.template_id = "recipe_deleted"
    wf.enabled = False
    db.commit()
    return {"ok": True}


class RunRecipeRequest(BaseModel):
    inputs: Dict[str, int]  # alias -> dataset_id for this period
    period_label: Optional[str] = Field(None, max_length=40)
    confirmed_changes: Optional[str] = None  # hash from /check, confirms the listed changes


def _prepare_run(db, user, wf, req: RunRecipeRequest):
    spec = recipes.spec_of(wf)
    for s in spec.sources:
        s.dataset_id = req.inputs.get(s.alias)
    frames, labels = _frames_for(db, user, spec)
    diffs = recipes.compare(wf, frames)
    blocking = [d for d in diffs if d["severity"] == "blocking"]
    if blocking:
        raise HTTPException(status_code=422, detail={
            "message": "The new files are missing columns this recipe needs. Update the recipe or supply the right files.",
            "changes": diffs})
    if diffs and req.confirmed_changes != recipes.changes_hash(diffs):
        raise HTTPException(status_code=409, detail={
            "message": "The new files differ from the ones this recipe was built on. Review the changes and confirm to continue.",
            "changes": diffs, "changes_hash": recipes.changes_hash(diffs)})
    return spec, frames, labels, diffs


@router.post("/recipes/{recipe_id}/check")
def check_recipe_inputs(recipe_id: int, req: RunRecipeRequest, db: Session = Depends(get_db),
                        user: models.User = Depends(get_current_user)):
    wf = _recipe(db, user, recipe_id)
    spec = recipes.spec_of(wf)
    for s in spec.sources:
        s.dataset_id = req.inputs.get(s.alias)
    frames, _ = _frames_for(db, user, spec)
    diffs = recipes.compare(wf, frames)
    return {"changes": diffs, "changes_hash": recipes.changes_hash(diffs) if diffs else None,
            "blocking": any(d["severity"] == "blocking" for d in diffs)}


@router.post("/recipes/{recipe_id}/run")
def run_recipe(recipe_id: int, req: RunRecipeRequest, db: Session = Depends(get_db),
               user: models.User = Depends(get_current_user)):
    wf = _recipe(db, user, recipe_id)
    spec, frames, labels, diffs = _prepare_run(db, user, wf, req)
    try:
        result = combine.run(spec, frames, labels)
    except combine.CombineError as e:
        recipes.record_run(db, user, wf, spec, None, diffs, req.period_label, error=str(e))
        raise HTTPException(status_code=422, detail=str(e))
    run = recipes.record_run(db, user, wf, spec, result, diffs, req.period_label)
    out = combine.preview_payload(result)
    out.update({"run_id": run.id, "run_status": run.status, "confirmed_changes": diffs})
    return out


class ExportRecipeRequest(RunRecipeRequest):
    format: Optional[Literal["xlsx", "csv"]] = None


@router.post("/recipes/{recipe_id}/export")
def export_recipe(recipe_id: int, req: ExportRecipeRequest, db: Session = Depends(get_db),
                  user: models.User = Depends(get_current_user)):
    wf = _recipe(db, user, recipe_id)
    spec, frames, labels, _ = _prepare_run(db, user, wf, req)
    result = _run(spec, frames, labels)
    fmt = req.format or (wf.settings_json or {}).get("output_format", "xlsx")
    name = wf.name + (f" {req.period_label}" if req.period_label else "")
    return _file_response(result, fmt, name)

"""Recipes: a saved combine spec that reruns on next period's files.

Stored on the existing Workflow table (template_id="recipe") and each rerun on
WorkflowRun / WorkflowStepRun, so recipes share the workflow audit trail
instead of adding a parallel one.

A recipe stores the column structure of every input it was built from. A rerun
compares the new files against it: a column the recipe uses that's gone blocks
the run; any other change (new column, type change, removed unused column) must
be confirmed by the user first. Nothing runs on a changed input silently.
"""
import hashlib
import json
import uuid
from datetime import datetime
from typing import Dict, List, Optional

import pandas as pd
from sqlalchemy.orm import Session

from app.db import models
from app.workbench import combine, profile
from app.workflows import activity

RECIPE = "recipe"


def _spec_without_ids(spec: combine.CombineSpec) -> dict:
    d = spec.model_dump()
    for s in d["sources"]:
        s.pop("dataset_id", None)
    return d


def save(db: Session, user: models.User, name: str, description: Optional[str],
         spec: combine.CombineSpec, frames: Dict[str, pd.DataFrame],
         output_format: str = "xlsx") -> models.Workflow:
    inputs = [{
        "alias": s.alias,
        "label": s.label or s.alias,
        "last_dataset_id": s.dataset_id,
        "signature": profile.signature(frames[s.alias]),
    } for s in spec.sources]
    wf = models.Workflow(
        org_id=user.org_id,
        created_by_user_id=user.id,
        name=name,
        description=description,
        template_id=RECIPE,
        steps_json=[{"key": "combine", "capability": "workbench.combine", "spec": _spec_without_ids(spec)}],
        trigger_json={"type": "manual"},
        settings_json={"inputs": inputs, "output_format": output_format},
        enabled=True,
    )
    db.add(wf)
    db.flush()
    activity.record(db, org_id=user.org_id, event_type="recipe.saved", result=activity.SUCCESS,
                    actor_type=activity.ACTOR_USER, actor_user_id=user.id, workflow_id=wf.id,
                    summary=f"Saved recipe '{name}' with {len(inputs)} input(s).")
    db.commit()
    return wf


def spec_of(wf: models.Workflow) -> combine.CombineSpec:
    return combine.CombineSpec(**wf.steps_json[0]["spec"])


def compare(wf: models.Workflow, frames: Dict[str, pd.DataFrame]) -> List[dict]:
    """Differences between saved inputs and the new ones.

    severity: "blocking" (a column the recipe uses is gone) or "confirm".
    """
    spec = spec_of(wf)
    used = spec.referenced_names()
    diffs: List[dict] = []
    for inp in wf.settings_json.get("inputs", []):
        alias = inp["alias"]
        if alias not in frames:
            diffs.append({"input": inp["label"], "change": "missing input", "severity": "blocking",
                          "detail": f"No file supplied for '{inp['label']}'."})
            continue
        old = {c["name"]: c["type"] for c in inp["signature"]}
        new = {c["name"]: c["type"] for c in profile.signature(frames[alias])}
        for col in old:
            if col not in new:
                blocking = col in used
                diffs.append({
                    "input": inp["label"], "column": col, "change": "column removed",
                    "severity": "blocking" if blocking else "confirm",
                    "detail": f"'{col}' is no longer in {inp['label']}"
                              + (" and the recipe uses it." if blocking else "; the recipe doesn't use it."),
                })
        for col in new:
            if col not in old:
                diffs.append({"input": inp["label"], "column": col, "change": "column added",
                              "severity": "confirm",
                              "detail": f"New column '{col}' in {inp['label']}. It will pass through to the output unless the recipe selects columns."})
        for col in old.keys() & new.keys():
            if old[col] != new[col]:
                diffs.append({"input": inp["label"], "column": col, "change": "type changed",
                              "severity": "confirm",
                              "detail": f"'{col}' in {inp['label']} was {old[col]}, now {new[col]}."})
    return diffs


def changes_hash(diffs: List[dict]) -> str:
    return hashlib.sha256(json.dumps(diffs, sort_keys=True).encode()).hexdigest()[:16]


def record_run(db: Session, user: models.User, wf: models.Workflow, spec: combine.CombineSpec,
               result: Optional[dict], diffs: List[dict], period_label: Optional[str],
               error: Optional[str] = None) -> models.WorkflowRun:
    now = datetime.utcnow()
    status = "failed" if error else ("needs_review" if result["status"] == "fail" else "succeeded")
    run = models.WorkflowRun(
        org_id=user.org_id,
        workflow_id=wf.id,
        idempotency_key=uuid.uuid4().hex,
        trigger="manual",
        triggered_by_user_id=user.id,
        status=status,
        status_detail=error or ("Reconciliation failed; check before using the output."
                                if status == "needs_review" else None),
        period_json={"label": period_label} if period_label else None,
        definition_json={"steps": wf.steps_json, "settings": wf.settings_json, "run_spec": spec.model_dump(),
                         "confirmed_changes": diffs},
        started_at=now,
        finished_at=now,
    )
    db.add(run)
    db.flush()
    db.add(models.WorkflowStepRun(
        run_id=run.id, step_key="combine", position=0, name="Combine and reshape",
        capability="workbench.combine", status="failed" if error else "succeeded",
        message=error or f"{len(result['frame']):,} output rows; reconciliation {result['status']}.",
        attempts=1,
        inputs_json={"sources": [s.model_dump() for s in spec.sources]},
        outputs_json=None if error else {"log": result["log"], "reconciliation": result["reconciliation"],
                                         "joins": result["joins"], "rows": int(len(result["frame"]))},
        error=error, started_at=now, finished_at=now,
    ))
    for s in spec.sources:  # remember the latest files as next run's defaults
        for inp in wf.settings_json.get("inputs", []):
            if inp["alias"] == s.alias:
                inp["last_dataset_id"] = s.dataset_id
    wf.settings_json = json.loads(json.dumps(wf.settings_json))  # mark JSON dirty
    wf.updated_at = now
    activity.record(db, org_id=user.org_id, event_type="recipe.run",
                    result=activity.FAILURE if error else activity.SUCCESS,
                    actor_type=activity.ACTOR_USER, actor_user_id=user.id, workflow_id=wf.id, run_id=run.id,
                    summary=f"Ran recipe '{wf.name}'" + (f" for {period_label}" if period_label else "")
                    + f": {status}.")
    db.commit()
    return run


def serialize(wf: models.Workflow, last_run: Optional[models.WorkflowRun] = None) -> dict:
    spec = wf.steps_json[0]["spec"] if wf.steps_json else {}
    return {
        "id": wf.id,
        "name": wf.name,
        "description": wf.description,
        "kind": wf.template_id or "workflow",
        "inputs": [{"alias": i["alias"], "label": i["label"], "last_dataset_id": i.get("last_dataset_id"),
                    "columns": [c["name"] for c in i["signature"]]}
                   for i in (wf.settings_json or {}).get("inputs", [])],
        "output_format": (wf.settings_json or {}).get("output_format", "xlsx"),
        "spec": spec,
        "created_at": wf.created_at.isoformat() if wf.created_at else None,
        "updated_at": wf.updated_at.isoformat() if wf.updated_at else None,
        "last_run": None if last_run is None else {
            "id": last_run.id, "status": last_run.status,
            "period": (last_run.period_json or {}).get("label"),
            "at": last_run.created_at.isoformat() if last_run.created_at else None,
        },
    }

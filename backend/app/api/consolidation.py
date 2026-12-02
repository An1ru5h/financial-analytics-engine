"""Group consolidation API: entity hierarchy, group chart and account mapping.

GET    /api/consolidation/groups                         groups in the org
POST   /api/consolidation/groups                         {name, presentation_currency}
GET    /api/consolidation/groups/{id}                    entities, chart, mapping coverage
POST   /api/consolidation/groups/{id}/entities           add an entity
PATCH  /api/consolidation/entities/{id}                  edit an entity
DELETE /api/consolidation/entities/{id}
POST   /api/consolidation/groups/{id}/accounts           add group accounts {accounts: [...]}
DELETE /api/consolidation/accounts/{id}
POST   /api/consolidation/entities/{id}/mappings/suggest read the entity's chart, suggest mappings
GET    /api/consolidation/entities/{id}/mappings
PATCH  /api/consolidation/mappings/{id}                  {group_account_id?, status?}
POST   /api/consolidation/entities/{id}/mappings/approve {min_confidence}: approve confident suggestions
GET    /api/consolidation/groups/{id}/rates/{month}      rates entered and still missing
PUT    /api/consolidation/groups/{id}/rates/{month}      {rates: [{currency, closing_rate, average_rate, historical_rate}]}
POST   /api/consolidation/groups/{id}/runs               {month}: consolidate
GET    /api/consolidation/groups/{id}/runs
GET    /api/consolidation/runs/{id}                      translation, intercompany, eliminations, consolidated TB
PATCH  /api/consolidation/eliminations/{id}              {status: approved|rejected|proposed, note}
POST   /api/consolidation/runs/{id}/approve | /reopen
GET    /api/consolidation/runs/{id}/drill/{code}         GL lines behind a group account
GET    /api/consolidation/runs/{id}/evidence             evidence pack (xlsx)
GET    /api/consolidation/audit/verify                   recompute the audit hash chain
POST   /api/consolidation/demo                           synthetic AU parent + IN/AE/NZ subsidiaries

Mappings are suggestions until a person approves them. Someone who chose a
mapping by hand can't approve it themselves, and whoever ran a consolidation
can't approve its eliminations or the run, while the org's close policy
requires a separate approver. Decisions go to a hash-chained audit trail.
"""
import hashlib
import json
import re
from datetime import datetime
from typing import List, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.close.evidence import XLSX
from app.connectors.posting_ledger import TYPES
from app.consolidation import access as AX
from app.consolidation import audit
from app.consolidation import engine as E
from app.consolidation import evidence as EV
from app.consolidation import mapping as M
from app.core.auth import get_current_user, require_owner
from app.db import models
from app.db.session import get_db
from app.workflows import activity

router = APIRouter(prefix="/api/consolidation", tags=["consolidation"])

LEDGER_KINDS = ("quickbooks", "netsuite", "xero", "ledger_file", "sage_intacct", "business_central",
                "sap_business_one", "sap_s4hana")
Currency = Field(..., pattern=r"^[A-Z]{3}$")


class GroupCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=200)
    presentation_currency: str = Currency


class EntityBody(BaseModel):
    code: str = Field(..., min_length=1, max_length=20)
    name: str = Field(..., min_length=1, max_length=200)
    functional_currency: str = Currency
    country: Optional[str] = Field(None, max_length=60)
    parent_entity_id: Optional[int] = None
    ownership_pct: float = Field(100.0, gt=0, le=100)
    method: Literal["full", "equity", "excluded"] = "full"
    data_source_id: Optional[int] = None
    investment_cost: Optional[float] = Field(None, ge=0)


class EntityUpdate(BaseModel):
    name: Optional[str] = Field(None, min_length=1, max_length=200)
    functional_currency: Optional[str] = Field(None, pattern=r"^[A-Z]{3}$")
    country: Optional[str] = Field(None, max_length=60)
    parent_entity_id: Optional[int] = None
    ownership_pct: Optional[float] = Field(None, gt=0, le=100)
    method: Optional[Literal["full", "equity", "excluded"]] = None
    data_source_id: Optional[int] = None
    investment_cost: Optional[float] = Field(None, ge=0)


class GroupAccountBody(BaseModel):
    code: str = Field(..., min_length=1, max_length=40)
    name: str = Field(..., min_length=1, max_length=200)
    account_type: str
    fx_method: Optional[Literal["closing", "average", "historical"]] = None
    is_intercompany: bool = False
    role: Optional[Literal["investment", "share_capital"]] = None


class GroupAccountsCreate(BaseModel):
    accounts: List[GroupAccountBody] = Field(..., min_length=1, max_length=2000)


class MappingUpdate(BaseModel):
    group_account_id: Optional[int] = None
    counterparty_entity_id: Optional[int] = None
    status: Optional[Literal["approved", "rejected", "suggested"]] = None


class RateBody(BaseModel):
    currency: str = Currency
    closing_rate: float = Field(..., gt=0)
    average_rate: float = Field(..., gt=0)
    historical_rate: Optional[float] = Field(None, gt=0)
    source: Optional[str] = Field(None, max_length=120)


class RatesPut(BaseModel):
    rates: List[RateBody] = Field(..., min_length=1, max_length=200)


class RunCreate(BaseModel):
    month: str = Field(..., pattern=r"^\d{4}-\d{2}$")


class Decision(BaseModel):
    status: Literal["approved", "rejected", "proposed"]
    note: Optional[str] = Field(None, max_length=2000)


class ApproveBulk(BaseModel):
    min_confidence: float = Field(0.9, ge=0, le=1)


# --- lookups (always org-scoped) --------------------------------------------------

def _get(db: Session, model, id_: int, user: models.User, what: str):
    row = db.get(model, id_)
    if not row or row.org_id != user.org_id:
        raise HTTPException(status_code=404, detail=f"{what} not found")
    return row


def _check_source(db: Session, data_source_id: Optional[int], user: models.User) -> None:
    if data_source_id is None:
        return
    src = _get(db, models.DataSource, data_source_id, user, "Data source")
    if src.kind not in LEDGER_KINDS:
        raise HTTPException(status_code=400, detail=f"'{src.name}' isn't a ledger source. "
                                                    "Connect a ledger or upload trial balance exports for this entity.")


def _check_parent(db: Session, entity_id: Optional[int], group_id: int, parent_id: Optional[int],
                  user: models.User) -> None:
    if parent_id is None:
        return
    parent = _get(db, models.GroupEntity, parent_id, user, "Parent entity")
    if parent.group_id != group_id:
        raise HTTPException(status_code=400, detail="The parent entity must be in the same group.")
    seen, cur = set(), parent
    while cur is not None:  # walking up from the new parent must never reach this entity
        if entity_id is not None and cur.id == entity_id:
            raise HTTPException(status_code=400, detail="That parent would make the ownership chain loop.")
        if cur.id in seen:
            break
        seen.add(cur.id)
        cur = db.get(models.GroupEntity, cur.parent_entity_id) if cur.parent_entity_id else None


def _account_type(raw: str) -> str:
    if raw in TYPES:
        return raw
    from app.connectors.posting_ledger import normalise_type
    t = normalise_type(raw)
    if not t:
        raise HTTPException(status_code=400, detail=f"Unknown account type '{raw}'. Use one of: {', '.join(TYPES)}.")
    return t


# --- serialisers --------------------------------------------------------------------

def _entity_json(e: models.GroupEntity) -> dict:
    return {"id": e.id, "code": e.code, "name": e.name, "country": e.country,
            "functional_currency": e.functional_currency, "parent_entity_id": e.parent_entity_id,
            "ownership_pct": e.ownership_pct, "method": e.method, "data_source_id": e.data_source_id,
            "investment_cost": e.investment_cost}


def _account_json(a: models.GroupAccount) -> dict:
    return {"id": a.id, "code": a.code, "name": a.name, "account_type": a.account_type,
            "account_class": M.account_class(a.account_type),
            "fx_method": a.fx_method or M.default_fx_method(a.account_type),
            "fx_method_is_default": a.fx_method is None, "is_intercompany": a.is_intercompany, "role": a.role}


def _mapping_json(m: models.AccountMapping) -> dict:
    return {"id": m.id, "source_account_id": m.source_account_id, "source_account_name": m.source_account_name,
            "source_account_type": m.source_account_type, "group_account_id": m.group_account_id,
            "counterparty_entity_id": m.counterparty_entity_id,
            "status": m.status, "suggested_by": m.suggested_by, "confidence": m.confidence, "reason": m.reason,
            "approved_by_user_id": m.approved_by_user_id,
            "approved_at": m.approved_at.isoformat() if m.approved_at else None}


def _coverage(db: Session, entity: models.GroupEntity) -> dict:
    rows = db.query(models.AccountMapping).filter_by(entity_id=entity.id).all()
    counts = {"approved": 0, "suggested": 0, "rejected": 0}
    for r in rows:
        counts[r.status] = counts.get(r.status, 0) + 1
    unmapped = sum(1 for r in rows if r.status != "approved")
    return {"accounts": len(rows), **counts, "unmapped": unmapped, "complete": bool(rows) and unmapped == 0}


# --- groups ----------------------------------------------------------------------------

@router.get("/groups")
def list_groups(db: Session = Depends(get_db), user: models.User = Depends(get_current_user)):
    groups = (db.query(models.ConsolidationGroup).filter_by(org_id=user.org_id)
              .order_by(models.ConsolidationGroup.created_at).all())
    return [{"id": g.id, "name": g.name, "presentation_currency": g.presentation_currency,
             "entities": len(g.entities)} for g in groups]


@router.post("/groups")
def create_group(body: GroupCreate, db: Session = Depends(get_db), user: models.User = Depends(get_current_user)):
    AX.require_group_wide(db, user, 'create groups')
    g = models.ConsolidationGroup(org_id=user.org_id, name=body.name,
                                  presentation_currency=body.presentation_currency, created_by_user_id=user.id)
    db.add(g)
    db.flush()
    activity.record(db, org_id=user.org_id, event_type="consolidation.group_created", actor_type="user",
                    actor_user_id=user.id, summary=f"Created group {g.name} ({g.presentation_currency})")
    db.commit()
    return {"id": g.id, "name": g.name, "presentation_currency": g.presentation_currency}


@router.get("/groups/{group_id}")
def get_group(group_id: int, db: Session = Depends(get_db), user: models.User = Depends(get_current_user)):
    g = _get(db, models.ConsolidationGroup, group_id, user, "Group")
    codes = AX.allowed_codes(db, user)
    entities = sorted((e for e in g.entities if codes is None or e.code in codes),
                      key=lambda e: (e.parent_entity_id is not None, e.code))
    return {"id": g.id, "name": g.name, "presentation_currency": g.presentation_currency,
            "entities": [{**_entity_json(e), "mapping": _coverage(db, e)} for e in entities],
            "accounts": [_account_json(a) for a in sorted(g.accounts, key=lambda a: a.code)],
            "account_types": list(TYPES)}


# --- entities --------------------------------------------------------------------------

@router.post("/groups/{group_id}/entities")
def add_entity(group_id: int, body: EntityBody, db: Session = Depends(get_db),
               user: models.User = Depends(get_current_user)):
    g = _get(db, models.ConsolidationGroup, group_id, user, "Group")
    AX.require_group_wide(db, user, 'change entities')
    if db.query(models.GroupEntity).filter_by(group_id=g.id, code=body.code).first():
        raise HTTPException(status_code=409, detail=f"This group already has an entity with code {body.code}.")
    _check_source(db, body.data_source_id, user)
    _check_parent(db, None, g.id, body.parent_entity_id, user)
    if body.parent_entity_id is None and any(e.parent_entity_id is None for e in g.entities):
        raise HTTPException(status_code=400, detail="This group already has a top parent. Choose this entity's parent.")
    e = models.GroupEntity(org_id=user.org_id, group_id=g.id, **body.model_dump())
    db.add(e)
    db.flush()
    activity.record(db, org_id=user.org_id, event_type="consolidation.entity_added", actor_type="user",
                    actor_user_id=user.id, data_source_id=e.data_source_id,
                    summary=f"Added {e.code} {e.name} to {g.name}")
    db.commit()
    return _entity_json(e)


@router.patch("/entities/{entity_id}")
def update_entity(entity_id: int, body: EntityUpdate, db: Session = Depends(get_db),
                  user: models.User = Depends(get_current_user)):
    e = _get(db, models.GroupEntity, entity_id, user, "Entity")
    AX.require_group_wide(db, user, 'change entities')
    changes = body.model_dump(exclude_unset=True)
    if "data_source_id" in changes:
        _check_source(db, changes["data_source_id"], user)
    if "parent_entity_id" in changes:
        _check_parent(db, e.id, e.group_id, changes["parent_entity_id"], user)
    for k, v in changes.items():
        setattr(e, k, v)
    db.commit()
    return _entity_json(e)


@router.delete("/entities/{entity_id}")
def delete_entity(entity_id: int, db: Session = Depends(get_db), user: models.User = Depends(get_current_user)):
    e = _get(db, models.GroupEntity, entity_id, user, "Entity")
    AX.require_group_wide(db, user, 'remove entities')
    if db.query(models.GroupEntity).filter_by(parent_entity_id=e.id).first():
        raise HTTPException(status_code=400, detail="Move or remove this entity's subsidiaries first.")
    db.query(models.AccountMapping).filter_by(entity_id=e.id).delete()
    db.delete(e)
    db.commit()
    return {"deleted": entity_id}


# --- group chart ---------------------------------------------------------------------------

@router.post("/groups/{group_id}/accounts")
def add_accounts(group_id: int, body: GroupAccountsCreate, db: Session = Depends(get_db),
                 user: models.User = Depends(get_current_user)):
    g = _get(db, models.ConsolidationGroup, group_id, user, "Group")
    AX.require_group_wide(db, user, 'change the group chart')
    existing = {a.code for a in g.accounts}
    codes = [a.code for a in body.accounts]
    dupes = sorted({c for c in codes if c in existing or codes.count(c) > 1})
    if dupes:
        raise HTTPException(status_code=409, detail=f"Account codes already used: {', '.join(dupes)}")
    rows = [models.GroupAccount(org_id=user.org_id, group_id=g.id, code=a.code, name=a.name,
                                account_type=_account_type(a.account_type), fx_method=a.fx_method,
                                is_intercompany=a.is_intercompany, role=a.role) for a in body.accounts]
    db.add_all(rows)
    db.commit()
    return [_account_json(a) for a in rows]


@router.delete("/accounts/{account_id}")
def delete_account(account_id: int, db: Session = Depends(get_db), user: models.User = Depends(get_current_user)):
    a = _get(db, models.GroupAccount, account_id, user, "Group account")
    AX.require_group_wide(db, user, 'change the group chart')
    if db.query(models.AccountMapping).filter_by(group_account_id=a.id, status="approved").first():
        raise HTTPException(status_code=400, detail="Approved mappings point at this account. Remap them first.")
    db.query(models.AccountMapping).filter_by(group_account_id=a.id).update(
        {"group_account_id": None, "status": "suggested", "reason": "Its group account was deleted"})
    db.delete(a)
    db.commit()
    return {"deleted": account_id}


# --- mappings --------------------------------------------------------------------------------

def _source_accounts(e: models.GroupEntity, db: Session) -> List[dict]:
    if not e.data_source_id:
        raise HTTPException(status_code=400, detail=f"Connect a ledger to {e.name} before mapping its accounts.")
    src = db.get(models.DataSource, e.data_source_id)
    try:
        conn = E.connector_for(db, src)
        accounts = conn.accounts()
    except Exception as exc:  # connector errors are shown, not raised as 500s
        raise HTTPException(status_code=400, detail=f"Couldn't read {e.name}'s chart of accounts: {exc}")
    if not accounts:
        raise HTTPException(status_code=400, detail=f"{e.name}'s ledger has no accounts yet. Upload a trial balance first.")
    return accounts


def _guess_counterparty(name: str, e: models.GroupEntity) -> Optional[int]:
    """The other entity an intercompany account is with, from its name: an
    entity code ("- IN01"), its name, or its country ("India")."""
    text = (name or "").lower()
    for other in e.group.entities:
        if other.id == e.id:
            continue
        if other.code.lower() in text or other.name.lower() in text:
            return other.id
    for other in e.group.entities:
        if other.id != e.id and other.country and len(other.country) > 2 and other.country.lower() in text:
            return other.id
    return None


def apply_suggestions(db: Session, e: models.GroupEntity, user: models.User, ai: Optional[M.AiSuggester] = None) -> dict:
    group_accounts = [_account_json(a) for a in e.group.accounts]
    if not group_accounts:
        raise HTTPException(status_code=400, detail="Add accounts to the group chart before mapping.")
    source = _source_accounts(e, db)
    existing = {m.source_account_id: m for m in db.query(models.AccountMapping).filter_by(entity_id=e.id)}
    by_source = {str(a["id"]): a for a in source}
    ic_ids = {a["id"] for a in group_accounts if a["is_intercompany"]}
    created = updated = kept = 0
    for s in M.suggest(source, group_accounts, ai=ai):
        a = by_source[s["source_account_id"]]
        m = existing.get(s["source_account_id"])
        if m and (m.status == "approved" or m.suggested_by == "user"):
            kept += 1  # never overwrite a person's decision
            continue
        if not m:
            m = models.AccountMapping(org_id=user.org_id, entity_id=e.id, source_account_id=s["source_account_id"])
            db.add(m)
            created += 1
        else:
            updated += 1
        m.source_account_name = a.get("name")
        m.source_account_type = a.get("account_type")
        m.group_account_id = s["group_account_id"]
        m.confidence = s["confidence"]
        m.reason = s["reason"]
        m.suggested_by = s["suggested_by"]
        m.status = "suggested"
        m.counterparty_entity_id = _guess_counterparty(a.get("name"), e) if s["group_account_id"] in ic_ids else None
    activity.record(db, org_id=user.org_id, event_type="consolidation.mappings_suggested", actor_type="user",
                    actor_user_id=user.id, data_source_id=e.data_source_id,
                    summary=f"Suggested mappings for {e.code}: {created} new, {updated} refreshed, {kept} kept")
    db.flush()
    return {"created": created, "updated": updated, "kept": kept}


@router.post("/entities/{entity_id}/mappings/suggest")
def suggest_mappings(entity_id: int, db: Session = Depends(get_db), user: models.User = Depends(get_current_user)):
    e = _get(db, models.GroupEntity, entity_id, user, "Entity")
    AX.require_entity(db, user, e)
    out = apply_suggestions(db, e, user, ai=M.default_ai())
    db.commit()
    return {**out, "coverage": _coverage(db, e)}


@router.get("/entities/{entity_id}/mappings")
def list_mappings(entity_id: int, db: Session = Depends(get_db), user: models.User = Depends(get_current_user)):
    e = _get(db, models.GroupEntity, entity_id, user, "Entity")
    AX.require_entity(db, user, e)
    rows = (db.query(models.AccountMapping).filter_by(entity_id=e.id)
            .order_by(models.AccountMapping.source_account_id).all())
    return {"entity": _entity_json(e), "coverage": _coverage(db, e), "mappings": [_mapping_json(m) for m in rows]}


def _needs_separate_approver(db: Session, org_id: int) -> bool:
    policy = db.get(models.ClosePolicy, org_id)
    return policy.require_separate_approver if policy else True


@router.patch("/mappings/{mapping_id}")
def update_mapping(mapping_id: int, body: MappingUpdate, db: Session = Depends(get_db),
                   user: models.User = Depends(get_current_user)):
    m = _get(db, models.AccountMapping, mapping_id, user, "Mapping")
    e = db.get(models.GroupEntity, m.entity_id)
    AX.require_entity(db, user, e)
    changes = body.model_dump(exclude_unset=True)
    if "group_account_id" in changes and changes["group_account_id"] != m.group_account_id:
        gid = changes["group_account_id"]
        if gid is not None:
            g = _get(db, models.GroupAccount, gid, user, "Group account")
            if g.group_id != e.group_id:
                raise HTTPException(status_code=400, detail="That account is on a different group's chart.")
            s_cls = M.account_class(m.source_account_type)
            if s_cls and M.account_class(g.account_type) != s_cls:
                raise HTTPException(status_code=400, detail=f"'{m.source_account_name}' is {s_cls}; "
                                                            f"'{g.name}' is {M.account_class(g.account_type)}.")
        m.group_account_id = gid
        m.suggested_by, m.confidence, m.reason = "user", None, "Chosen by hand"
        m.updated_by_user_id = user.id
        m.status, m.approved_by_user_id, m.approved_at = "suggested", None, None
    if "counterparty_entity_id" in changes and changes["counterparty_entity_id"] != m.counterparty_entity_id:
        cp = changes["counterparty_entity_id"]
        if cp is not None:
            other = _get(db, models.GroupEntity, cp, user, "Counterparty entity")
            if other.group_id != e.group_id or other.id == e.id:
                raise HTTPException(status_code=400, detail="The counterparty must be another entity in the same group.")
        m.counterparty_entity_id = cp
        m.updated_by_user_id = user.id
        if m.status == "approved":
            m.suggested_by = "user"
            m.status, m.approved_by_user_id, m.approved_at = "suggested", None, None
    status = changes.get("status")
    if status == "approved":
        if m.group_account_id is None:
            raise HTTPException(status_code=400, detail="Choose a group account before approving.")
        if (m.suggested_by == "user" and m.updated_by_user_id == user.id
                and _needs_separate_approver(db, user.org_id)):
            raise HTTPException(status_code=403, detail="You chose this mapping, so someone else needs to approve it.")
        m.status, m.approved_by_user_id, m.approved_at = "approved", user.id, datetime.utcnow()
    elif status in ("rejected", "suggested"):
        m.status, m.approved_by_user_id, m.approved_at = status, None, None
    if status or "group_account_id" in changes or "counterparty_entity_id" in changes:
        audit.append(db, user.org_id, "consolidation.mapping_changed", user.id,
                     {"entity": e.code, "mapping_id": m.id, "source_account": m.source_account_id,
                      "group_account_id": m.group_account_id, "counterparty_entity_id": m.counterparty_entity_id,
                      "status": m.status})
        activity.record(db, org_id=user.org_id, event_type="consolidation.mapping_changed", actor_type="user",
                        actor_user_id=user.id, data_source_id=e.data_source_id,
                        summary=f"{e.code} {m.source_account_name}: {m.status}",
                        details={"mapping_id": m.id, "group_account_id": m.group_account_id})
    db.commit()
    return _mapping_json(m)


@router.post("/entities/{entity_id}/mappings/approve")
def approve_confident(entity_id: int, body: ApproveBulk, db: Session = Depends(get_db),
                      user: models.User = Depends(get_current_user)):
    """Approve every rule/AI suggestion at or above min_confidence. Hand-picked
    mappings are left for individual review."""
    e = _get(db, models.GroupEntity, entity_id, user, "Entity")
    AX.require_entity(db, user, e)
    rows = (db.query(models.AccountMapping)
            .filter_by(entity_id=e.id, status="suggested")
            .filter(models.AccountMapping.group_account_id.isnot(None),
                    models.AccountMapping.suggested_by != "user",
                    models.AccountMapping.confidence >= body.min_confidence).all())
    now = datetime.utcnow()
    for m in rows:
        m.status, m.approved_by_user_id, m.approved_at = "approved", user.id, now
    audit.append(db, user.org_id, "consolidation.mappings_bulk_approved", user.id,
                 {"entity": e.code, "min_confidence": body.min_confidence, "mapping_ids": [m.id for m in rows]})
    activity.record(db, org_id=user.org_id, event_type="consolidation.mappings_approved", actor_type="user",
                    actor_user_id=user.id, data_source_id=e.data_source_id,
                    summary=f"Approved {len(rows)} mappings for {e.code} at confidence >= {body.min_confidence}")
    db.commit()
    return {"approved": len(rows), "coverage": _coverage(db, e)}


# --- FX rates ------------------------------------------------------------------------------

def _rate_json(r: models.FxRate) -> dict:
    return {"currency": r.currency, "closing_rate": r.closing_rate, "average_rate": r.average_rate,
            "historical_rate": r.historical_rate, "source": r.source,
            "updated_at": r.updated_at.isoformat() if r.updated_at else None}


@router.get("/groups/{group_id}/rates/{month}")
def get_rates(group_id: int, month: str, db: Session = Depends(get_db), user: models.User = Depends(get_current_user)):
    g = _get(db, models.ConsolidationGroup, group_id, user, "Group")
    needed = sorted({e.functional_currency for e in g.entities} - {g.presentation_currency})
    have = {r.currency: r for r in db.query(models.FxRate).filter_by(group_id=g.id, month=month)}
    return {"month": month, "presentation_currency": g.presentation_currency, "needed": needed,
            "missing": [c for c in needed if c not in have],
            "rates": [_rate_json(r) for _, r in sorted(have.items())]}


@router.put("/groups/{group_id}/rates/{month}")
def put_rates(group_id: int, month: str, body: RatesPut, db: Session = Depends(get_db),
              user: models.User = Depends(get_current_user)):
    g = _get(db, models.ConsolidationGroup, group_id, user, "Group")
    AX.require_group_wide(db, user, 'set exchange rates')
    try:
        E.parse_month(month)
    except E.ConsolidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    for r in body.rates:
        if r.currency == g.presentation_currency:
            raise HTTPException(status_code=400, detail=f"{r.currency} is the presentation currency; its rate is 1.")
        row = db.query(models.FxRate).filter_by(group_id=g.id, month=month, currency=r.currency).first()
        before = _rate_json(row) if row else None
        if not row:
            row = models.FxRate(org_id=user.org_id, group_id=g.id, month=month, currency=r.currency)
            db.add(row)
        row.closing_rate, row.average_rate = r.closing_rate, r.average_rate
        row.historical_rate, row.source, row.updated_by_user_id = r.historical_rate, r.source, user.id
        audit.append(db, user.org_id, "consolidation.rate_set", user.id,
                     {"group_id": g.id, "month": month, "currency": r.currency, "before": before,
                      "after": r.model_dump()})
    db.commit()
    return get_rates(group_id, month, db, user)


# --- runs ----------------------------------------------------------------------------------

def _run_json(db: Session, r: models.ConsolidationRun) -> dict:
    entries = db.query(models.EliminationEntry).filter_by(run_id=r.id).order_by(models.EliminationEntry.id).all()
    tb = E.consolidated_tb(r, entries)
    res = r.result_json
    pending = [e.id for e in entries if e.status == "proposed"]
    blockers = list(res["blockers"])
    if pending:
        blockers.append(f"{len(pending)} elimination entr{'y' if len(pending) == 1 else 'ies'} still to approve or reject.")
    if abs(tb["out_of_balance"]) >= 0.01:
        blockers.append(f"The consolidated TB is out of balance by {tb['out_of_balance']:,.2f}.")
    return {"id": r.id, "group_id": r.group_id, "month": r.month, "status": r.status,
            "snapshot_hash": r.snapshot_hash, "created_at": r.created_at.isoformat() if r.created_at else None,
            "run_by_user_id": r.run_by_user_id, "approved_by_user_id": r.approved_by_user_id,
            "approved_at": r.approved_at.isoformat() if r.approved_at else None,
            "presentation_currency": res["presentation_currency"],
            "summary": res["summary"], "warnings": res["warnings"], "blockers": blockers,
            "translations": res["translations"], "intercompany": res["intercompany"],
            "eliminations": [{"id": e.id, "kind": e.kind, "description": e.description, "lines": e.lines_json,
                              "status": e.status, "decided_by_user_id": e.decided_by_user_id, "note": e.note}
                             for e in entries],
            "consolidated_tb": tb}


@router.post("/groups/{group_id}/runs")
def create_run(group_id: int, body: RunCreate, db: Session = Depends(get_db),
               user: models.User = Depends(get_current_user)):
    g = _get(db, models.ConsolidationGroup, group_id, user, "Group")
    AX.require_group_wide(db, user, 'run the consolidation')
    if not g.entities:
        raise HTTPException(status_code=400, detail="Add entities to the group first.")
    try:
        r = E.run(db, g, body.month, user)
    except E.ConsolidationError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    activity.record(db, org_id=user.org_id, event_type="consolidation.run", actor_type="user", actor_user_id=user.id,
                    summary=f"Consolidated {g.name} for {body.month}: {r.result_json['summary']['ic_breaks']} "
                            f"intercompany break(s)")
    db.commit()
    return _run_json(db, r)


@router.get("/groups/{group_id}/runs")
def list_runs(group_id: int, month: Optional[str] = None, db: Session = Depends(get_db),
              user: models.User = Depends(get_current_user)):
    g = _get(db, models.ConsolidationGroup, group_id, user, "Group")
    q = db.query(models.ConsolidationRun).filter_by(group_id=g.id)
    if month:
        q = q.filter_by(month=month)
    return [{"id": r.id, "month": r.month, "status": r.status, "summary": (r.result_json or {}).get("summary"),
             "created_at": r.created_at.isoformat() if r.created_at else None}
            for r in q.order_by(models.ConsolidationRun.id.desc()).limit(50)]


@router.get("/runs/{run_id}")
def get_run(run_id: int, db: Session = Depends(get_db), user: models.User = Depends(get_current_user)):
    return AX.scope_run(_run_json(db, _get(db, models.ConsolidationRun, run_id, user, "Run")),
                        AX.allowed_codes(db, user))


@router.patch("/eliminations/{entry_id}")
def decide_elimination(entry_id: int, body: Decision, db: Session = Depends(get_db),
                       user: models.User = Depends(get_current_user)):
    en = _get(db, models.EliminationEntry, entry_id, user, "Elimination entry")
    AX.require_group_wide(db, user, 'decide elimination entries')
    r = db.get(models.ConsolidationRun, en.run_id)
    if r.status not in ("draft", "blocked"):
        raise HTTPException(status_code=409, detail=f"This run is {r.status}; its entries can't change.")
    if body.status == "approved" and r.run_by_user_id == user.id and _needs_separate_approver(db, user.org_id):
        raise HTTPException(status_code=403,
                            detail="You ran this consolidation, so someone else needs to approve its entries.")
    en.status, en.note = body.status, body.note
    en.decided_by_user_id = user.id if body.status != "proposed" else None
    en.decided_at = datetime.utcnow() if body.status != "proposed" else None
    audit.append(db, user.org_id, "consolidation.elimination_decided", user.id,
                 {"run_id": r.id, "entry_id": en.id, "status": en.status, "note": en.note,
                  "description": en.description, "lines": en.lines_json})
    db.commit()
    return _run_json(db, r)


@router.post("/runs/{run_id}/approve")
def approve_run(run_id: int, db: Session = Depends(get_db), user: models.User = Depends(get_current_user)):
    r = _get(db, models.ConsolidationRun, run_id, user, "Run")
    AX.require_group_wide(db, user, 'approve the consolidation')
    if r.status != "draft":
        raise HTTPException(status_code=409, detail=f"Only a draft run can be approved; this one is {r.status}.")
    state = _run_json(db, r)
    if state["blockers"]:
        raise HTTPException(status_code=409, detail="Resolve first: " + " ".join(state["blockers"]))
    if r.run_by_user_id == user.id and _needs_separate_approver(db, user.org_id):
        raise HTTPException(status_code=403, detail="You ran this consolidation, so someone else needs to approve it.")
    r.status, r.approved_by_user_id, r.approved_at = "approved", user.id, datetime.utcnow()
    tb_hash = hashlib.sha256(json.dumps(state["consolidated_tb"], sort_keys=True).encode()).hexdigest()
    audit.append(db, user.org_id, "consolidation.approved", user.id,
                 {"run_id": r.id, "month": r.month, "snapshot_hash": r.snapshot_hash, "consolidated_tb_hash": tb_hash})
    db.commit()
    return _run_json(db, r)


@router.post("/runs/{run_id}/reopen")
def reopen_run(run_id: int, db: Session = Depends(get_db), user: models.User = Depends(get_current_user)):
    r = _get(db, models.ConsolidationRun, run_id, user, "Run")
    AX.require_group_wide(db, user, 'reopen the consolidation')
    if r.status != "approved":
        raise HTTPException(status_code=409, detail="Only an approved run can be reopened.")
    r.status, r.approved_by_user_id, r.approved_at = "draft", None, None
    audit.append(db, user.org_id, "consolidation.reopened", user.id, {"run_id": r.id, "month": r.month})
    db.commit()
    return _run_json(db, r)


@router.get("/runs/{run_id}/drill/{code}")
def drill(run_id: int, code: str, db: Session = Depends(get_db), user: models.User = Depends(get_current_user)):
    r = _get(db, models.ConsolidationRun, run_id, user, "Run")
    codes = AX.allowed_codes(db, user)
    lines = [l for l in E.drill(db, r, code) if codes is None or l["entity"] in codes]
    return {"code": code, "lines": lines}


@router.get("/runs/{run_id}/evidence")
def evidence(run_id: int, db: Session = Depends(get_db), user: models.User = Depends(get_current_user)):
    r = _get(db, models.ConsolidationRun, run_id, user, "Run")
    AX.require_group_wide(db, user, 'download the evidence pack')
    g = db.get(models.ConsolidationGroup, r.group_id)
    name = re.sub(r"[^A-Za-z0-9]+", "-", g.name).strip("-").lower()
    return Response(content=EV.build(db, r), media_type=XLSX,
                    headers={"Content-Disposition": f'attachment; filename="{name}-{r.month}-consolidation.xlsx"'})


@router.get("/audit/verify")
def verify_audit(db: Session = Depends(get_db), user: models.User = Depends(get_current_user)):
    return audit.verify(db, user.org_id)


@router.post("/demo")
def create_demo(db: Session = Depends(get_db), user: models.User = Depends(get_current_user)):
    """Synthetic AU parent with India, UAE and NZ subsidiaries for October 2026."""
    from app.consolidation import demo
    AX.require_group_wide(db, user, 'create the demo group')
    g = demo.create(db, user)
    db.commit()
    return {"id": g.id, "name": g.name, "month": demo.MONTH}


# --- entity-scoped access (owner only) ---------------------------------------------------------

class AccessPut(BaseModel):
    entity_codes: List[str] = Field(default_factory=list, max_length=500)


def _access_json(db: Session, u: models.User) -> dict:
    rows = db.query(models.EntityAccess).filter_by(user_id=u.id).order_by(models.EntityAccess.entity_code).all()
    return {"user_id": u.id, "email": u.email, "name": u.name, "role": u.role,
            "scope": "group" if not rows else "entities",
            "entity_codes": [r.entity_code for r in rows], "sources": sorted({r.source for r in rows})}


@router.get("/access")
def list_access(db: Session = Depends(get_db), user: models.User = Depends(require_owner)):
    users = db.query(models.User).filter_by(org_id=user.org_id).order_by(models.User.id).all()
    return [_access_json(db, u) for u in users]


@router.put("/access/{user_id}")
def put_access(user_id: int, body: AccessPut, db: Session = Depends(get_db), user: models.User = Depends(require_owner)):
    """Limit a user to these entity codes; an empty list gives group-wide access.
    Rows synced from SSO groups are left alone: change the directory group instead."""
    target = _get(db, models.User, user_id, user, "User")
    if target.id == user.id and body.entity_codes:
        raise HTTPException(status_code=400, detail="You can't limit your own access.")
    before = _access_json(db, target)
    AX.set_codes(db, target, body.entity_codes, source="manual")
    after = _access_json(db, target)
    audit.append(db, user.org_id, "consolidation.access_changed", user.id,
                 {"user_id": target.id, "before": before["entity_codes"], "after": after["entity_codes"]})
    db.commit()
    return after

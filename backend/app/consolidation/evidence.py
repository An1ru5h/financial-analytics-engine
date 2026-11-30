"""Consolidation evidence pack: one workbook a reviewer or auditor can follow
without opening Sidwell -- inputs, rates, mappings, translation, intercompany
matching, eliminations and who approved them, the consolidated TB, and the
audit chain with its verification result."""
from __future__ import annotations

import io

import pandas as pd
from sqlalchemy.orm import Session

from app.consolidation import audit
from app.consolidation import engine as E
from app.db import models


def _who(db: Session, user_id) -> str:
    u = db.get(models.User, user_id) if user_id else None
    return (u.email or u.name or f"user {u.id}") if u else ""


def build(db: Session, run: models.ConsolidationRun) -> bytes:
    group = db.get(models.ConsolidationGroup, run.group_id)
    res = run.result_json
    entries = db.query(models.EliminationEntry).filter_by(run_id=run.id).order_by(models.EliminationEntry.id).all()
    tb = E.consolidated_tb(run, entries)
    chain = audit.verify(db, run.org_id)

    summary = [
        ("Group", group.name), ("Month", run.month), ("Presentation currency", group.presentation_currency),
        ("Run", run.id), ("Status", run.status), ("Run at", run.created_at.isoformat() if run.created_at else ""),
        ("Run by", _who(db, run.run_by_user_id)), ("Approved by", _who(db, run.approved_by_user_id)),
        ("Approved at", run.approved_at.isoformat() if run.approved_at else ""),
        ("Input snapshot SHA-256", run.snapshot_hash),
        ("Entities consolidated", res["summary"]["entities"]),
        ("Intercompany pairs / breaks", f"{res['summary']['ic_pairs']} / {res['summary']['ic_breaks']}"),
        ("Translation reserve (CTA) total", res["summary"]["cta_total"]),
        ("Consolidated TB out of balance", tb["out_of_balance"]),
        ("Blockers", " | ".join(res["blockers"]) or "None"),
        ("Warnings", " | ".join(res["warnings"]) or "None"),
        ("Audit chain", f"Verified, {chain['entries']} entries, head {chain.get('head')}" if chain["ok"]
         else f"BROKEN at entry {chain['broken_at']}: {chain['reason']}"),
    ]
    rates = [{"Currency": t["currency"], "Closing": (t["rates"] or {}).get("closing_rate"),
              "Average": (t["rates"] or {}).get("average_rate"), "Historical": (t["rates"] or {}).get("historical_rate"),
              "Source": (t["rates"] or {}).get("source")} for t in res["translations"]]
    translation = [{"Entity": t["code"], "Source account": f"{l['source_account_id']} {l['source_account_name']}",
                    "Group account": f"{l['code']} {l['name']}", "Local": l["local"], "Currency": t["currency"],
                    "Method": l["fx_method"], "Rate": l["rate"], "Translated": l["translated"]}
                   for t in res["translations"] for l in t["lines"]]
    translation += [{"Entity": t["code"], "Group account": f"{E.CTA['code']} {E.CTA['name']}",
                     "Translated": t["cta"]} for t in res["translations"]]
    mappings = []
    for e in group.entities:
        for m in db.query(models.AccountMapping).filter_by(entity_id=e.id).order_by(models.AccountMapping.source_account_id):
            g = db.get(models.GroupAccount, m.group_account_id) if m.group_account_id else None
            mappings.append({"Entity": e.code, "Source account": f"{m.source_account_id} {m.source_account_name}",
                             "Group account": f"{g.code} {g.name}" if g else "", "Status": m.status,
                             "Suggested by": m.suggested_by, "Confidence": m.confidence, "Reason": m.reason,
                             "Approved by": _who(db, m.approved_by_user_id),
                             "Approved at": m.approved_at.isoformat() if m.approved_at else ""})
    ic = [{"Pair": m["pair"], "Status": m["status"], f"A side": m["a_translated"], "B side": m["b_translated"],
           "Difference": m["difference"], "Cause": m["cause"], "Reason": m["reason"]} for m in res["intercompany"]]
    elim = [{"Entry": e.id, "Status": e.status, "Decided by": _who(db, e.decided_by_user_id),
             "Description": e.description, "Account": f"{l['code']} {l['name']}", "Entity": l["entity_code"],
             "Debit": l["debit"], "Credit": l["credit"]} for e in entries for l in e.lines_json]
    ctb = [{"Code": r["code"], "Account": r["name"], **{k: v for k, v in r["by_entity"].items()},
            "Aggregate": r["aggregate"], "Eliminations": r["eliminations_approved"],
            "Consolidated": r["consolidated"]} for r in tb["rows"]]
    chain_rows = [{"Seq": c.seq, "At": c.created_at, "Event": c.event_type, "By": _who(db, c.actor_user_id),
                   "Payload": str(c.payload_json), "Prev hash": c.prev_hash, "Hash": c.hash}
                  for c in db.query(models.AuditChainEntry).filter_by(org_id=run.org_id).order_by(models.AuditChainEntry.seq)]

    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as xw:
        for name, data in (("Summary", pd.DataFrame(summary, columns=["Item", "Value"])),
                           ("Consolidated TB", pd.DataFrame(ctb)), ("FX rates", pd.DataFrame(rates)),
                           ("Translation", pd.DataFrame(translation)), ("Mappings", pd.DataFrame(mappings)),
                           ("Intercompany", pd.DataFrame(ic or [{"Pair": "No intercompany balances"}])),
                           ("Eliminations", pd.DataFrame(elim or [{"Entry": "None"}])),
                           ("Audit chain", pd.DataFrame(chain_rows))):
            data.to_excel(xw, sheet_name=name, index=False)
    return buf.getvalue()

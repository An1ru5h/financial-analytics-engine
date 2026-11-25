"""The evidence pack: one Excel file with everything a reviewer or auditor
needs to follow the close without opening Sidwell -- what was read, how it
was checked, what didn't match, how each variance was explained and who
approved what."""
from __future__ import annotations

import io

import pandas as pd
from sqlalchemy.orm import Session

from app.close.engine import _latest_run, period_state
from app.db import models

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def build_evidence_pack(db: Session, period: models.ClosePeriod) -> bytes:
    state = period_state(db, period)
    run = _latest_run(db, period.id, succeeded=True)
    snapshot = (run.snapshot_json or {}) if run else {}
    p, r, inputs = state["period"], state["run"] or {}, state["inputs"]

    summary = [
        ("Period", p["month"]),
        ("Status", p["status"]),
        ("Ledger source", (p["data_source"] or {}).get("name")),
        ("Close run", r.get("id")),
        ("Run at", r.get("finished_at")),
        ("Run by", r.get("by")),
        ("Snapshot SHA-256", r.get("snapshot_hash")),
        ("Mapping", (state["mapping"] or {}).get("label")),
        ("Materiality", f"max(${p['materiality_abs']:,.2f}, {p['materiality_pct']:.0%} of budget)"),
        ("Budget", (inputs["budget"] or {}).get("label")),
        ("Budget basis", (inputs["budget"] or {}).get("basis")),
        ("Bank statement", (inputs["bank"] or {}).get("label")),
        ("Bank statement notes", " ".join((inputs["bank"] or {}).get("notes", []))),
        ("Bank statement file SHA-256", ((inputs["bank"] or {}).get("source") or {}).get("sha256") or "Generated, no file"),
        ("Budget file SHA-256", ((inputs["budget"] or {}).get("source") or {}).get("sha256") or "Generated, no file"),
        ("Budget rows not matched to an account", "; ".join(
            f"row {u['row']} {u['account']} ({u['amount']:,.2f})" for u in (inputs["budget"] or {}).get("unmatched", [])) or "None"),
        ("Prepared by (ran the close)", r.get("by")),
        ("Approval separation", "On: whoever runs the close can't approve it" if state["policy"]["require_separate_approver"]
            else f"Off since {state['policy']['updated_at']} by {state['policy']['updated_by']}: {state['policy']['reason']}"),
        ("Approved by", p["approved_by"]),
        ("Approved at", p["approved_at"]),
        ("Open blockers", " ".join(state["blockers"]) or "None"),
    ]
    tie_outs = [
        {"Check": c["name"], "Result": c["status"], "Expected": c["expected"], "Actual": c["actual"],
         "Difference": c["difference"], "Detail": c["detail"], "Sources": ", ".join(c["sources"]),
         "Breaks": len(c["breaks"])}
        for c in state["tie_outs"]
    ]
    bank = state["bank"] or {}
    recon_summary = [
        ("Account", bank.get("account_name")),
        ("Balance per books", bank.get("book_balance")),
        ("Less: in books, not yet on statement", bank.get("outstanding_total")),
        ("Add: on statement, not yet in books", bank.get("not_in_books_total")),
        ("Adjusted book balance", bank.get("adjusted_book_balance")),
        ("Balance per bank statement", bank.get("bank_balance")),
        ("Unexplained difference", bank.get("unexplained_difference")),
        ("Matching rule", bank.get("match_rule")),
    ]
    matches = [
        {"Ledger date": m["ledger"]["txn_date"], "Type": m["ledger"].get("txn_type"),
         "Txn id": m["ledger"].get("txn_id"), "Counterparty": m["ledger"].get("counterparty"),
         "Amount": m["ledger"]["amount"], "Bank line": m["bank"]["id"], "Bank date": m["bank"]["date"],
         "Bank description": m["bank"]["description"], "Days to clear": m["days_to_clear"]}
        for m in bank.get("matched", [])
    ]
    exceptions = [
        {"Kind": e["kind"], "Item": e["title"], "Amount": e["amount"], "Material": e["material"],
         "Status": e["status"], "Note": e["note"], "Decided by": e["decided_by"], "Decided at": e["decided_at"],
         "Detail": e["detail"]}
        for e in state["exceptions"]
    ]
    variances = [
        {"Account": v["account_name"], "Reporting line": v["reporting_line"], "Actual": v["actual"],
         "Budget": v["budget"], "Prior month": v["prior"], "Variance": v["variance"],
         "Variance %": None if v["variance_pct"] is None else round(v["variance_pct"] * 100, 1),
         "Material": v["material"], "Explanation": v["explanation"], "Nature": v["nature"],
         "Written by": {"ai": "AI (checked against the facts)", "code": "Code", "none": ""}.get(v["explained_by"], ""),
         "Cited transactions": ", ".join(v["evidence"].get("cited_txn_ids", [])),
         "Owner comment": v["owner_comment"], "Status": v["status"], "Approved by": v["approved_by"],
         "Approved at": v["approved_at"]}
        for v in state["variances"]
    ]
    postings = [
        {"Account": g["account_name"], "Date": g["txn_date"], "Type": g["txn_type"], "Txn id": g["txn_id"],
         "Doc": g["doc_number"], "Counterparty": g["counterparty"], "Memo": g["memo"],
         "Split": g["split_account"], "Amount": g["amount"]}
        for g in snapshot.get("gl_detail", [])
    ]
    activity = [{"When": a["at"], "Who": a["by"], "What": a["summary"], "Result": a["result"]} for a in state["activity"]]
    comp = state.get("comparison")
    side_by_side = [
        {"Account": c["account_name"], "Sidwell actual": c["sidwell_actual"], "Team signed-off": c["team_actual"],
         "Difference": c["difference"], "Result": c["status"].replace("_", " "), "Material": c["material"],
         "Sidwell explanation": c["sidwell_explanation"], "Team comment": c["team_comment"]}
        for c in (comp or {}).get("rows", [])
    ]

    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as xw:
        pd.DataFrame(summary, columns=["Item", "Value"]).to_excel(xw, sheet_name="Summary", index=False)
        pd.DataFrame(tie_outs or [{"Check": "No run yet"}]).to_excel(xw, sheet_name="Tie-outs", index=False)
        pd.DataFrame(recon_summary, columns=["Item", "Value"]).to_excel(xw, sheet_name="Bank reconciliation", index=False)
        pd.DataFrame(matches or [{"Ledger date": "No matches"}]).to_excel(xw, sheet_name="Bank matches", index=False)
        pd.DataFrame(exceptions or [{"Kind": "None"}]).to_excel(xw, sheet_name="Exceptions", index=False)
        pd.DataFrame(variances or [{"Account": "None"}]).to_excel(xw, sheet_name="Variances", index=False)
        pd.DataFrame(postings or [{"Account": "None"}]).to_excel(xw, sheet_name="GL postings", index=False)
        pd.DataFrame(activity or [{"What": "None"}]).to_excel(xw, sheet_name="Activity", index=False)
        if side_by_side:
            pd.DataFrame(side_by_side).to_excel(xw, sheet_name="Side by side", index=False)
        for ws in xw.book.worksheets:
            for col in ws.columns:
                width = max((len(str(c.value)) for c in col if c.value is not None), default=8)
                ws.column_dimensions[col[0].column_letter].width = min(max(width + 2, 10), 70)
    return buf.getvalue()

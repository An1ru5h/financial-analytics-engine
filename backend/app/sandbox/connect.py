"""Pull a quarter's general ledger from a connected ledger (QuickBooks,
NetSuite, Xero, ...) into the same line shape ingest.read_gl produces.

The connector returns real names, so the caller masks the result on the
server straight away (pipeline.add_pulled_gl) before anything is stored.
"""
from __future__ import annotations

from datetime import date, datetime, timezone
from typing import List, Tuple

from app.sandbox.ingest import PNL_TYPES, _issue, _norm, normalise_type, quarter_bounds

MAX_PULL_LINES = 200_000


class PullError(ValueError):
    """The ledger couldn't be read. The message is for the user."""


def _rows(table) -> List[dict]:
    if table is None:
        return []
    if hasattr(table, "to_dicts"):
        return table.to_dicts()
    return list(table)


def pull_gl(conn, quarter: str, source_name: str) -> Tuple[dict, List[dict], dict]:
    """(gl, issues, preview), like ingest.read_gl, for the quarter."""
    start, end, months = quarter_bounds(quarter)
    try:
        detail = conn.ledger_gl_detail(start, end)
        accounts = _rows(conn.read_table("accounts"))
    except Exception as e:  # connector and network errors carry their own message
        raise PullError(f"Couldn't read the ledger from {source_name}: {e}")
    if len(detail) > MAX_PULL_LINES:
        raise PullError(f"{source_name} returned {len(detail):,} ledger lines for {quarter}; the review holds up to "
                        f"{MAX_PULL_LINES:,}. Export one entity at a time instead.")

    by_id = {str(a.get("id")): a for a in accounts if a.get("id") is not None}
    issues: List[dict] = []
    lines, untyped, skipped = [], 0, 0
    for i, r in enumerate(detail):
        raw_date = str(r.get("txn_date") or "")[:10]
        try:
            d = date.fromisoformat(raw_date)
        except ValueError:
            skipped += 1
            continue
        acc = by_id.get(str(r.get("account_id")), {})
        code = str(acc.get("number") or r.get("account_id") or "").strip()
        name = str(r.get("account_name") or acc.get("name") or code).strip()
        if not acc.get("account_type"):
            untyped += 1
        atype = normalise_type(str(acc.get("account_type") or ""), code, name)
        ent = str(r.get("entity") or source_name)
        doc = str(r.get("doc_number") or "").strip()
        line_id = f"GL{i + 1:05d}"
        txn_key = doc or (str(r["txn_id"]) if r.get("txn_id") else line_id)
        lines.append({
            "line_id": line_id,
            "txn_id": f"{ent}|{txn_key}",
            "date": d.isoformat(),
            "month": d.strftime("%Y-%m"),
            "entity": ent,
            "account_code": code,
            "account_name": name or code,
            "account_key": code or _norm(name),
            "account_type": atype,
            "section": PNL_TYPES.get(atype),
            "txn_type": str(r.get("txn_type") or "").strip(),
            "doc": doc,
            "counterparty": str(r.get("counterparty") or "").strip(),
            "memo": str(r.get("memo") or "").strip(),
            # Connectors give the amount in the account's natural direction,
            # the same convention read_gl uses.
            "amount": round(float(r.get("amount") or 0.0), 2),
            "extra": {},
        })
    if skipped:
        issues.append(_issue("warning", f"{skipped} lines had no readable date and were left out."))
    if untyped:
        issues.append(_issue("warning", f"{untyped} lines' account types weren't in {source_name}'s chart of accounts, "
                                        "so they were guessed from account codes and names."))
    if not any(l["month"] in months for l in lines):
        raise PullError(f"{source_name} has no ledger lines dated in {quarter} "
                        f"({start:%d %b %Y} to {end:%d %b %Y}). Pick another quarter.")
    entities = sorted({l["entity"] for l in lines})
    preview = {"columns": {}, "rows_read": len(lines), "entities": entities, "extra_columns": [],
               "pulled_from": source_name,
               "pulled_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    return {"lines": lines, "entities": entities}, issues, preview

"""Consolidate a group for one month.

1. Read each entity's trial balance at the month end through its ledger
   connector (QuickBooks, NetSuite or uploaded files -- same contract).
2. Map every account onto the group chart (approved mappings only).
3. Translate into the presentation currency: closing rate for the balance
   sheet, average for P&L, historical for equity (or whatever the group
   account overrides). The difference that leaves in each entity's translated
   TB is its foreign currency translation reserve (CTA).
4. Match intercompany balances pair by pair, separately for balance sheet and
   P&L, and say why each break exists: in transit, exchange rate, not booked,
   or an unexplained amount.
5. Propose one elimination journal per intercompany pair. Any break goes to
   an "intercompany differences" line so the TB still balances and the break
   stays visible.

compute() is pure (inputs in, result out) so it's tested without a database;
run() gathers the inputs and stores the result.
"""
from __future__ import annotations

import hashlib
import json
from datetime import date, datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy.orm import Session

from app.connectors.factory import get_connector
from app.connectors.ledger import month_bounds
from app.consolidation import audit
from app.consolidation import mapping as M
from app.db import models

CTA = {"code": "FCTR", "name": "Foreign currency translation reserve", "account_type": "Equity"}
IC_DIFF = {"code": "ICDIFF", "name": "Intercompany differences (unreconciled)", "account_type": "Other Current Asset"}
TIMING_DAYS = 7  # GL entries this close to month end can be in transit


class ConsolidationError(ValueError):
    pass


def _r(x: float) -> float:
    return round(x + 0.0, 2)


def parse_month(month: str) -> Tuple[date, date]:
    try:
        return month_bounds(date.fromisoformat(f"{month}-01"))
    except ValueError:
        raise ConsolidationError(f"'{month}' isn't a month. Use YYYY-MM.")


def _rate(currency: str, method: str, rates: Dict[str, dict], pres: str) -> Tuple[Optional[float], Optional[str]]:
    if currency == pres:
        return 1.0, None
    r = rates.get(currency)
    if not r:
        return None, None
    if method == "historical":
        if r.get("historical_rate"):
            return r["historical_rate"], None
        return r["closing_rate"], f"No historical {currency} rate; equity translated at closing"
    return (r["average_rate"] if method == "average" else r["closing_rate"]), None


def _side(pair_key: Tuple[int, int, str], entities: Dict[int, dict]) -> str:
    a, b, kind = pair_key
    return f"{entities[a]['code']} ↔ {entities[b]['code']} ({'balance sheet' if kind == 'balance' else 'P&L'})"


def compute(group: dict, entities: List[dict], group_accounts: List[dict], rates: Dict[str, dict],
            month: str) -> Dict[str, Any]:
    """group: {name, presentation_currency}
    entities: [{id, code, name, functional_currency, method, ownership_pct,
                tb: [{account_id, account_name, balance}] | None, gl: [...], error: str|None,
                mappings: {source_account_id: {group_account_id, counterparty_entity_id, status}}}]
    group_accounts: [{id, code, name, account_type, fx_method, is_intercompany}]
    rates: {currency: {closing_rate, average_rate, historical_rate}}"""
    pres = group["presentation_currency"]
    ga = {g["id"]: g for g in group_accounts}
    ents = {e["id"]: e for e in entities}
    blockers: List[str] = []
    warnings: List[str] = []
    translations: List[dict] = []
    ic: Dict[Tuple[int, int, str], Dict[int, dict]] = {}
    missing_rates = set()
    _, month_end = parse_month(month)

    for e in entities:
        if e["method"] != "full":
            warnings.append(f"{e['code']} uses the {e['method']} method and isn't consolidated line by line.")
            continue
        if e.get("error"):
            blockers.append(f"{e['code']}: {e['error']}")
            continue
        if e.get("tb") is None:
            blockers.append(f"{e['code']} has no ledger connected.")
            continue
        if e["ownership_pct"] < 100:
            warnings.append(f"{e['code']} is {e['ownership_pct']:g}% owned; non-controlling interest isn't split out yet.")
        cur = e["functional_currency"]
        lines, unmapped = [], []
        for row in e["tb"]:
            bal = row["balance"]
            if abs(bal) < 0.005:
                continue
            m = e["mappings"].get(str(row["account_id"]))
            if not m or m["status"] != "approved" or m["group_account_id"] not in ga:
                unmapped.append(f"{row['account_id']} {row['account_name']} ({bal:,.2f} {cur})")
                continue
            g = ga[m["group_account_id"]]
            method = g.get("fx_method") or M.default_fx_method(g["account_type"])
            rate, note = _rate(cur, method, rates, pres)
            if rate is None:
                missing_rates.add(cur)
                continue
            if note and note not in warnings:
                warnings.append(note)
            tr = bal * rate
            lines.append({"source_account_id": str(row["account_id"]), "source_account_name": row["account_name"],
                          "group_account_id": g["id"], "code": g["code"], "name": g["name"], "local": _r(bal),
                          "fx_method": method, "rate": rate, "translated": _r(tr),
                          "counterparty_entity_id": m.get("counterparty_entity_id")})
            if g.get("is_intercompany"):
                cp = m.get("counterparty_entity_id")
                if cp is None or cp not in ents:
                    blockers.append(f"{e['code']} {row['account_name']} is intercompany but has no counterparty entity.")
                else:
                    kind = "balance" if M.account_class(g["account_type"]) in ("asset", "liability", "equity") else "pnl"
                    key = (min(e["id"], cp), max(e["id"], cp), kind)
                    side = ic.setdefault(key, {}).setdefault(e["id"], {"translated": 0.0, "local": 0.0, "accounts": []})
                    side["translated"] += tr
                    side["local"] += bal
                    side["accounts"].append({"source_account_id": str(row["account_id"]), "group_account_id": g["id"],
                                             "translated": tr})
        if unmapped:
            blockers.append(f"{e['code']} has {len(unmapped)} account(s) with a balance and no approved mapping: "
                            + "; ".join(unmapped[:5]) + (" …" if len(unmapped) > 5 else ""))
        total = sum(l["translated"] for l in lines)
        cta = -total
        translations.append({"entity_id": e["id"], "code": e["code"], "name": e["name"], "currency": cur,
                             "rates": rates.get(cur) if cur != pres else {"closing_rate": 1, "average_rate": 1},
                             "lines": lines, "local_balance_check": _r(sum(l["local"] for l in lines)),
                             "cta": _r(cta)})
    for cur in sorted(missing_rates):
        blockers.append(f"Enter {month} closing and average rates for {cur} ({pres} per 1 {cur}).")

    # --- intercompany ----------------------------------------------------------------
    matches, eliminations = [], []
    for key in sorted(ic):
        a_id, b_id, kind = key
        sides = ic[key]
        a = sides.get(a_id, {"translated": 0.0, "local": 0.0, "accounts": []})
        b = sides.get(b_id, {"translated": 0.0, "local": 0.0, "accounts": []})
        diff = a["translated"] + b["translated"]
        size = max(abs(a["translated"]), abs(b["translated"]))
        tol = max(1.0, 0.0005 * size)
        status, reason, cause, evidence = "matched", "Both sides agree", None, []
        if abs(diff) > tol:
            status = "break"
            cause, reason, evidence = _explain(key, a, b, diff, ents, rates, pres, month_end)
        matches.append({"pair": _side(key, ents), "kind": kind,
                        "entity_a": ents[a_id]["code"], "entity_b": ents[b_id]["code"],
                        "a_translated": _r(a["translated"]), "b_translated": _r(b["translated"]),
                        "a_local": _r(a["local"]), "b_local": _r(b["local"]),
                        "a_currency": ents[a_id]["functional_currency"], "b_currency": ents[b_id]["functional_currency"],
                        "difference": _r(diff), "status": status, "cause": cause, "reason": reason,
                        "evidence": evidence})
        # Elimination: reverse every intercompany balance in the pair.
        agg: Dict[Tuple[int, int], float] = {}
        for eid, side in ((a_id, a), (b_id, b)):
            for acc in side["accounts"]:
                agg[(eid, acc["group_account_id"])] = agg.get((eid, acc["group_account_id"]), 0.0) + acc["translated"]
        jl = []
        for (eid, gid), amt in sorted(agg.items()):
            if abs(amt) < 0.005:
                continue
            g = ga[gid]
            jl.append({"group_account_id": gid, "code": g["code"], "name": g["name"], "entity_code": ents[eid]["code"],
                       "debit": _r(-amt) if amt < 0 else 0.0, "credit": _r(amt) if amt > 0 else 0.0})
        if abs(diff) >= 0.005:
            jl.append({"group_account_id": None, "code": IC_DIFF["code"], "name": IC_DIFF["name"], "entity_code": None,
                       "debit": _r(diff) if diff > 0 else 0.0, "credit": _r(-diff) if diff < 0 else 0.0})
        if jl:
            desc = f"Eliminate intercompany {('balances' if kind == 'balance' else 'income and expense')} {_side(key, ents)}"
            if status == "break":
                desc += f"; {abs(diff):,.2f} {pres} break held in {IC_DIFF['code']} until resolved"
            eliminations.append({"kind": "intercompany", "pair": _side(key, ents), "description": desc, "lines": jl})

    # --- aggregate trial balance (before eliminations) ------------------------------------
    rows: Dict[str, dict] = {}

    def _row(code, name, atype, gid=None):
        return rows.setdefault(code, {"group_account_id": gid, "code": code, "name": name, "account_type": atype,
                                      "by_entity": {}, "aggregate": 0.0})

    for t in translations:
        for l in t["lines"]:
            g = ga[l["group_account_id"]]
            r = _row(g["code"], g["name"], g["account_type"], g["id"])
            r["by_entity"][t["code"]] = _r(r["by_entity"].get(t["code"], 0.0) + l["translated"])
            r["aggregate"] += l["translated"]
        if abs(t["cta"]) >= 0.005:
            r = _row(CTA["code"], CTA["name"], CTA["account_type"])
            r["by_entity"][t["code"]] = t["cta"]
            r["aggregate"] += t["cta"]
    for r in rows.values():
        r["aggregate"] = _r(r["aggregate"])
    tb = sorted(rows.values(), key=lambda r: (r["code"] in (CTA["code"], IC_DIFF["code"]), r["code"]))
    breaks = [m for m in matches if m["status"] == "break"]
    return {
        "month": month, "presentation_currency": pres,
        "blockers": blockers, "warnings": warnings,
        "translations": translations, "intercompany": matches, "eliminations": eliminations,
        "aggregate_tb": tb, "aggregate_out_of_balance": _r(sum(r["aggregate"] for r in tb)),
        "summary": {"entities": len(translations), "ic_pairs": len(matches), "ic_breaks": len(breaks),
                    "ic_break_total": _r(sum(abs(m["difference"]) for m in breaks)),
                    "cta_total": _r(sum(t["cta"] for t in translations))},
    }


def _gl_amount(p: dict, account_type: Optional[str] = None) -> float:
    """A GL line as debit minus credit. The ledger contract gives `amount` in
    the account's natural sign (credits positive for liabilities, equity and
    income); raw postings give debit and credit."""
    if "amount" in p and p.get("debit") is None:
        amt = p.get("amount") or 0.0
        return -amt if M.account_class(account_type) in ("liability", "equity", "income") else amt
    return (p.get("debit") or 0) - (p.get("credit") or 0)


def _explain(key, a, b, diff, ents, rates, pres, month_end) -> Tuple[str, str, List[dict]]:
    a_id, b_id, _ = key
    A, B = ents[a_id], ents[b_id]
    for missing, other in ((b, A), (a, B)):
        if abs(missing["translated"]) < 0.005:
            who = B if missing is b else A
            return ("not_booked",
                    f"{who['code']} has nothing booked with {other['code']}; {other['code']} shows "
                    f"{abs(diff):,.2f} {pres}.", [])
    # In transit: one entry near month end, on one side only, the size of the break.
    cutoff = (month_end - timedelta(days=TIMING_DAYS)).isoformat()
    for eid, side in ((a_id, a), (b_id, b)):
        e = ents[eid]
        accts = {acc["source_account_id"] for acc in side["accounts"]}
        rate = (1.0 if e["functional_currency"] == pres else (rates.get(e["functional_currency"]) or {}).get("closing_rate"))
        if not rate:
            continue
        for p in e.get("gl") or []:
            if p["account_id"] not in accts or p["txn_date"] < cutoff:
                continue
            amt = _gl_amount(p)
            if abs(abs(amt * rate) - abs(diff)) <= max(1.0, 0.01 * abs(diff)):
                other = ents[b_id if eid == a_id else a_id]
                ref = p.get("doc_number") or p.get("txn_id") or "an entry"
                return ("in_transit",
                        f"In transit: {ref} for {abs(amt):,.2f} {e['functional_currency']} on {p['txn_date']} is in "
                        f"{e['code']}'s books only. {other['code']} hasn't recorded it yet.",
                        [{"entity": e["code"], "txn_date": p["txn_date"], "doc_number": p.get("doc_number"),
                          "txn_id": p.get("txn_id"), "memo": p.get("memo"), "amount": _r(amt)}])
    size = max(abs(a["translated"]), abs(b["translated"]))
    if size and abs(diff) / size < 0.03:
        ca = (rates.get(A["functional_currency"]) or {}).get("closing_rate") if A["functional_currency"] != pres else 1.0
        cb = (rates.get(B["functional_currency"]) or {}).get("closing_rate") if B["functional_currency"] != pres else 1.0
        if ca and cb:
            expected_b = -a["local"] * ca / cb
            return ("fx",
                    f"Exchange rate: {B['code']} booked {abs(b['local']):,.2f} {B['functional_currency']}; "
                    f"{A['code']}'s {abs(a['local']):,.2f} {A['functional_currency']} is "
                    f"{abs(expected_b):,.2f} {B['functional_currency']} at the closing rate. "
                    f"Likely booked at the transaction-date rate; revalue at month end.", [])
    return ("mismatch", f"Amounts differ by {abs(diff):,.2f} {pres} and no single entry explains it. "
                        f"Check both ledgers' intercompany accounts.", [])


# --- with the database ----------------------------------------------------------------------

def connector_for(db: Session, src: models.DataSource):
    """The source's ledger connector. Uploaded-file ledgers read their files
    through this session, so files added in the same transaction are seen."""
    if src.kind == "ledger_file":
        from app.connectors.file_ledger import FileLedgerConnector
        return FileLedgerConnector(src, files=db.query(models.LedgerFile).filter_by(data_source_id=src.id).all())
    return get_connector(src)


def _rates(db: Session, group_id: int, month: str) -> Dict[str, dict]:
    return {r.currency: {"closing_rate": r.closing_rate, "average_rate": r.average_rate,
                         "historical_rate": r.historical_rate, "source": r.source}
            for r in db.query(models.FxRate).filter_by(group_id=group_id, month=month)}


def gather(db: Session, group: models.ConsolidationGroup, month: str) -> Tuple[List[dict], List[dict], Dict[str, dict]]:
    start, end = parse_month(month)
    ents = []
    for e in group.entities:
        row = {"id": e.id, "code": e.code, "name": e.name, "functional_currency": e.functional_currency,
               "method": e.method, "ownership_pct": e.ownership_pct, "tb": None, "gl": [], "error": None,
               "mappings": {m.source_account_id: {"group_account_id": m.group_account_id, "status": m.status,
                                                  "counterparty_entity_id": m.counterparty_entity_id}
                            for m in db.query(models.AccountMapping).filter_by(entity_id=e.id)}}
        if e.data_source_id and e.method == "full":
            try:
                conn = connector_for(db, db.get(models.DataSource, e.data_source_id))
                row["tb"] = [{"account_id": t["account_id"], "account_name": t["account_name"], "balance": t["balance"]}
                             for t in conn.ledger_trial_balance(start, end)]
                try:
                    row["gl"] = conn.ledger_gl_detail(start, end)
                except Exception:
                    row["gl"] = []  # GL detail only sharpens break reasons; the TB is what's required
            except Exception as exc:
                row["error"] = f"couldn't read the ledger: {exc}"
        ents.append(row)
    accounts = [{"id": a.id, "code": a.code, "name": a.name, "account_type": a.account_type,
                 "fx_method": a.fx_method, "is_intercompany": a.is_intercompany} for a in group.accounts]
    return ents, accounts, _rates(db, group.id, month)


def run(db: Session, group: models.ConsolidationGroup, month: str, user: Optional[models.User]) -> models.ConsolidationRun:
    parse_month(month)
    if (db.query(models.ConsolidationRun)
            .filter_by(group_id=group.id, month=month, status="approved").first()):
        raise ConsolidationError(f"{month} is approved. Reopen it before consolidating again.")
    ents, accounts, rates = gather(db, group, month)
    result = compute({"name": group.name, "presentation_currency": group.presentation_currency},
                     ents, accounts, rates, month)
    snapshot = json.dumps({"tb": {e["code"]: e["tb"] for e in ents}, "rates": rates,
                           "mappings": {e["code"]: e["mappings"] for e in ents}}, sort_keys=True, default=str)
    for old in db.query(models.ConsolidationRun).filter_by(group_id=group.id, month=month, status="draft"):
        old.status = "superseded"
    for old in db.query(models.ConsolidationRun).filter_by(group_id=group.id, month=month, status="blocked"):
        old.status = "superseded"
    r = models.ConsolidationRun(org_id=group.org_id, group_id=group.id, month=month,
                                status="blocked" if result["blockers"] else "draft", result_json=result,
                                snapshot_hash=hashlib.sha256(snapshot.encode()).hexdigest(),
                                run_by_user_id=user.id if user else None)
    db.add(r)
    db.flush()
    for el in result["eliminations"]:
        db.add(models.EliminationEntry(org_id=group.org_id, run_id=r.id, kind=el["kind"],
                                       description=el["description"], lines_json=el["lines"]))
    audit.append(db, group.org_id, "consolidation.run", user.id if user else None,
                 {"run_id": r.id, "group": group.name, "month": month, "snapshot_hash": r.snapshot_hash,
                  "status": r.status, "summary": result["summary"], "blockers": result["blockers"]})
    db.flush()
    return r


def consolidated_tb(run: models.ConsolidationRun, entries: List[models.EliminationEntry]) -> Dict[str, Any]:
    """The aggregate TB plus eliminations: `consolidated` counts approved
    entries only; `pro_forma` also counts the ones still proposed."""
    res = run.result_json
    rows = {r["code"]: {**r, "eliminations_approved": 0.0, "eliminations_proposed": 0.0} for r in res["aggregate_tb"]}
    for e in entries:
        if e.status == "rejected":
            continue
        for l in e.lines_json:
            r = rows.setdefault(l["code"], {"group_account_id": l["group_account_id"], "code": l["code"],
                                            "name": l["name"], "account_type": IC_DIFF["account_type"],
                                            "by_entity": {}, "aggregate": 0.0,
                                            "eliminations_approved": 0.0, "eliminations_proposed": 0.0})
            amt = (l["debit"] or 0) - (l["credit"] or 0)
            r["eliminations_approved" if e.status == "approved" else "eliminations_proposed"] += amt
    out = []
    for r in rows.values():
        r["eliminations_approved"] = _r(r["eliminations_approved"])
        r["eliminations_proposed"] = _r(r["eliminations_proposed"])
        r["consolidated"] = _r(r["aggregate"] + r["eliminations_approved"])
        r["pro_forma"] = _r(r["consolidated"] + r["eliminations_proposed"])
        out.append(r)
    out.sort(key=lambda r: (r["code"] in (CTA["code"], IC_DIFF["code"]), r["code"]))
    return {"rows": out, "out_of_balance": _r(sum(r["consolidated"] for r in out)),
            "pro_forma_out_of_balance": _r(sum(r["pro_forma"] for r in out))}


def drill(db: Session, run: models.ConsolidationRun, code: str) -> List[dict]:
    """GL lines behind one group account across every entity, translated at
    the month's average rate."""
    group = db.get(models.ConsolidationGroup, run.group_id)
    start, end = parse_month(run.month)
    rates = _rates(db, group.id, run.month)
    ga = next((a for a in group.accounts if a.code == code), None)
    if not ga:
        return []
    out = []
    for e in group.entities:
        if not e.data_source_id:
            continue
        srcs = {m.source_account_id: m.source_account_name for m in db.query(models.AccountMapping)
                .filter_by(entity_id=e.id, group_account_id=ga.id, status="approved")}
        if not srcs:
            continue
        rate, _ = _rate(e.functional_currency, "average", rates, group.presentation_currency)
        try:
            gl = connector_for(db, db.get(models.DataSource, e.data_source_id)).ledger_gl_detail(start, end)
        except Exception:
            continue
        for p in gl:
            if p["account_id"] in srcs:
                amt = _gl_amount(p, ga.account_type)
                out.append({"entity": e.code, "account": f"{p['account_id']} {srcs[p['account_id']]}",
                            "txn_date": p["txn_date"], "doc_number": p.get("doc_number"), "txn_id": p.get("txn_id"),
                            "counterparty": p.get("counterparty"), "memo": p.get("memo"), "local": _r(amt),
                            "currency": e.functional_currency,
                            "translated": _r(amt * rate) if rate else None})
    return sorted(out, key=lambda x: (x["txn_date"], x["entity"]))

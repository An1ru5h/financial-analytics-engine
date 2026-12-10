"""Your numbers, reproduced: the six headline figures per entity and month,
worked out from the GL and set beside what the company reported."""
from __future__ import annotations

from collections import defaultdict
from typing import Dict, List

from app.close.checks import r2
from app.sandbox.ingest import FIGURES

GROUP = "Group"


def compute(gl_lines: List[dict], months: List[str], entities: List[str]) -> Dict[str, Dict[str, dict]]:
    """entity -> month -> figure -> {"value", "txn_ids"}; includes a Group total."""
    sums = defaultdict(float)
    txns = defaultdict(set)
    for l in gl_lines:
        if l["month"] in months and l["section"]:
            sums[(l["entity"], l["month"], l["section"])] += l["amount"]
            txns[(l["entity"], l["month"], l["section"])].add(l["txn_id"])
    out: Dict[str, Dict[str, dict]] = {}
    for ent in entities:
        bank = sorted((l for l in gl_lines if l["entity"] == ent and l["account_type"] == "bank"),
                      key=lambda l: l["date"])
        out[ent] = {}
        for m in months:
            rev, cogs, opex = (sums[(ent, m, s)] for s in ("Revenue", "COGS", "Operating expenses"))
            t = {s: sorted(txns[(ent, m, s)]) for s in ("Revenue", "COGS", "Operating expenses")}
            cash_lines = [l for l in bank if l["month"] <= m]
            out[ent][m] = {
                "Revenue": {"value": r2(rev), "txn_ids": t["Revenue"]},
                "COGS": {"value": r2(cogs), "txn_ids": t["COGS"]},
                "Gross margin": {"value": r2(rev - cogs), "txn_ids": t["Revenue"] + t["COGS"]},
                "Operating expenses": {"value": r2(opex), "txn_ids": t["Operating expenses"]},
                "Net profit": {"value": r2(rev - cogs - opex),
                               "txn_ids": t["Revenue"] + t["COGS"] + t["Operating expenses"]},
                "Closing cash": {"value": r2(sum(l["amount"] for l in cash_lines)),
                                 "txn_ids": sorted({l["txn_id"] for l in cash_lines if l["month"] == m})},
            }
    if len(entities) > 1:
        out[GROUP] = {m: {f: {"value": r2(sum(out[e][m][f]["value"] for e in entities)), "txn_ids": []}
                          for f in FIGURES} for m in months}
    return out


def compare(computed: Dict[str, Dict[str, dict]], reported: dict, tolerance: float) -> List[dict]:
    rows = []
    entities = [e for e in computed if e != GROUP]
    for ent, by_month in computed.items():
        for m, figs in by_month.items():
            if ent == GROUP:
                rep = reported["group"].get(m)
                if rep is None:
                    parts = [reported["by_entity"].get(f"{e}||{m}") for e in entities]
                    rep = None if any(p is None for p in parts) else {
                        f: sum(p[f] for p in parts) for f in FIGURES if all(f in p for p in parts)}
            else:
                rep = reported["by_entity"].get(f"{ent}||{m}")
            for f in FIGURES:
                ours = figs[f]["value"]
                theirs = None if rep is None else rep.get(f)
                if theirs is None:
                    status, diff = "not_reported", None
                else:
                    diff = r2(theirs - ours)
                    status = "match" if abs(diff) <= tolerance else "mismatch"
                rows.append({"entity": ent, "month": m, "figure": f, "reported": None if theirs is None else r2(theirs),
                             "calculated": ours, "difference": diff, "status": status,
                             "txn_ids": figs[f]["txn_ids"], "explained_by": None})
    return rows

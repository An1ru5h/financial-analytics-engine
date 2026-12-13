"""Variance explanations for the sandbox.

Drivers are found by code. Each is labelled:
- Confirmed: read straight off the data (a counterparty's postings moved, or a
  rule flagged a transaction on this line).
- Likely: inferred (a note in the company context matches the postings, or the
  month's seasonality).

Which of these count as drivers depends on what the variance is compared with:
- Against budget, assumptions are part of the comparison, so Likely drivers are
  shown, tagged Likely.
- Against actuals only (this month vs the prior month), accountants work from
  what the ledger shows, so only Confirmed drivers count. Inferred items are
  listed separately under "Needs checking" and are never called drivers.

Wording is either written by code from the drivers and the context profile,
or by the AI from the same scrubbed facts, then checked: every $ amount must
be in the facts and every cited transaction must be one it was given.
Otherwise the code wording is used and the reason is kept.
"""
from __future__ import annotations

import hashlib
import json
import logging
from collections import defaultdict
from datetime import date
from typing import Callable, Dict, List, Optional

from app.close.checks import materiality_threshold, r2
from app.close.explain import _MONEY
from app.sandbox import context as ctx

logger = logging.getLogger("sidwell.sandbox.explain")

MAX_DRIVERS = 5


def _mon(month: str) -> str:
    y, m = map(int, month.split("-"))
    return date(y, m, 1).strftime("%b %Y")


def _money(x: float) -> str:
    return f"A${abs(x):,.0f}"


def variances(gl_lines: List[dict], budget: Optional[dict], months: List[str], entities: List[str],
              mat_abs: float, mat_pct: float) -> List[dict]:
    actual: Dict[tuple, float] = defaultdict(float)
    names: Dict[str, str] = {}
    sections: Dict[str, str] = {}
    for l in gl_lines:
        if l["section"] and l["month"] in months:
            actual[(l["entity"], l["month"], l["account_key"])] += l["amount"]
            names[l["account_key"]] = l["account_name"]
            sections[l["account_key"]] = l["section"]
    budgeted: Dict[tuple, float] = {}
    if budget:
        for k, v in budget["amounts"].items():
            e, a, m = k.split("||")
            budgeted[(e, a, m)] = v
            names.setdefault(a, budget["names"].get(a, a))
    keys = {(e, a) for (e, m, a) in actual} | {(e, a) for (e, a, m) in budgeted}
    out = []
    for ent, acct in sorted(keys):
        if ent not in entities or acct not in sections:
            continue
        for i, m in enumerate(months):
            a = actual.get((ent, m, acct), 0.0)
            b = budgeted.get((ent, acct, m)) if budget else None
            p = actual.get((ent, months[i - 1], acct), 0.0) if i > 0 else None
            if not a and not b and not p:
                continue
            vb = None if b is None else a - b
            vp = None if p is None else a - p
            tb = None if b is None else materiality_threshold(b, mat_abs, mat_pct / 100)
            tp = None if p is None else materiality_threshold(p, mat_abs, mat_pct / 100)
            mb = vb is not None and abs(vb) >= tb
            mp = vp is not None and abs(vp) >= tp
            sign = 1 if sections[acct] == "Revenue" else -1
            out.append({
                "key": f"{ent}|{m}|{acct}", "entity": ent, "month": m, "account_key": acct,
                "account": names.get(acct, acct), "section": sections[acct],
                "actual": r2(a), "budget": None if b is None else r2(b), "prior": None if p is None else r2(p),
                "prior_month": months[i - 1] if i > 0 else None,
                "var_budget": None if vb is None else r2(vb),
                "var_budget_pct": None if not b else round(vb / abs(b) * 100, 1),
                "var_prior": None if vp is None else r2(vp),
                "var_prior_pct": None if not p else round(vp / abs(p) * 100, 1),
                "threshold_budget": None if tb is None else r2(tb), "threshold_prior": None if tp is None else r2(tp),
                "material_budget": mb, "material_prior": mp, "material": mb or mp,
                "favourable": None if vb is None else (vb * sign >= 0),
            })
    return out


def _counterparty_drivers(v: dict, this: List[dict], prior: List[dict]) -> List[dict]:
    groups = defaultdict(lambda: {"this": 0.0, "prior": 0.0, "txn_ids": []})
    for l in this:
        g = groups[l["counterparty"] or l["memo"] or "Unlabelled"]
        g["this"] += l["amount"]
        g["txn_ids"].append(l["txn_id"])
    for l in prior:
        g = groups[l["counterparty"] or l["memo"] or "Unlabelled"]
        g["prior"] += l["amount"]
        g["txn_ids"].append(l["txn_id"])
    out = []
    for name, g in groups.items():
        change = g["this"] - g["prior"]
        if abs(change) < 0.5:
            continue
        n_lines = len(g["txn_ids"])
        if v["prior"] is not None:
            text = (f"{name}: {_money(g['this'])} in {_mon(v['month'])} vs {_money(g['prior'])} in "
                    f"{_mon(v['prior_month'])}")
            impact = change
            reason = (f"Confirmed from the ledger: {n_lines} posting{'s' if n_lines != 1 else ''} to {v['account']} "
                      f"for {name} total {_money(g['this'])} in {_mon(v['month'])} and {_money(g['prior'])} in "
                      f"{_mon(v['prior_month'])}; the impact is the difference.")
        else:
            text = f"{name}: {_money(g['this'])} posted in {_mon(v['month'])}"
            impact = g["this"]
            reason = (f"Confirmed from the ledger: {n_lines} posting{'s' if n_lines != 1 else ''} to {v['account']} "
                      f"for {name} total {_money(g['this'])} in {_mon(v['month'])}.")
        out.append({"kind": "counterparty", "status": "Confirmed", "label": text, "impact": r2(impact),
                    "reason": reason,
                    "txn_ids": sorted(set(g["txn_ids"]))[:40], "this": r2(g["this"]), "prior": r2(g["prior"])})
    out.sort(key=lambda d: -abs(d["impact"]))
    return out


def _context_drivers(v: dict, this: List[dict], prior: List[dict], notes: List[dict]) -> List[dict]:
    month_n = int(v["month"][5:])
    prior_n = int(v["prior_month"][5:]) if v["prior_month"] else None
    out = []
    used_notes = set()
    for n in notes:
        if n["question"] != "one_offs":
            continue  # only one-off notes describe specific transactions
        for when, rows, mnum, sign in (("this", this, month_n, 1), ("prior", prior, prior_n, -1)):
            if mnum is None or (n["months"] and mnum not in n["months"]):
                continue
            hits = [l for l in rows if len(ctx.tokens(f"{l['memo']}") & n["tokens"]) >= 2]
            if not hits or n["text"] in used_notes:
                continue
            used_notes.add(n["text"])
            total = sum(l["amount"] for l in hits)
            label = (f"Matches your note: \"{n['text']}\"" if when == "this" else
                     f"Last month included what your note describes: \"{n['text']}\"")
            out.append({"kind": "context", "status": "Likely", "label": label, "impact": r2(sign * total),
                        "reason": (f"Likely, not proven: {len(hits)} ledger line{'s' if len(hits) != 1 else ''} in "
                                   f"{_mon(v['month'] if when == 'this' else v['prior_month'])} share at least two "
                                   f"words with your one-off note. The ledger doesn't say why they happened."),
                        "txn_ids": sorted({l["txn_id"] for l in hits}), "note": n["text"]})
    seasonal = [n for n in notes if n["question"] == "seasonality"]
    season_months = set().union(*(n["months"] for n in seasonal)) if seasonal else set()
    if v["section"] in ("Revenue", "COGS") and month_n in season_months:
        words = ctx.tokens(f"{v['account']} {v['entity']}")
        for l in this:
            words |= ctx.tokens(l["memo"])
        best = max(seasonal, key=lambda n: len(words & n["tokens"]))
        if words & best["tokens"]:
            ref = v["var_prior"] if v["var_prior"] is not None else (v["var_budget"] or 0.0)
            top = sorted(this, key=lambda l: -abs(l["amount"]))[:10]
            out.append({"kind": "seasonality", "status": "Likely",
                        "label": f"Seasonal, per your note: \"{best['text']}\"", "impact": r2(ref),
                        "reason": (f"Likely, not proven: your seasonality note covers {_mon(v['month'])} and shares "
                                   f"words with this account. The impact shown is the whole movement, not a "
                                   f"measured seasonal part of it."),
                        "txn_ids": sorted({l["txn_id"] for l in top}), "note": best["text"]})
    return out


def _exception_drivers(v: dict, flags: List[dict]) -> List[dict]:
    out = []
    for f in flags:
        if f["entity"] != v["entity"] or f.get("account_key") != v["account_key"] \
                or f["rule_id"] not in ("duplicate_invoice", "cutoff_late_invoice"):
            continue
        impact = f["amount"] if f["rule_id"] == "duplicate_invoice" else -f["amount"]
        if f["month"] == v["month"]:
            label = f"Flagged by rule {f['letter']} ({f['rule']}): {f['title']}"
        elif v["prior_month"] and f["month"] == v["prior_month"]:
            label = f"Last month included a flag from rule {f['letter']} ({f['rule']}): {f['title']}"
            impact = -impact
        else:
            continue
        out.append({"kind": "exception", "status": "Confirmed", "label": label,
                    "impact": r2(impact), "txn_ids": f["txn_ids"], "flag_id": f["id"],
                    "reason": (f"Confirmed: rule {f['letter']} ({f['rule']}) flagged these transactions on this "
                               f"account. " + " ".join((f.get("why") or {}).get("checks", [])[:2]))})
    return out


COMPARISONS = {
    "budget": "Against budget: assumptions are part of the comparison, so inferred drivers are shown, tagged Likely",
    "actuals": "Against actuals only: drivers are Confirmed from the ledger; inferred items are listed to check, "
               "not counted as drivers",
}


def comparison(v: dict) -> str:
    """'budget' when the variance is material against budget, so assumptions come
    into the comparison; otherwise 'actuals' (it is material only against the
    prior month, or there is no budget)."""
    return "budget" if v.get("material_budget") else "actuals"


def _to_check(d: dict) -> dict:
    why = d["reason"].removeprefix("Likely, not proven: ")
    return {"kind": d["kind"], "status": "Needs checking", "label": d["label"], "txn_ids": d["txn_ids"],
            "note": d.get("note"),
            "reason": ("Needs checking, not counted as a driver because this compares actuals with actuals: "
                       + why)}


def explain_variance(v: dict, gl_lines: List[dict], flags: List[dict], notes: List[dict],
                     basis: Optional[str] = None) -> Dict[str, object]:
    """{'comparison', 'drivers', 'to_check'} for one variance."""
    basis = basis or comparison(v)
    this = [l for l in gl_lines if l["entity"] == v["entity"] and l["month"] == v["month"]
            and l["account_key"] == v["account_key"]]
    prior = [l for l in gl_lines if v["prior_month"] and l["entity"] == v["entity"]
             and l["month"] == v["prior_month"] and l["account_key"] == v["account_key"]]
    cps = _counterparty_drivers(v, this, prior)
    special = _exception_drivers(v, flags) + _context_drivers(v, this, prior, notes)
    to_check: List[dict] = []
    if basis == "actuals":
        to_check = [_to_check(d) for d in special if d["status"] != "Confirmed"]
        special = [d for d in special if d["status"] == "Confirmed"]
    picked = special[:3] + cps[:MAX_DRIVERS - min(len(special), 3)]
    picked.sort(key=lambda d: (d["status"] != "Confirmed", -abs(d["impact"])))
    return {"comparison": basis, "drivers": picked[:MAX_DRIVERS], "to_check": to_check}


def drivers(v: dict, gl_lines: List[dict], flags: List[dict], notes: List[dict],
            basis: str = "budget") -> List[dict]:
    """The drivers alone. The default keeps Likely drivers; pass basis='actuals'
    (or use explain_variance) for a comparison against actuals."""
    return explain_variance(v, gl_lines, flags, notes, basis)["drivers"]


def signature(ds: List[dict]) -> str:
    raw = json.dumps([[d["kind"], d["label"], round(d["impact"])] for d in ds], sort_keys=True)
    return hashlib.sha256(raw.encode()).hexdigest()[:16]


def code_wording(v: dict, ds: List[dict], profile: Dict[str, str], to_check: Optional[List[dict]] = None) -> str:
    parts = [f"{v['entity']} {v['account']} was {_money(v['actual'])} in {_mon(v['month'])}"]
    if v["var_budget"] is not None:
        pct = f" ({abs(v['var_budget_pct']):.1f}%)" if v["var_budget_pct"] is not None else ""
        parts.append(f"{_money(v['var_budget'])}{pct} {'above' if v['var_budget'] >= 0 else 'below'} budget")
    if v["var_prior"] is not None:
        parts.append(f"{_money(v['var_prior'])} {'up' if v['var_prior'] >= 0 else 'down'} on "
                     f"{_mon(v['prior_month'])}")
    text = parts[0] + (", " + " and ".join(parts[1:]) if len(parts) > 1 else "") + "."
    confirmed = [d for d in ds if d["status"] == "Confirmed"][:2]
    likely = [d for d in ds if d["status"] == "Likely"][:1]
    if confirmed:
        text += " Confirmed from the data: " + "; ".join(
            f"{d['label']} ({'+' if d['impact'] >= 0 else '-'}{_money(d['impact'])})" for d in confirmed) + "."
    if likely:
        lead = "Likely reason: last month included what you noted:" if likely[0]["label"].startswith("Last month") \
            else "Likely reason:"
        text += f" {lead} {likely[0]['note']}"
        if not text.endswith("."):
            text += "."
    if to_check:
        n = len(to_check)
        text += (f" {n} item{'s' if n != 1 else ''} to check: {'they match' if n != 1 else 'it matches'} your notes, "
                 f"but the ledger doesn't confirm {'them' if n != 1 else 'it'}, so "
                 f"{'they are' if n != 1 else 'it is'} not counted as {'drivers' if n != 1 else 'a driver'}.")
    owner = ctx.owner_for(profile, v["entity"])
    if owner:
        text += f" Budget owner: {owner}."
    return text


# --- AI wording -----------------------------------------------------------------------------

SYSTEM = (
    "You are a careful finance analyst explaining one variance to a financial controller. "
    "Use ONLY the facts provided. Never invent customers, suppliers, reasons or numbers. "
    "Write money as A$1,234. Only quote amounts that appear in the facts. "
    "Drivers marked Confirmed come straight from the data: state them plainly. "
    "Drivers marked Likely are inferences from the company's own context notes: say 'likely' when you use them. "
    "If no driver is marked Likely, explain the variance from the Confirmed drivers only and suggest no other cause. "
    "Use the company context to make the wording specific to this business. "
    "Describe each driver the way its description does: a flag from a rule is a flagged item, not a correction. "
    "Never write transaction ids in the explanation; list them only in cited_txn_ids. "
    "Reply with JSON only: {\"explanation\": \"<two or three sentences>\", \"cited_txn_ids\": [\"<txn_id>\", ...]}"
)


def ai_facts(v: dict, ds: List[dict], profile: Dict[str, str]) -> dict:
    """Exactly what the AI is given: scrubbed, aggregated, no raw rows."""
    return {
        "entity": v["entity"],
        "entity_description": ctx.entity_note(profile, v["entity"]),
        "business": profile.get("business") or None,
        "account": v["account"], "month": _mon(v["month"]),
        "actual": v["actual"], "budget": v["budget"], "variance_vs_budget": v["var_budget"],
        "variance_vs_budget_pct": v["var_budget_pct"],
        "prior_month": _mon(v["prior_month"]) if v["prior_month"] else None,
        "prior_month_actual": v["prior"], "variance_vs_prior_month": v["var_prior"],
        "drivers": [{"status": d["status"], "description": d["label"], "impact": d["impact"],
                     "txn_ids": d["txn_ids"][:12]} for d in ds],
        "budget_owner": ctx.owner_for(profile, v["entity"]),
    }


def facts_key(facts: dict) -> str:
    return hashlib.sha256(json.dumps(facts, sort_keys=True, default=str).encode()).hexdigest()


def _allowed(facts: dict) -> List[float]:
    vals = [facts["actual"], facts["budget"], facts["variance_vs_budget"], facts["prior_month_actual"],
            facts["variance_vs_prior_month"]]
    vals += [d["impact"] for d in facts["drivers"]]
    out = [abs(x) for x in vals if x is not None]
    for d in facts["drivers"]:  # amounts written inside a driver's description
        out += [abs(float(m.replace(",", ""))) for m in _MONEY.findall(d["description"])]
    return out


def checked(text: str, cited: List[str]) -> dict:
    """What validate() compared against the facts, for the reviewer."""
    return {"amounts": len(_MONEY.findall(text or "")), "txn_ids": len(cited or [])}


def validate(answer: dict, facts: dict) -> Optional[str]:
    text = answer.get("explanation")
    if not isinstance(text, str) or not text.strip():
        return "no explanation"
    known = {t for d in facts["drivers"] for t in d["txn_ids"]}
    cited = answer.get("cited_txn_ids")
    if not isinstance(cited, list) or not cited:
        return "cited no transactions"
    unknown = [c for c in cited if str(c) not in known]
    if unknown:
        return f"cited transactions it wasn't given: {unknown[:3]}"
    allowed = _allowed(facts)
    for m in _MONEY.findall(text):
        value = abs(float(m.replace(",", "")))
        if not any(abs(value - a) <= max(1.0, 0.01 * a) for a in allowed):
            return f"quoted ${value:,.2f}, which isn't in the facts"
    return None


LLM = Callable[[List[dict]], str]


def ai_wording(facts: dict, llm: LLM) -> dict:
    """{'text', 'cited_txn_ids'} from the model, or {'error'} if unusable."""
    try:
        raw = llm([{"role": "system", "content": SYSTEM},
                   {"role": "user", "content": "Facts:\n" + json.dumps(facts, default=str)}])
        answer = json.loads(raw)
    except Exception as e:  # network, quota, malformed JSON
        logger.warning("sandbox AI wording unavailable: %s", e)
        return {"error": "AI unavailable"}
    reason = validate(answer, facts)
    if reason:
        return {"error": reason}
    return {"text": answer["explanation"].strip(), "cited_txn_ids": [str(c) for c in answer["cited_txn_ids"]]}

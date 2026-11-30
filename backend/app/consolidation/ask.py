"""Ask Sidwell about a consolidation.

A consolidation question (intercompany, translation, goodwill, an entity code,
"consolidated" ...) is answered from the group's latest run, not from a
dataset. The model sees numbered facts built from the run -- balances, pair
differences and their reasons, rates -- and nothing else: no GL lines, no
account-level data beyond the group trial balance. That's the aggregate-only
boundary the in-region gateway is meant to carry.

When the model is off or fails, the answer is the facts that best match the
question, said plainly as such.
"""
from __future__ import annotations

import json
import logging
import re
from typing import Iterable, List, Optional, Set

from sqlalchemy.orm import Session

from app.db import models

logger = logging.getLogger("sidwell.consolidation.ask")

KEYWORDS = ("consolidat", "intercompany", "inter-company", "translation reserve", "cta", "fctr", "goodwill",
            "non-controlling", "minority interest", "elimination", "closing rate", "average rate", "exchange rate",
            "group trial balance", "consolidated tb", "translated")


def _m(n: float) -> str:
    return f"{n:,.2f}"


def is_consolidation_question(question: str, entity_codes: Iterable[str]) -> bool:
    q = question.lower()
    if any(k in q for k in KEYWORDS):
        return True
    return any(re.search(rf"\b{re.escape(c.lower())}\b", q) for c in entity_codes)


def build_facts(run: dict, allowed: Optional[Set[str]] = None) -> List[str]:
    """Numbered, self-contained statements about one run. `allowed` limits
    entity-level facts to those entity codes (entity-scoped users)."""
    cur, month = run["presentation_currency"], run["month"]
    ok = (lambda code: allowed is None or code in allowed)
    facts: List[str] = []
    if allowed is None:
        s = run["summary"]
        facts.append(f"Consolidation of {month} in {cur}: {s['entities']} entities, {s['ic_pairs']} intercompany "
                     f"pairs, {s['ic_breaks']} breaks totalling {_m(s['ic_break_total'])} {cur}, total translation "
                     f"reserve (CTA) {_m(s['cta_total'])} {cur}. Status: {run['status']}.")
        for r in run["consolidated_tb"]["rows"]:
            facts.append(f"Consolidated TB {month}, {r['code']} {r['name']}: {_m(r['consolidated'])} {cur} after "
                         f"approved eliminations ({_m(r['pro_forma'])} including proposed ones; before eliminations "
                         f"{_m(r['aggregate'])}). Debits positive, credits negative.")
    for t in run["translations"]:
        if not ok(t["code"]):
            continue
        rates = t.get("rates") or {}
        if t["currency"] != cur:
            facts.append(f"Rates for {t['currency']} in {month}: closing {rates.get('closing_rate')}, average "
                         f"{rates.get('average_rate')}, historical {rates.get('historical_rate')} ({cur} per 1 {t['currency']}).")
        by_code = {}
        for l in t["lines"]:
            by_code.setdefault((l["code"], l["name"]), [0.0, 0.0])
            by_code[(l["code"], l["name"])][0] += l["local"]
            by_code[(l["code"], l["name"])][1] += l["translated"]
        for (code, name), (local, tr) in sorted(by_code.items()):
            facts.append(f"{t['code']} {month}, {code} {name}: {_m(local)} {t['currency']} = {_m(tr)} {cur} translated.")
        facts.append(f"{t['code']} foreign currency translation reserve (CTA) for {month}: {_m(t['cta'])} {cur}.")
    for m in run["intercompany"]:
        if not (ok(m["entity_a"]) or ok(m["entity_b"])):
            continue
        status = "matched" if m["status"] == "matched" else f"a break ({m['cause']})"
        facts.append(f"Intercompany {m['pair']} {month}: {m['entity_a']} {_m(m['a_translated'])}, {m['entity_b']} "
                     f"{_m(m['b_translated'])}, difference {_m(m['difference'])} {cur}; {status}. {m['reason']}")
    for e in run["eliminations"]:
        codes = {l.get("entity_code") for l in e["lines"]} - {None}
        if allowed is None or codes & allowed:
            facts.append(f"Elimination entry ({e['status']}): {e['description']}")
    return [f"[{i}] {f}" for i, f in enumerate(facts, 1)]


SYSTEM = (
    "You are Sidwell, answering a finance controller's question about a group consolidation. "
    "Use ONLY the numbered facts. Give the figure asked for with its currency, then one short sentence of "
    "context. Cite the facts you used like [3]. If the facts don't contain the answer, say so plainly; "
    "never estimate or invent a number."
)


def _retrieve(question: str, facts: List[str], k: int = 5) -> List[str]:
    words = {w for w in re.findall(r"[a-z0-9]+", question.lower()) if len(w) > 2}
    scored = sorted(((len(words & set(re.findall(r"[a-z0-9]+", f.lower()))), i, f) for i, f in enumerate(facts)),
                    key=lambda x: (-x[0], x[1]))
    return [f for s, _, f in scored[:k] if s > 0]


def answer(question: str, run: dict, allowed: Optional[Set[str]] = None, llm_call=None) -> dict:
    facts = build_facts(run, allowed)
    text, used_ai = None, False
    if llm_call is not None:
        try:
            text = llm_call(SYSTEM, f"Facts:\n" + "\n".join(facts) + f"\n\nQuestion: {question}")
            used_ai = bool(text)
        except Exception as exc:  # the model being off or failing falls back to the facts
            logger.warning("Consolidation answer fell back to facts: %s", exc)
    if not text:
        hits = _retrieve(question, facts)
        text = ("The AI model isn't available, so here are the consolidation figures that match your question:\n\n"
                + "\n".join(f"- {h}" for h in hits)) if hits else \
            "I couldn't find that in the consolidation. Try naming the entity code, account or intercompany pair."
    return {
        "text": text, "data": {}, "plan": None,
        "evidence": f"Answered from consolidation run {run['id']} ({run['month']}, {run['status']}) using "
                    f"{len(facts)} aggregate facts{'' if used_ai else ', without the AI model'}.",
        "audit_metadata": {"execution_mode": "Consolidation run", "run_id": run["id"], "facts": len(facts),
                           "used_ai": used_ai},
    }


def default_llm_call(system: str, user: str) -> str:
    from app.core import llm
    resp = llm.client.chat.completions.create(model=llm.EXPLAINER_MODEL, temperature=0,
                                              messages=[{"role": "system", "content": system},
                                                        {"role": "user", "content": user}])
    return resp.choices[0].message.content


def try_answer(db: Session, user: models.User, question: str, llm_call=None) -> Optional[dict]:
    """The answer when this is a consolidation question and the org has a run; otherwise None."""
    from app.api.consolidation import _run_json
    from app.consolidation.access import allowed_codes

    codes = {e.code for g in db.query(models.ConsolidationGroup).filter_by(org_id=user.org_id) for e in g.entities}
    if not codes or not is_consolidation_question(question, codes):
        return None
    run = (db.query(models.ConsolidationRun).filter(models.ConsolidationRun.org_id == user.org_id,
                                                    models.ConsolidationRun.status != "superseded")
           .order_by(models.ConsolidationRun.id.desc()).first())
    if not run:
        return None
    from app.core import llm
    call = llm_call or (default_llm_call if llm.is_configured() else None)
    return answer(question, _run_json(db, run) | {"month": run.month}, allowed_codes(db, user), call)

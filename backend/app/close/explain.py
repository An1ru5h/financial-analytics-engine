"""Variance explanations: the facts come from code, the wording from the AI,
and the wording is checked against the facts before it's kept.

1. driver_facts() groups the account's GL postings by counterparty for this
   month and the prior month and ranks what changed. Pure code.
2. ai_explanation() asks the model for one or two sentences plus the
   transaction ids it relied on, as JSON.
3. validate() rejects any answer that cites a transaction it wasn't given,
   quotes a $ amount or % that isn't in the facts, or cites nothing.
4. If the model is unavailable or its answer fails validation, the line gets
   code_explanation(): a plain sentence built from the same facts, marked as
   written by code.
"""
from __future__ import annotations

import json
import logging
import re
from collections import defaultdict
from typing import Callable, Dict, List, Optional

from app.close.checks import r2

logger = logging.getLogger("sidwell.close.explain")

NATURES = ("one-off", "recurring", "timing", "unclear")
MAX_POSTINGS = 12

LLM = Callable[[List[dict]], str]


def _label(p: dict) -> str:
    return p.get("counterparty") or p.get("memo") or p.get("txn_type") or "Unlabelled"


def driver_facts(line: dict, gl_month: List[dict], gl_prior: List[dict]) -> dict:
    aid = line["account_id"]
    this_month = [p for p in gl_month if p["account_id"] == aid]
    last_month = [p for p in gl_prior if p["account_id"] == aid]

    groups: Dict[str, dict] = defaultdict(lambda: {"this_month": 0.0, "prior_month": 0.0, "postings": 0, "txn_ids": []})
    for p in this_month:
        g = groups[_label(p)]
        g["this_month"] += p["amount"] or 0.0
        g["postings"] += 1
        if p.get("txn_id"):
            g["txn_ids"].append(p["txn_id"])
    for p in last_month:
        groups[_label(p)]["prior_month"] += p["amount"] or 0.0

    drivers = [
        {"counterparty": k, "this_month": r2(v["this_month"]), "prior_month": r2(v["prior_month"]),
         "change": r2(v["this_month"] - v["prior_month"]), "postings": v["postings"], "txn_ids": v["txn_ids"]}
        for k, v in groups.items()
    ]
    drivers.sort(key=lambda d: -abs(d["change"]))
    top = sorted(this_month, key=lambda p: -abs(p["amount"] or 0.0))[:MAX_POSTINGS]
    return {
        "account": line["account_name"],
        "section": line["section"],
        "actual": line["actual"],
        "budget": line["budget"],
        "prior_month": line["prior"],
        "variance_vs_budget": line["variance"],
        "variance_pct": None if line["variance_pct"] is None else round(line["variance_pct"] * 100, 1),
        "drivers": drivers[:6],
        "postings": [
            {"txn_id": p.get("txn_id"), "date": p["txn_date"], "type": p.get("txn_type"),
             "counterparty": p.get("counterparty"), "memo": p.get("memo"), "amount": r2(p["amount"] or 0.0)}
            for p in top
        ],
        "postings_total": len(this_month),
    }


def code_explanation(facts: dict) -> dict:
    movers = [d for d in facts["drivers"] if d["change"]][:2]
    if not facts["postings"] and facts["actual"] == 0:
        text = f"No postings this month against a budget of ${abs(facts['budget']):,.2f}."
        cited: List[str] = []
    elif movers:
        parts = [
            f"{d['counterparty']} (${abs(d['this_month']):,.2f} this month vs ${abs(d['prior_month']):,.2f} last month)"
            for d in movers
        ]
        text = "Mainly " + " and ".join(parts) + "."
        cited = [t for d in movers for t in d["txn_ids"]][:6]
    else:
        text = f"{facts['postings_total']} postings this month, in line with last month."
        cited = [p["txn_id"] for p in facts["postings"][:3] if p["txn_id"]]
    return {"explanation": text, "nature": "unclear", "cited_txn_ids": cited, "explained_by": "code"}


_SYSTEM = (
    "You are a careful FP&A analyst explaining one P&L variance to a CFO. "
    "Use ONLY the facts provided. Never invent customers, vendors, reasons or numbers. "
    "Write money as $1,234.56 and percentages as 12.3%. Only quote amounts and percentages that "
    "appear in the facts. Say what drove the difference (which counterparties or transactions), "
    "not generic causes. If the facts don't show a reason, say what moved and that the reason "
    "needs the budget owner. Reply with JSON only: "
    '{"explanation": "<one or two sentences>", '
    '"nature": "one-off" | "recurring" | "timing" | "unclear", '
    '"cited_txn_ids": ["<txn_id>", ...]}'
)


_MONEY = re.compile(r"\$\s?(-?[\d,]+(?:\.\d+)?)")
_PCT = re.compile(r"(-?\d+(?:\.\d+)?)\s?%")


def _allowed_amounts(facts: dict) -> List[float]:
    vals = [facts["actual"], facts["budget"], facts["prior_month"], facts["variance_vs_budget"]]
    for d in facts["drivers"]:
        vals += [d["this_month"], d["prior_month"], d["change"]]
    vals += [p["amount"] for p in facts["postings"]]
    return [abs(v) for v in vals if v is not None]


def validate(answer: dict, facts: dict) -> Optional[str]:
    """None when the answer is usable, else the reason it was rejected."""
    text = answer.get("explanation")
    if not isinstance(text, str) or not text.strip():
        return "no explanation"
    if answer.get("nature") not in NATURES:
        return f"unknown nature {answer.get('nature')!r}"
    known_ids = {p["txn_id"] for p in facts["postings"] if p["txn_id"]} | {
        t for d in facts["drivers"] for t in d["txn_ids"]}
    cited = answer.get("cited_txn_ids")
    if not isinstance(cited, list) or not cited:
        return "cited no transactions"
    unknown = [c for c in cited if str(c) not in known_ids]
    if unknown:
        return f"cited transactions it wasn't given: {unknown}"
    allowed = _allowed_amounts(facts)
    for m in _MONEY.findall(text):
        value = abs(float(m.replace(",", "")))
        if not any(abs(value - a) <= max(1.0, 0.01 * a) for a in allowed):
            return f"quoted ${value:,.2f}, which isn't in the facts"
    if _PCT.findall(text):
        pct = facts["variance_pct"]
        for m in _PCT.findall(text):
            if pct is None or abs(abs(float(m)) - abs(pct)) > 0.6:
                return f"quoted {m}%, which isn't in the facts"
    return None


def default_llm(messages: List[dict]) -> str:
    from app.core import llm

    res = llm.client.chat.completions.create(
        model=llm.EXPLAINER_MODEL,
        messages=messages,
        response_format={"type": "json_object"},
        temperature=0.1,
    )
    return res.choices[0].message.content


def ai_explanation(facts: dict, llm: Optional[LLM] = None) -> dict:
    """The model's explanation if it passes validate(), else code_explanation()
    with the rejection reason recorded."""
    llm = llm or default_llm
    messages = [
        {"role": "system", "content": _SYSTEM},
        {"role": "user", "content": "Facts:\n" + json.dumps({k: v for k, v in facts.items()}, default=str)},
    ]
    try:
        raw = llm(messages)
        answer = json.loads(raw)
    except Exception as e:  # network, quota, malformed JSON
        logger.warning("variance explanation unavailable for %s: %s", facts["account"], e)
        result = code_explanation(facts)
        result["rejected_reason"] = "AI unavailable"
        return result
    reason = validate(answer, facts)
    if reason:
        logger.info("rejected AI explanation for %s: %s", facts["account"], reason)
        result = code_explanation(facts)
        result["rejected_reason"] = reason
        return result
    return {
        "explanation": answer["explanation"].strip(),
        "nature": answer["nature"],
        "cited_txn_ids": [str(c) for c in answer["cited_txn_ids"]],
        "explained_by": "ai",
    }

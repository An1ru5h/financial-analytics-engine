"""Draft a journal entry from a plain-English instruction.

This is a drafting skill, not a posting one: it turns "accrue $12k of software
expense for November" into balanced debit/credit lines the user can review.
Posting stays with app/api/journal_entries.py, which re-validates balance and
runs the write through the normal audit path — nothing here touches the ledger.

The account names come back as the model's best guess against the org's chart
of accounts (passed in when available). A draft is always shown to the user
before anything is posted, so a wrong guess is a correction, not an error.
"""
from __future__ import annotations

import json
import logging
import re
import uuid
from datetime import date, datetime
from typing import List, Optional

from sqlalchemy.orm import Session

from app.db import models

logger = logging.getLogger("sidwell.je_draft")

# "Draft a JE", "post an accrual", "book a journal entry" — the verb matters as
# much as the noun, otherwise "what journal entries did we post?" (a lookup)
# would be caught here instead of going to the SQL engine.
_VERBS = ("draft", "create", "make", "prepare", "write", "book", "post", "record", "accrue", "reverse")
_NOUNS = ("journal entry", "journal-entry", " je ", "accrual", "adjusting entry", "double entry")

_BALANCE_EPSILON = 0.005


def is_je_request(question: str) -> bool:
    q = f" {question.lower().strip()} "
    if not any(n in q for n in _NOUNS):
        return False
    # A question word means they're asking about entries, not asking for one.
    if re.match(r"^\s*(what|which|how many|list|show|find|when|who|why)\b", q.strip()):
        return False
    return any(v in q for v in _VERBS)


SYSTEM = """You are a staff accountant drafting a journal entry for review.

Return ONLY a JSON object:
{
  "memo": "<short description of the entry>",
  "entry_date": "<YYYY-MM-DD>",
  "lines": [
    {"account": "<account name>", "debit": <number>, "credit": 0, "reason": "<why this line>"},
    {"account": "<account name>", "debit": 0, "credit": <number>, "reason": "<why this line>"}
  ],
  "assumptions": ["<anything you had to assume>"],
  "confidence": "high" | "medium" | "low"
}

Rules:
- Debits MUST equal credits. Check your arithmetic before answering.
- Every line has exactly one of debit or credit greater than zero; the other is 0.
- Use account names from the provided chart of accounts when one fits. If none
  fits, use the standard name and note it in assumptions.
- If the instruction lacks an amount or a date, still draft the entry using a
  clearly-flagged placeholder and say so in assumptions. Never invent a figure
  and present it as known.
- Accruals debit the expense and credit the accrual/liability account.
- Set confidence to "low" when you had to guess the accounts or the amount."""


def _coerce(raw: str) -> dict:
    """Parse the model's reply, tolerating a ```json fence."""
    text = (raw or "").strip()
    fence = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.S)
    if fence:
        text = fence.group(1)
    else:
        brace = re.search(r"\{.*\}", text, re.S)
        if brace:
            text = brace.group(0)
    return json.loads(text)


def _chart_of_accounts(db: Session, org_id: int, limit: int = 120) -> List[str]:
    """Distinct account names the org actually uses, for grounding the draft."""
    try:
        rows = (
            db.query(models.Field.name)
            .join(models.Dataset, models.Field.dataset_id == models.Dataset.id)
            .filter(models.Field.semantic_role == "account")
            .limit(limit)
            .all()
        )
        return sorted({r[0] for r in rows if r[0]})
    except Exception:
        logger.debug("Chart of accounts lookup failed; drafting without it", exc_info=True)
        return []


def draft(question: str, accounts: List[str], llm_call) -> dict:
    """Turn the instruction into a reviewed-but-unposted journal entry."""
    coa = ("Chart of accounts in use:\n" + "\n".join(f"- {a}" for a in accounts)
           if accounts else "No chart of accounts available — use standard account names.")
    raw = llm_call(SYSTEM, f"{coa}\n\nToday is {date.today().isoformat()}.\n\nInstruction: {question}")
    parsed = _coerce(raw)

    lines = []
    for ln in parsed.get("lines") or []:
        debit = float(ln.get("debit") or 0)
        credit = float(ln.get("credit") or 0)
        lines.append({
            "account": str(ln.get("account") or "Unspecified"),
            "debit": round(debit, 2),
            "credit": round(credit, 2),
            "reason": str(ln.get("reason") or ""),
        })

    total_debit = round(sum(l["debit"] for l in lines), 2)
    total_credit = round(sum(l["credit"] for l in lines), 2)
    balanced = abs(total_debit - total_credit) <= _BALANCE_EPSILON

    return {
        "draft_id": f"JE-{uuid.uuid4().hex[:8].upper()}",
        "memo": str(parsed.get("memo") or "Journal entry"),
        "entry_date": str(parsed.get("entry_date") or date.today().isoformat()),
        "lines": lines,
        "total_debit": total_debit,
        "total_credit": total_credit,
        "balanced": balanced,
        "assumptions": [str(a) for a in (parsed.get("assumptions") or [])],
        "confidence": str(parsed.get("confidence") or "medium"),
    }


def _narrate(je: dict) -> str:
    """The chat text that accompanies the structured draft."""
    head = f"Here's a draft journal entry for **{je['memo']}**, dated {je['entry_date']}."
    if not je["balanced"]:
        head += (
            f"\n\n⚠️ **This draft does not balance** — debits ${je['total_debit']:,.2f} "
            f"vs credits ${je['total_credit']:,.2f}. Review before posting."
        )
    body = [head, ""]
    for ln in je["lines"]:
        side = f"Dr ${ln['debit']:,.2f}" if ln["debit"] else f"Cr ${ln['credit']:,.2f}"
        body.append(f"- **{ln['account']}** — {side}" + (f" _{ln['reason']}_" if ln["reason"] else ""))
    if je["assumptions"]:
        body += ["", "**Assumptions:**"] + [f"- {a}" for a in je["assumptions"]]
    body += ["", "_Nothing has been posted. Review the lines above, then post it from the Journal Entries screen._"]
    return "\n".join(body)


def _default_llm_call(system: str, user: str) -> str:
    from app.core import llm
    resp = llm.client.chat.completions.create(
        model=llm.EXPLAINER_MODEL, temperature=0,
        messages=[{"role": "system", "content": system}, {"role": "user", "content": user}],
    )
    return resp.choices[0].message.content


def try_answer(db: Session, user: models.User, question: str, llm_call=None) -> Optional[dict]:
    """Return a drafted entry if this asks for one, else None."""
    if not is_je_request(question):
        return None

    from app.core import llm as llm_module
    call = llm_call or (_default_llm_call if llm_module.is_configured() else None)
    if call is None:
        return {
            "text": "Drafting a journal entry needs the AI model, and it isn't available here.",
            "data": {}, "plan": {"analysis": "journal_entry_draft"},
            "evidence": "No AI model configured; nothing was drafted.",
        }

    try:
        je = draft(question, _chart_of_accounts(db, user.org_id), call)
    except Exception:
        logger.exception("Journal entry drafting failed for org_id=%s", user.org_id)
        return None

    return {
        "text": _narrate(je),
        "data": {"journal_entry": je},
        "plan": {"analysis": "journal_entry_draft"},
        "evidence": (
            f"Drafted {len(je['lines'])} lines totalling ${je['total_debit']:,.2f}. "
            f"{'Balanced.' if je['balanced'] else 'NOT balanced — review required.'} "
            "Nothing was posted to the ledger."
        ),
        "audit_metadata": {
            "execution_mode": "Journal entry draft (not posted)",
            "trace_id": je["draft_id"],
            "timestamp": datetime.utcnow().isoformat() + "Z",
            "balanced": je["balanced"],
            "confidence": je["confidence"],
        },
    }

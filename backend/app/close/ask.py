"""Answer Ask Sidwell questions about month-end close periods.

A close question (exceptions, variances, bank rec, approval status, specific
month) is answered from the org's latest CloseRun, not from a dataset. The
model sees structured facts derived from the run's results_json — exception
count, variance lines, bank rec summary, status — and nothing else.

When the LLM is off, the most keyword-relevant facts are returned as plain
text so the user still gets an answer.
"""
from __future__ import annotations

import logging
import re
from typing import Iterable, List, Optional

from sqlalchemy.orm import Session

from app.db import models

logger = logging.getLogger("sidwell.close.ask")

KEYWORDS = (
    "close", "closing", "month-end", "monthend", "exception", "variance",
    "reconcil", "bank rec", "tie-out", "tie out", "approval", "approve",
    "approved", "pending", "open item", "reopen", "unposted", "missing",
    "accrual",
)


def is_close_question(question: str) -> bool:
    q = question.lower()
    return any(k in q for k in KEYWORDS)


def _fmt(n) -> str:
    if n is None:
        return "N/A"
    try:
        return f"{float(n):,.2f}"
    except (TypeError, ValueError):
        return str(n)


def build_facts(period: models.ClosePeriod, run: models.CloseRun,
                exceptions: List[models.CloseException]) -> List[str]:
    """Numbered self-contained statements about one close run."""
    facts: List[str] = []

    facts.append(
        f"Month-end close for {period.month}: status is '{period.status}'. "
        f"{'Approved by ' + str(period.approved_by) + '.' if period.approved_at else 'Not yet approved.'}"
    )

    # Summary from results_json
    res = run.results_json or {}
    summary = res.get("summary") or {}
    if summary:
        facts.append(
            f"Close run summary for {period.month}: "
            f"{summary.get('total_lines', 'unknown')} P&L lines checked, "
            f"{summary.get('variance_count', 0)} variances, "
            f"{summary.get('bank_rec_status', 'unknown')} bank reconciliation."
        )

    # Tie-out checks
    checks = res.get("checks") or []
    for c in checks:
        status = c.get("status", "unknown")
        name = c.get("name", "check")
        detail = c.get("detail", "")
        facts.append(f"Tie-out check '{name}': {status}. {detail}".strip())

    # Variance lines
    variances = res.get("variances") or []
    for v in variances[:10]:
        pct = f" ({v['variance_pct']:+.1f}%)" if v.get("variance_pct") is not None else ""
        facts.append(
            f"Variance — {v.get('account_name', 'account')}: "
            f"actual ${_fmt(v.get('actual'))} vs budget ${_fmt(v.get('budget'))}, "
            f"difference ${_fmt(v.get('variance'))}{pct}. "
            f"Nature: {v.get('nature', 'unclear')}. {v.get('explanation', '')}".strip()
        )

    # Bank reconciliation
    bank = res.get("bank_rec") or {}
    if bank:
        facts.append(
            f"Bank reconciliation for {period.month}: "
            f"book balance ${_fmt(bank.get('book_balance'))}, "
            f"statement balance ${_fmt(bank.get('statement_balance'))}, "
            f"difference ${_fmt(bank.get('difference'))}. "
            f"Status: {bank.get('status', 'unknown')}."
        )

    # Exceptions
    open_exc = [e for e in exceptions if e.status not in ("resolved", "waived")]
    resolved_exc = [e for e in exceptions if e.status in ("resolved", "waived")]
    facts.append(
        f"Exceptions for {period.month}: {len(open_exc)} open, "
        f"{len(resolved_exc)} resolved/waived, {len(exceptions)} total."
    )
    for e in open_exc[:8]:
        facts.append(
            f"Open exception '{e.key}': {e.description or 'no description'}. "
            f"Amount: ${_fmt(e.amount)}. Status: {e.status}."
        )

    return [f"[{i}] {f}" for i, f in enumerate(facts, 1)]


SYSTEM = (
    "You are Sidwell, answering a finance controller's question about their month-end close. "
    "Use ONLY the numbered facts provided. Give the specific figure or status asked for, then "
    "one short sentence of context. Cite the facts you used like [3]. "
    "If the facts don't contain the answer, say so plainly; never estimate or invent numbers."
)


def _retrieve(question: str, facts: List[str], k: int = 6) -> List[str]:
    words = {w for w in re.findall(r"[a-z0-9]+", question.lower()) if len(w) > 2}
    scored = sorted(
        ((len(words & set(re.findall(r"[a-z0-9]+", f.lower()))), i, f)
         for i, f in enumerate(facts)),
        key=lambda x: (-x[0], x[1]),
    )
    return [f for s, _, f in scored[:k] if s > 0]


def answer(question: str, period: models.ClosePeriod, run: models.CloseRun,
           exceptions: List[models.CloseException], llm_call=None) -> dict:
    facts = build_facts(period, run, exceptions)
    text, used_ai = None, False
    if llm_call is not None:
        try:
            text = llm_call(SYSTEM, "Facts:\n" + "\n".join(facts) + f"\n\nQuestion: {question}")
            used_ai = bool(text)
        except Exception as exc:
            logger.warning("Close answer fell back to facts: %s", exc)
    if not text:
        hits = _retrieve(question, facts)
        text = (
            "The AI model isn't available, so here are the close figures that match your question:\n\n"
            + "\n".join(f"- {h}" for h in hits)
        ) if hits else (
            "I couldn't find that in the close data. "
            "Try asking about exceptions, variances, bank rec, or approval status."
        )
    return {
        "text": text,
        "data": {},
        "plan": {"analysis": "close_context"},
        "evidence": (
            f"Answered from close run for {period.month} (status: {period.status}) "
            f"using {len(facts)} facts{'' if used_ai else ', without the AI model'}."
        ),
        "audit_metadata": {
            "execution_mode": "Close context",
            "period_month": period.month,
            "run_id": run.id,
            "facts": len(facts),
            "used_ai": used_ai,
        },
    }


def _default_llm_call(system: str, user: str) -> str:
    from app.core import llm
    resp = llm.client.chat.completions.create(
        model=llm.EXPLAINER_MODEL, temperature=0,
        messages=[{"role": "system", "content": system}, {"role": "user", "content": user}],
    )
    return resp.choices[0].message.content


def try_answer(db: Session, user: models.User, question: str, llm_call=None) -> Optional[dict]:
    """Return an answer if this is a close question and the org has a run; else None."""
    if not is_close_question(question):
        return None

    # Most recent non-superseded close period with a run
    period = (
        db.query(models.ClosePeriod)
        .filter(models.ClosePeriod.org_id == user.org_id)
        .order_by(models.ClosePeriod.month.desc())
        .first()
    )
    if not period:
        return None

    run = (
        db.query(models.CloseRun)
        .filter(models.CloseRun.period_id == period.id)
        .order_by(models.CloseRun.id.desc())
        .first()
    )
    if not run:
        return None

    exceptions = (
        db.query(models.CloseException)
        .filter(models.CloseException.run_id == run.id)
        .order_by(models.CloseException.id)
        .all()
    )

    from app.core import llm as llm_module
    call = llm_call or (_default_llm_call if llm_module.is_configured() else None)
    return answer(question, period, run, exceptions, call)

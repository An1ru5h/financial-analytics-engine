"""Recognise "write this up as a document" and label the answer as one.

A report request isn't a different question — "generate a document for my GL"
wants the same GL analysis any other phrasing would get. What changes is the
packaging: the user expects something they can hand to someone else.

So this module doesn't run its own analysis. The orchestrator answers the
question normally, and `decorate()` attaches a report spec (title, period,
sections) to the result. The frontend reads that spec to render a prominent
download card and to build a document that includes the data tables, not just
the narrative.
"""
from __future__ import annotations

import difflib
import re
from datetime import datetime
from typing import Optional

# "document", "report", "memo" etc. only count alongside a produce-it verb —
# otherwise "what does the audit report say?" (a RAG lookup) lands here.
_VERBS = ("generate", "create", "produce", "prepare", "draft", "write", "build",
          "put together", "give me", "make me", "export", "download")
_NOUNS = ("document", "report", "memo", "write-up", "writeup", "board pack",
          "board paper", "summary pack", "briefing", "brief", "deck", "pdf")

_KIND_BY_KEYWORD = (
    ("board", "Board Paper"),
    ("audit", "Audit Summary"),
    ("close", "Close Report"),
    ("consolidat", "Consolidation Report"),
    ("variance", "Variance Report"),
    ("budget", "Budget Report"),
    ("gl", "General Ledger Report"),
    ("general ledger", "General Ledger Report"),
    ("revenue", "Revenue Report"),
    ("expense", "Expense Report"),
    ("opex", "Operating Expense Report"),
)


# Single words worth matching through a typo. Multi-word nouns ("board pack")
# are left to the exact check — a close match on a phrase is too loose.
_FUZZY_NOUNS = ("document", "report", "memo", "briefing", "summary")


def _mentions_a_document(q: str) -> bool:
    if any(n in q for n in _NOUNS):
        return True
    # "dcoument", "repot" — a controller typing fast still wants a document.
    words = re.findall(r"[a-z]{4,}", q)
    return any(difflib.get_close_matches(w, _FUZZY_NOUNS, n=1, cutoff=0.8) for w in words)


def is_report_request(question: str) -> bool:
    q = f" {question.lower().strip()} "
    if not _mentions_a_document(q):
        return False
    return any(v in q for v in _VERBS)


def _kind(question: str) -> str:
    q = question.lower()
    for keyword, label in _KIND_BY_KEYWORD:
        if keyword in q:
            return label
    return "Financial Report"


def _title(question: str, kind: str, dataset_label: Optional[str]) -> str:
    # A period the user named ("for November", "Q3 2026") belongs in the title;
    # without one the document is titled by its subject alone, because dating it
    # "today" would misrepresent what the figures actually cover.
    period = None
    m = re.search(
        r"\b(?:for|in|during)\s+((?:q[1-4]\s*)?(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*"
        r"(?:\s+\d{4})?|q[1-4](?:\s+\d{4})?|fy\s*\d{2,4}|\d{4})\b",
        question, re.I,
    )
    if m:
        period = m.group(1).strip().title()
    base = f"{kind}"
    if period:
        base += f" — {period}"
    elif dataset_label:
        base += f" — {dataset_label}"
    return base


def decorate(result: dict, question: str, dataset_label: Optional[str] = None,
             org_name: Optional[str] = None) -> dict:
    """Attach a report spec to an answer the user asked to have written up.

    Returns the same dict (mutated) so callers can use it inline.
    """
    kind = _kind(question)
    data = result.setdefault("data", {})
    data["report"] = {
        "title": _title(question, kind, dataset_label),
        "kind": kind,
        "requested_as": question,
        "dataset_label": dataset_label,
        "org_name": org_name,
        "generated_at": datetime.utcnow().isoformat() + "Z",
    }

    note = (
        f"\n\n---\n\n**{data['report']['title']}** is ready — "
        "use the download button below to save it as a document you can share."
    )
    if not (result.get("text") or "").rstrip().endswith(note.strip()):
        result["text"] = (result.get("text") or "") + note

    return result

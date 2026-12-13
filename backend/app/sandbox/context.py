"""The company context profile: seven short answers that every explanation
draws on. Matching a note to transactions is plain word overlap, so the link
between a note and a driver is always shown as "Likely" (or, against actuals,
"Needs checking"), never "Confirmed"."""
from __future__ import annotations

import re
from typing import Dict, List, Optional, Tuple

QUESTIONS = [
    {"id": "business", "label": "What does the company do?",
     "placeholder": "e.g. We design and sell outdoor gear across Australia."},
    {"id": "entities", "label": "Which entities are in the group, and what does each do?",
     "placeholder": "e.g. Wholesale sells to retailers; Retail runs three stores and an online shop."},
    {"id": "revenue_lines", "label": "What are your main revenue lines?",
     "placeholder": "e.g. Wholesale orders, store sales, online sales."},
    {"id": "seasonality", "label": "How seasonal is the business?",
     "placeholder": "e.g. December is our peak month in stores."},
    {"id": "one_offs", "label": "Anything one-off or unusual this quarter?",
     "placeholder": "e.g. A Black Friday campaign in November; a large hotel order in December."},
    {"id": "owners", "label": "Who owns each budget?",
     "placeholder": "e.g. Retail: Retail Operations Manager."},
    {"id": "materiality", "label": "What size of difference matters to you?",
     "placeholder": "e.g. Anything over A$5,000 or 10% of budget."},
]
NOTE_QUESTIONS = ("seasonality", "one_offs", "revenue_lines", "entities")

MONTH_NAMES = {"january": 1, "february": 2, "march": 3, "april": 4, "may": 5, "june": 6, "july": 7,
               "august": 8, "september": 9, "october": 10, "november": 11, "december": 12}
STOP = {"the", "and", "for", "our", "with", "from", "this", "that", "about", "after", "before", "into", "each",
        "was", "were", "are", "has", "have", "had", "set", "its", "also", "than", "over", "ahead", "month",
        "sales", "budget", "cost", "costs", "large", "plus", "runs", "group", "company", "because", "assumes",
        "about", "approved", "one", "off", "one-off", "anything", "of", "in", "on", "a", "an", "to", "we", "it",
        "is", "up", "per", "around", "extra", "services", "service", "line", "lines"}


def blank() -> Dict[str, str]:
    return {q["id"]: "" for q in QUESTIONS}


def tokens(text: str) -> set:
    out = set()
    for w in re.findall(r"[a-z][a-z\-]+", (text or "").lower()):
        if w in MONTH_NAMES or len(w) < 3 or w in STOP:
            continue
        out.add(w[:-1] if w.endswith("s") and len(w) > 4 else w)
    return out


def months_named(text: str) -> set:
    low = (text or "").lower()
    found = set()
    for name, n in MONTH_NAMES.items():
        if re.search(rf"\b({name}|{name[:3]})\b", low):
            found.add(n)
    return found


def notes(profile: Dict[str, str]) -> List[dict]:
    """Every sentence of the answers that can explain a variance."""
    out = []
    for qid in NOTE_QUESTIONS:
        for s in re.split(r"(?<=[.!?])\s+", (profile.get(qid) or "").strip()):
            if s:
                out.append({"question": qid, "text": s, "tokens": tokens(s), "months": months_named(s)})
    return out


def owner_for(profile: Dict[str, str], entity: str) -> Optional[str]:
    text = profile.get("owners") or ""
    m = re.search(rf"\b{re.escape(entity)}\s*:\s*([^.;\n]+)", text, re.I)
    return m.group(1).strip() if m else None


def entity_note(profile: Dict[str, str], entity: str) -> Optional[str]:
    for s in re.split(r"(?<=[.!?])\s+", profile.get("entities") or ""):
        if re.search(rf"\b{re.escape(entity)}\b", s, re.I):
            return s.strip()
    return None


def parse_materiality(text: str) -> Optional[Tuple[float, float]]:
    """'over A$5,000 or 10% of budget' -> (5000.0, 10.0)."""
    if not text:
        return None
    amt = re.search(r"\$\s?([\d,]+(?:\.\d+)?)\s*(k)?", text, re.I)
    pct = re.search(r"(\d+(?:\.\d+)?)\s?%", text)
    if not amt and not pct:
        return None
    a = None
    if amt:
        a = float(amt.group(1).replace(",", "")) * (1000 if amt.group(2) else 1)
    return (a if a is not None else 5000.0, float(pct.group(1)) if pct else 10.0)

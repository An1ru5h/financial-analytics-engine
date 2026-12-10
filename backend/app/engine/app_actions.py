"""Requests to *do* something in the app, recognised before any data query.

Chat reads data; it does not click buttons for you. Before this, "Open the Data
sources tab" was planned as a query and answered "a total count of 1 record",
and "Start the November close" was answered with a November total -- neither
said what had actually happened. Each request recognised here gets a plain
statement of what chat can and can't do, and, where the action lives on another
page, a button that opens it. Nothing is created, changed or deleted from here:
those stay on the page that owns them, behind that page's own confirmation.

The rules are deliberately narrow (imperative verbs + a named place or object).
A question that merely mentions a page ("what does the close say about...")
must still reach the answerers that own it, so when in doubt this returns None.
"""
from __future__ import annotations

import re
from typing import Optional

# view id -> (button label, words that name it)
_VIEWS = {
    "database": ("Open Data sources", r"data ?sources?|connectors?|datasets?|integrations?"),
    "documents": ("Open Documents", r"documents?( library)?|document library"),
    "close": ("Open Monthly close", r"(monthly |month[- ]end )?close"),
    "sandbox": ("Open Quarter review", r"quarter(ly)? review"),
    "chat": ("New chat", r"chat|ask sidwell"),
}
_CONNECTORS = r"quickbooks|qbo|xero|netsuite|sage|business central|sap"

_NAV = re.compile(r"^\s*(please\s+)?(open|go to|goto|take me to|navigate to|switch to|show me the|bring up)\s+(the\s+)?"
                  r"(?P<place>[a-z \-]+?)(\s+(tab|page|screen|section|view))?\s*[.!?]?\s*$", re.I)
_CONNECT = re.compile(r"\b(connect|link|hook up|integrate|sync)\b.*\b(?P<c>" + _CONNECTORS + r")\b", re.I)
_START_CLOSE = re.compile(r"\b(start|begin|run|open|kick off)\b.*\bclose\b", re.I)
_DELETE = re.compile(r"^\s*(please\s+)?(delete|remove|drop|erase|archive)\b", re.I)
_EDIT = re.compile(r"^\s*(please\s+)?(change|update|edit|modify|rename|set|correct|fix|reclassify|recode)\b"
                   r".*\b(transaction|record|row|entry|txn|invoice|department|account|field|column|value|amount)\b", re.I)
_CREATE = re.compile(r"^\s*(please\s+)?(upload|add|import|create)\b.*\b(file|dataset|data source|connector|document)s?\b", re.I)


def _result(text: str, view: Optional[str] = None, kind: str = "info") -> dict:
    action = None
    if view:
        action = {"type": "navigate", "view": view, "label": _VIEWS[view][0]}
    return {
        "text": text,
        "data": None,
        "plan": {"analysis": "app_action", "kind": kind, "action": action},
        "evidence": "Recognised as a request to act in the app, not a question about the data. "
                    "Nothing was run, changed or deleted.",
    }


def _view_named(words: str) -> Optional[str]:
    for view, (_, pattern) in _VIEWS.items():
        if re.fullmatch(r"(the\s+)?(" + pattern + r")", words.strip(), re.I):
            return view
    return None


def try_answer(question: str) -> Optional[dict]:
    q = (question or "").strip()
    if not q or len(q) > 200:
        return None

    m = _NAV.match(q)
    if m:
        view = _view_named(m.group("place"))
        if view:
            label = _VIEWS[view][0].replace("Open ", "")
            return _result(f"I can't switch pages from chat, but here's a shortcut to **{label}**.", view, "navigate")

    m = _CONNECT.search(q)
    if m:
        name = m.group("c")
        name = {"qbo": "QuickBooks", "quickbooks": "QuickBooks"}.get(name.lower(), name.title())
        return _result(
            f"I can't connect **{name}** from chat. Connecting needs you to sign in to {name} and approve "
            f"access yourself. Open **Data sources**, choose {name}, and select **Connect**. Once it's "
            "connected, ask me about its data here.",
            "database", "connect")

    if _START_CLOSE.search(q) and not q.rstrip().endswith("?"):
        return _result(
            "I can't start a close from chat. Open **Monthly close** to pick the ledger and month and run "
            "it there. After it has run, I can answer questions about its exceptions and variances.",
            "close", "start_close")

    if _DELETE.search(q):
        target = "documents" if re.search(r"\bdocuments?\b|\bfiles?\b|\bnotes?\b", q, re.I) else "database"
        return _result(
            "I can't delete anything from chat. Deleting is done on the page that holds it, where you "
            "confirm it yourself.", target, "delete")

    if _EDIT.search(q):
        return _result(
            "I can't change records. Sidwell reads your data and doesn't edit it: corrections are made in "
            "your accounting system (or in the file you uploaded), and I'll see them after the next sync or "
            "upload. I can still help find the records that need fixing.", None, "edit")

    if _CREATE.search(q):
        target = "documents" if re.search(r"\bdocuments?\b", q, re.I) else "database"
        return _result(
            "I can't add files or connections from chat. You can do that here:", target, "create")

    return None

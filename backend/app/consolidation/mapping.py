"""Suggest how an entity's accounts map onto the group chart.

Suggestions are only proposals: nothing is consolidated through a mapping
until a person approves it. The rules here are deterministic and explain
themselves; an LLM suggester can be passed in for the accounts they can't
place, and its answers go through the same approval step.

A suggestion never crosses account classes (an asset never maps to an
expense), whatever the names say.
"""
from __future__ import annotations

import json
import logging
import re
from difflib import SequenceMatcher
from typing import Callable, Dict, List, Optional

from app.connectors.posting_ledger import TYPES, normalise_type

CLASSES = {
    "Bank": "asset", "Accounts Receivable": "asset", "Other Current Asset": "asset",
    "Fixed Asset": "asset", "Other Asset": "asset",
    "Accounts Payable": "liability", "Credit Card": "liability",
    "Other Current Liability": "liability", "Long Term Liability": "liability",
    "Equity": "equity",
    "Income": "income", "Other Income": "income",
    "Cost of Goods Sold": "expense", "Expense": "expense", "Other Expense": "expense",
}
assert set(CLASSES) == set(TYPES)

DEFAULT_FX = {"asset": "closing", "liability": "closing", "equity": "historical",
              "income": "average", "expense": "average"}

_STOP = {"and", "of", "the", "a", "an", "for", "to", "from", "account", "acc", "a/c", "-", "&",
         # qualifiers that don't change what an account is
         "trade", "sundry", "operations", "operating", "general", "total", "net"}
_SYNONYMS = {
    "revenue": "sales", "turnover": "sales", "income": "sales",
    "debtors": "receivable", "receivables": "receivable", "ar": "receivable",
    "creditors": "payable", "payables": "payable", "ap": "payable",
    "cash": "bank", "wages": "salaries", "salary": "salaries", "payroll": "salaries",
    "gst": "tax", "vat": "tax", "tds": "tax",
    "intercompany": "ic", "inter-company": "ic", "related": "ic",
}

AiSuggester = Callable[[List[dict], List[dict]], Dict[str, dict]]
"""(unplaced source accounts, group accounts) -> {source_id: {group_account_id, confidence, reason}}"""


AI_SYSTEM = (
    "You map a subsidiary's ledger accounts onto a group chart of accounts for consolidation. "
    "For each source account pick the single best group account of the SAME class (asset, liability, equity, "
    "income, expense), or null when none fits. Intercompany group accounts only for accounts that are clearly "
    "with another group company. Reply with JSON only: "
    '{"mappings": [{"source_id": "...", "group_account_id": 123 or null, "confidence": 0.0-1.0, "reason": "..."}]}'
)


def llm_suggester(call: Callable[[str, str], str]) -> AiSuggester:
    """An AiSuggester backed by a chat model. `call(system, user) -> text`.
    Sends account ids, names and types only -- never balances or postings."""
    def suggest_with_ai(unplaced: List[dict], group: List[dict]) -> Dict[str, dict]:
        payload = {
            "source_accounts": [{"source_id": str(s["id"]), "name": s.get("name"),
                                 "type": normalise_type(s.get("account_type")) or s.get("account_type"),
                                 "class": account_class(s.get("account_type"))} for s in unplaced],
            "group_accounts": [{"group_account_id": g["id"], "code": g["code"], "name": g["name"],
                                "type": g["account_type"], "class": account_class(g["account_type"]),
                                "intercompany": bool(g.get("is_intercompany"))} for g in group],
        }
        text = call(AI_SYSTEM, json.dumps(payload))
        match = re.search(r"\{.*\}", text or "", re.S)
        data = json.loads(match.group(0)) if match else {}
        out = {}
        for m in data.get("mappings", []):
            sid, gid = str(m.get("source_id")), m.get("group_account_id")
            if gid is None:
                continue
            conf = m.get("confidence")
            out[sid] = {"group_account_id": int(gid),
                        "confidence": round(min(float(conf), 0.85), 2) if isinstance(conf, (int, float)) else 0.6,
                        "reason": f"AI: {m.get('reason') or 'suggested by the model'}"}
        return out
    return suggest_with_ai


def default_ai() -> Optional[AiSuggester]:
    """The configured model as a suggester, or None when AI is off."""
    from app.core import llm
    from app.core.config import settings
    if not getattr(settings, "CONSOLIDATION_AI_MAPPING", True) or not llm.is_configured():
        return None

    def call(system: str, user: str) -> str:
        r = llm.client.chat.completions.create(model=llm.EXPLAINER_MODEL, temperature=0,
                                               messages=[{"role": "system", "content": system},
                                                         {"role": "user", "content": user}])
        return r.choices[0].message.content
    return llm_suggester(call)


def account_class(account_type: Optional[str]) -> Optional[str]:
    t = normalise_type(account_type) if account_type not in CLASSES else account_type
    return CLASSES.get(t) if t else None


def default_fx_method(account_type: str) -> str:
    return DEFAULT_FX.get(account_class(account_type) or "", "closing")


def _tokens(name: str) -> List[str]:
    words = re.findall(r"[a-z0-9/&-]+", (name or "").lower())
    return [_SYNONYMS.get(w, w) for w in words if w not in _STOP and not w.isdigit()]


def _name_score(a: str, b: str) -> float:
    ta, tb = set(_tokens(a)), set(_tokens(b))
    if not ta or not tb:
        return 0.0
    jaccard = len(ta & tb) / len(ta | tb)
    # "Intercompany receivable AU01" contains "Intercompany receivable". A one-word
    # name ("Sales") is contained in too much to count for as much.
    small = min(len(ta), len(tb))
    contained = len(ta & tb) / small * min(1.0, small / 2)
    seq = SequenceMatcher(None, " ".join(sorted(ta)), " ".join(sorted(tb))).ratio()
    return max(jaccard, 0.75 * contained, 0.8 * seq)


def suggest(source_accounts: List[dict], group_accounts: List[dict],
            ai: Optional[AiSuggester] = None) -> List[dict]:
    """source_accounts: [{id, name, number, account_type}];
    group_accounts: [{id, code, name, account_type}].
    Returns one row per source account: {source_account_id, group_account_id|None,
    confidence, reason, suggested_by}."""
    out: Dict[str, dict] = {}
    for s in source_accounts:
        s_cls = account_class(s.get("account_type"))
        candidates = [g for g in group_accounts if s_cls is None or account_class(g["account_type"]) == s_cls]
        best, best_score, why = None, 0.0, ""
        for g in candidates:
            if s.get("number") and str(s["number"]) == str(g["code"]):
                score, reason = 0.9, f"Same account number {g['code']}"
                if _name_score(s.get("name", ""), g["name"]) >= 0.5:
                    score, reason = 0.97, f"Same number {g['code']} and a matching name"
            else:
                score = _name_score(s.get("name", ""), g["name"])
                reason = f"Name '{s.get('name')}' matches '{g['name']}'"
                if normalise_type(s.get("account_type")) == g["account_type"]:
                    score = min(1.0, score + 0.1)
                    reason += f", both {g['account_type']}"
            if score > best_score:
                best, best_score, why = g, score, reason
        # Intercompany accounts need evidence in the name; never guess them from type alone.
        same_type = [g for g in candidates if normalise_type(s.get("account_type")) == g["account_type"]
                     and not g.get("is_intercompany")]
        if (not best or best_score < 0.5) and len(same_type) == 1:
            best, best_score = same_type[0], 0.6
            why = f"The only group account of type {same_type[0]['account_type']}"
        if best and best_score >= 0.5:
            if s_cls is None:
                why += " (the source account has no type, so check the class)"
                best_score = min(best_score, 0.6)
            out[str(s["id"])] = {"group_account_id": best["id"], "confidence": round(best_score, 2),
                                 "reason": why, "suggested_by": "rule"}
        else:
            out[str(s["id"])] = {"group_account_id": None, "confidence": None, "suggested_by": "rule",
                                 "reason": "No group account of the same class has a similar name or number"}

    unplaced = [s for s in source_accounts if out[str(s["id"])]["group_account_id"] is None]
    if ai and unplaced:
        by_id = {g["id"]: g for g in group_accounts}
        try:
            answers = ai(unplaced, group_accounts) or {}
        except Exception as exc:  # the model being off or wrong leaves the rule suggestions as they are
            logging.getLogger("sidwell.consolidation.mapping").warning("AI mapping skipped: %s", exc)
            answers = {}
        for sid, ans in answers.items():
            g = by_id.get(ans.get("group_account_id"))
            src = next((s for s in unplaced if str(s["id"]) == str(sid)), None)
            if not g or not src:
                continue
            s_cls = account_class(src.get("account_type"))
            if s_cls and account_class(g["account_type"]) != s_cls:
                continue  # never let a suggestion cross account classes
            out[str(sid)] = {"group_account_id": g["id"], "confidence": ans.get("confidence"),
                             "reason": ans.get("reason") or "Suggested by AI", "suggested_by": "ai"}

    return [{"source_account_id": str(s["id"]), **out[str(s["id"])]} for s in source_accounts]

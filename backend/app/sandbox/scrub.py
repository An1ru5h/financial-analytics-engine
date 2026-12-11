"""Mask names and personal data before anything is processed.

- Counterparties (customers, suppliers, people) become stable pseudonyms such
  as "Customer 004", so duplicate and matching checks still work.
- Those same names are masked wherever they appear in memos and bank
  descriptions, case-insensitively.
- Patterns mask emails, phone numbers, ABN/TFN, BSB and account numbers, and
  card numbers.
- Any column the user marks sensitive is replaced outright.

apply() returns new rows; the caller drops the originals, so after scrubbing
the session holds no unmasked text.
"""
from __future__ import annotations

import copy
import re
from collections import Counter
from typing import Dict, List, Tuple

CUSTOMER_TYPES = {"invoice", "payment", "sales receipt", "refund", "credit memo", "receive payment", "deposit"}
SUPPLIER_TYPES = {"bill", "bill payment", "expense", "item receipt", "purchase", "cheque", "check"}

PATTERNS: List[Tuple[str, str, re.Pattern]] = [
    ("emails", "[email]", re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")),
    ("card numbers", "[card]", re.compile(r"\b(?:\d{4}[ -]?){3}\d{4}\b")),
    ("bank account numbers", "[bank account]",
     re.compile(r"\b(?:BSB\s*)?\d{3}-\d{3}\b(?:\s*(?:acc(?:ount)?\.?(?:\s*no\.?)?)\s*[:#]?\s*\d[\d ]{4,12}\d)?", re.I)),
    ("bank account numbers", "[bank account]", re.compile(r"\bacc(?:ount)?\.?(?:\s*no\.?)?\s*[:#]?\s*\d[\d ]{4,12}\d", re.I)),
    ("ABN/TFN", "[ABN]", re.compile(r"\bABN\s*:?\s*\d{2}\s?\d{3}\s?\d{3}\s?\d{3}\b", re.I)),
    ("ABN/TFN", "[TFN]", re.compile(r"\bTFN\s*:?\s*\d{3}\s?\d{3}\s?\d{3}\b", re.I)),
    ("phone numbers", "[phone]", re.compile(r"(?<!\d)(?:\+?61\s?|0)[2-478](?:[ -]?\d){8}(?!\d)")),
]


GENERIC = {"payroll", "cash", "bank", "transfer", "sundry", "various", "petty cash", "opening balance"}

# What a counterparty looks like after masking. Files masked in the browser
# must contain only these (or a GENERIC word, or nothing) in that column.
TOKEN = re.compile(r"^(Customer|Supplier|Party) \d{3,}$")
MASKED_VALUES = {"[masked]", "[name]"}


def is_masked(value: str) -> bool:
    v = (value or "").strip()
    return not v or bool(TOKEN.match(v)) or v.lower() in GENERIC or v in MASKED_VALUES


def unmasked_counterparties(gl_lines: List[dict], limit: int = 3) -> List[str]:
    """Counterparty values that are not masking tokens: proof a file was not
    masked in the browser. Returned for the count only; never logged."""
    bad = []
    for l in gl_lines:
        if not is_masked(l.get("counterparty", "")):
            bad.append(l["counterparty"])
            if len(bad) >= limit:
                break
    return bad


def _js_flags(pattern: re.Pattern) -> str:
    return "gi" if pattern.flags & re.I else "g"


def masking_rules() -> dict:
    """Everything the browser needs to mask exactly as this module does."""
    from app.sandbox.ingest import COLUMN_HINTS
    return {
        "columns": COLUMN_HINTS,
        "patterns": [{"label": label, "token": token, "source": pat.pattern, "flags": _js_flags(pat)}
                     for label, token, pat in PATTERNS],
        "customer_types": sorted(CUSTOMER_TYPES),
        "supplier_types": sorted(SUPPLIER_TYPES),
        "generic": sorted(GENERIC),
        "token": TOKEN.pattern,
    }


def _role(txn_type: str, section: str) -> str:
    t = (txn_type or "").lower()
    if t in CUSTOMER_TYPES or section == "Revenue":
        return "Customer"
    if t in SUPPLIER_TYPES or section in ("COGS", "Operating expenses"):
        return "Supplier"
    return "Party"


def build_pseudonyms(gl_lines: List[dict]) -> Dict[str, str]:
    """Real name -> pseudonym, numbered by sorted name so the result is stable."""
    roles: Dict[str, str] = {}
    for l in gl_lines:
        cp = l.get("counterparty") or ""
        if cp and cp not in roles and cp.lower() not in GENERIC:
            roles[cp] = _role(l.get("txn_type"), l.get("section"))
    for l in gl_lines:  # a name seen first on a neutral line takes its role from any other line
        cp = l.get("counterparty") or ""
        if cp and roles.get(cp) == "Party":
            r = _role(l.get("txn_type"), l.get("section"))
            if r != "Party":
                roles[cp] = r
    out, counters = {}, Counter()
    for name in sorted(roles):
        role = roles[name]
        counters[role] += 1
        out[name] = f"{role} {counters[role]:03d}"
    return out


def _name_regex(names: List[str]) -> re.Pattern | None:
    names = sorted({n for n in names if len(n) >= 4}, key=len, reverse=True)
    if not names:
        return None
    return re.compile(r"(?<!\w)(?:" + "|".join(re.escape(n) for n in names) + r")(?!\w)", re.I)


def mask_text(text: str, pseudonyms: Dict[str, str], name_re, counts: Counter) -> str:
    if not text:
        return text
    out = text
    if name_re is not None:
        lookup = {k.lower(): v for k, v in pseudonyms.items()}

        def repl(m):
            counts["names"] += 1
            return lookup.get(m.group(0).lower(), "[name]")
        out = name_re.sub(repl, out)
    for kind, token, pat in PATTERNS:
        out, n = pat.subn(token, out)
        if n:
            counts[kind] += n
    return out


def apply(gl: dict, bank: dict | None, sensitive_columns: List[str],
          pseudonyms: Dict[str, str] | None = None) -> Tuple[dict, dict | None, dict]:
    """Scrubbed copies of gl and bank, plus a report with counts and a before/after preview.

    `pseudonyms` may be given (an empty dict for files already masked in the
    browser: then only the patterns run, as a second check)."""
    if pseudonyms is None:
        pseudonyms = build_pseudonyms(gl["lines"])
    name_re = _name_regex(list(pseudonyms))
    counts: Counter = Counter()
    sensitive = set(sensitive_columns or [])
    new_gl = copy.deepcopy(gl)
    changed_rows = []
    for before, after in zip(gl["lines"], new_gl["lines"]):
        if after["counterparty"] in pseudonyms:
            after["counterparty"] = pseudonyms[after["counterparty"]]
            counts["names"] += 1
        after["memo"] = mask_text(after["memo"], pseudonyms, name_re, counts)
        for key in list(after.get("extra", {})):
            if key in sensitive:
                after["extra"][key] = "[masked]"
                counts["sensitive column values"] += 1
            else:
                after["extra"][key] = mask_text(after["extra"][key], pseudonyms, name_re, counts)
        if "Memo" in sensitive and after["memo"]:
            after["memo"] = "[masked]"
            counts["sensitive column values"] += 1
        diff = [f for f in ("counterparty", "memo") if before[f] != after[f]] + \
               [f"extra:{k}" for k in before.get("extra", {}) if before["extra"][k] != after["extra"][k]]
        if diff:
            changed_rows.append((before, after, diff))

    new_bank = copy.deepcopy(bank) if bank else None
    bank_changed = []
    if new_bank:
        for before, after in zip(bank["lines"], new_bank["lines"]):
            after["description"] = mask_text(after["description"], pseudonyms, name_re, counts)
            if "Description" in sensitive:
                after["description"] = "[masked]"
            if before["description"] != after["description"]:
                bank_changed.append((before, after))

    # One row per counterparty, the most informative first (more than a name changed).
    changed_rows.sort(key=lambda t: (-len(t[2]), t[0]["line_id"]))
    seen, picked = set(), []
    for t in changed_rows:
        if t[0]["counterparty"] not in seen:
            seen.add(t[0]["counterparty"])
            picked.append(t)
    preview = [{"line_id": b["line_id"], "entity": b["entity"], "date": b["date"], "changed": d,
                "before": {"counterparty": b["counterparty"], "memo": b["memo"], **b.get("extra", {})},
                "after": {"counterparty": a["counterparty"], "memo": a["memo"], **a.get("extra", {})}}
               for b, a, d in picked[:20]]
    seen_desc, bank_preview = set(), []
    for b, a in bank_changed:
        if a["description"] not in seen_desc and len(bank_preview) < 8:
            seen_desc.add(a["description"])
            bank_preview.append({"id": b["id"], "entity": b["entity"], "date": b["date"],
                                 "before": b["description"], "after": a["description"]})
    roles = Counter(v.split(" ")[0] for v in pseudonyms.values())
    report = {
        "counts": dict(counts),
        "pseudonyms": {"customers": roles.get("Customer", 0), "suppliers": roles.get("Supplier", 0),
                       "other": roles.get("Party", 0)},
        "sensitive_columns": sorted(sensitive),
        "rows_changed": len(changed_rows),
        "bank_lines_changed": len(bank_changed),
        "preview": preview,
        "bank_preview": bank_preview,
    }
    return new_gl, new_bank, report

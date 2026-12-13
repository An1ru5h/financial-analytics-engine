"""What each step of the sandbox does to a session, and the log entry it leaves."""
from __future__ import annotations

import hashlib
import json
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Dict, List, Optional

from app.close.uploads import UploadError
from app.sandbox import audit, context as ctx, explain, ingest, rules, sample, scrub, tieout
from app.sandbox.store import MAX_FILE_BYTES, MAX_SESSION_BYTES, SandboxSession

MAX_FLAG_ENTRIES = 200
KINDS = {"gl": "General ledger", "bank": "Bank statement", "budget": "Budget", "reported": "Reported figures"}
FIXTURE_PATH = Path(__file__).with_name("sample_explanations.json")

# Set in tests; None means app.close.explain.default_llm (the configured provider).
LIVE_LLM: Optional[Callable[[List[dict]], str]] = None


class StepError(ValueError):
    """The step can't run yet, or its input is unusable. The message is for the user."""


def _fixture() -> Dict[str, dict]:
    if FIXTURE_PATH.exists():
        return json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))
    return {}


def _months(s: SandboxSession) -> List[str]:
    return ingest.quarter_bounds(s.quarter)[2]


# --- step 1: files ----------------------------------------------------------------------

def add_file(s: SandboxSession, kind: str, filename: str, content: bytes, by: str = "",
             premasked: bool = False, mask_counts: Optional[dict] = None, original_sha256: str = "",
             append: bool = False) -> dict:
    """Read one file into the session.

    Sessions on the user's own files only take files masked in the browser
    (premasked): the server never receives real names, and there is no
    server-side fallback. The sample company's files are masked here, in step 2."""
    if kind not in KINDS:
        raise StepError(f"Unknown file kind {kind!r}.")
    if s.source != "sample" and not premasked:
        raise MaskingRequired("Files must be masked in your browser before upload. Nothing was kept.")
    if s.source == "sample" and s.data.get("gl") and kind in ("gl", "bank"):
        raise StepError("The ledger and bank statement are locked once scrubbed. End the session to start again "
                        "with different files.")
    if len(content) > MAX_FILE_BYTES:
        raise StepError(f"{filename} is {len(content) / 1e6:.1f} MB. Files can be up to {MAX_FILE_BYTES // 2**20} MB.")
    multi = append and kind in MULTI_KINDS and bool(s.files.get(kind))
    previous = 0 if multi else s.files.get(kind, {}).get("size", 0)
    if s.bytes_total - previous + len(content) > MAX_SESSION_BYTES:
        raise StepError(f"A session holds up to {MAX_SESSION_BYTES // 2**20} MB of files in total. "
                        "End this session and start again with smaller exports.")
    sha = hashlib.sha256(content).hexdigest()
    if multi and any(p.get("sha256") == sha for p in s.files[kind].get("parts", [])):
        raise StepError(f"{filename} is already in this review.")
    try:
        data, issues, preview = ingest.READERS[kind](content, filename, s.quarter)
    except UploadError as e:
        raise StepError(str(e))
    if any(i["level"] == "error" for i in issues):
        raise StepError(" ".join(i["message"] for i in issues if i["level"] == "error"))
    if premasked and kind == "gl":
        bad = scrub.unmasked_counterparties(data["lines"], limit=50)
        if bad:
            raise MaskingRequired(f"{len(bad)}{'+' if len(bad) >= 50 else ''} counterparty values in {filename} "
                                  "aren't masked. Mask the file in your browser before upload. Nothing was kept.")

    part = {"filename": filename, "sha256": sha, "size": len(content), "rows": preview["rows_read"],
            "entity_column": bool((preview.get("columns") or {}).get("entity")), "masked_in": None}
    if premasked:
        data = _second_check(kind, data)
        part.update(masked_in="browser", original_sha256=original_sha256 or None,
                    mask_counts=_clean_counts(mask_counts))
        _store_part(s, kind, data, part, append=multi)
        s.masked_in = s.masked_in or "browser"
        _premasked_report(s)
    else:
        s.raw[kind] = data
        _record(s, kind, part, multi=False)
    s.bytes_total = s.bytes_total - previous + len(content)
    s.files[kind]["issues"] = issues
    s.files[kind]["preview"] = preview
    s.results = None
    if premasked:
        counts = part["mask_counts"]
        masked = ", ".join(f"{v} {k}" for k, v in counts.items() if v) or "nothing needed masking"
        audit.append(s.audit, "1. Upload", f"Read masked {KINDS[kind].lower()}",
                     data={"file": filename, "sha256": sha, "original_sha256": original_sha256 or None,
                           "rows": preview["rows_read"], "bytes": len(content), "masked_in": "browser"},
                     rule={"id": "scrub", "name": "Masking in your browser",
                           "params": {"patterns": sorted({p[0] for p in scrub.PATTERNS}),
                                      "sensitive_columns": (mask_counts or {}).get("sensitive_columns", [])}},
                     reason="Masked on your computer before upload; the list of real names stayed there",
                     outcome=f"{preview['rows_read']} rows read; masked: {masked}", by=by)
    else:
        audit.append(s.audit, "1. Upload", f"Read {KINDS[kind].lower()}",
                     data={"file": filename, "sha256": sha, "rows": preview["rows_read"], "bytes": len(content)},
                     reason="Sample company loaded",
                     outcome=f"{preview['rows_read']} rows read; {len(issues)} note{'s' if len(issues) != 1 else ''}",
                     by=by)
    return s.files[kind]


MULTI_KINDS = ("gl", "bank")


class MaskingRequired(StepError):
    """A file arrived that wasn't masked in the browser. The API answers 422."""


def _clean_counts(counts: Optional[dict]) -> Dict[str, int]:
    """Numbers only: the browser's masking summary never carries names."""
    out: Dict[str, int] = {}
    for k, v in (counts or {}).items():
        if k == "sensitive_columns":
            continue
        try:
            out[str(k)[:40]] = int(v)
        except (TypeError, ValueError):
            continue
    return out


def _second_check(kind: str, data: dict) -> dict:
    """Patterns (emails, account numbers, ...) once more on the server. Not a
    fallback for names: those were masked in the browser or the file was refused."""
    if kind == "gl":
        gl, _, _ = scrub.apply(data, None, [], pseudonyms={})
        return gl
    if kind == "bank":
        _, bank, _ = scrub.apply({"lines": []}, data, [], pseudonyms={})
        return bank
    return data


def _record(s: SandboxSession, kind: str, part: dict, multi: bool) -> None:
    parts = (s.files.get(kind, {}).get("parts", []) if multi else []) + [part]
    s.files[kind] = {"kind": kind, "label": KINDS[kind],
                     "filename": ", ".join(p.get("filename") or p.get("source", "") for p in parts),
                     "sha256": parts[0].get("sha256"), "size": sum(p.get("size", 0) for p in parts),
                     "rows": sum(p.get("rows", 0) for p in parts), "parts": parts,
                     "masked_in": part.get("masked_in")}


def _relabel(lines: List[dict], old: str, new: str, id_key: str) -> None:
    for l in lines:
        if l["entity"] == old:
            l["entity"] = new
            if id_key == "txn_id" and l["txn_id"].startswith(old + "|"):
                l["txn_id"] = new + "|" + l["txn_id"][len(old) + 1:]


def _store_part(s: SandboxSession, kind: str, data: dict, part: dict, append: bool) -> None:
    """Put a masked file's data in the session, replacing the kind or adding to it."""
    if not append or kind not in MULTI_KINDS or not s.data.get(kind):
        if kind in MULTI_KINDS:
            for l in data["lines"]:
                l["part"] = 1
        s.data[kind] = data
        _record(s, kind, part, multi=False)
        return
    n = len(s.files[kind]["parts"]) + 1
    existing = s.data[kind]
    stem = Path(part.get("filename") or f"File {n}").stem
    if kind == "gl":
        for l in data["lines"]:
            l["line_id"] = f"GL{n}-{l['line_id'][2:]}"
            ent, _, key = l["txn_id"].partition("|")
            l["txn_id"] = f"{ent}|P{n}:{key}"
            l["part"] = n
        if not part["entity_column"]:
            _relabel(data["lines"], ingest.SINGLE_ENTITY, stem, "txn_id")
        for i, p in enumerate(s.files[kind]["parts"], start=1):  # earlier files without an entity column
            if not p.get("entity_column") and p.get("filename"):
                _relabel([l for l in existing["lines"] if l.get("part") == i], ingest.SINGLE_ENTITY,
                         Path(p["filename"]).stem, "txn_id")
        existing["lines"] += data["lines"]
        existing["entities"] = sorted({l["entity"] for l in existing["lines"]})
    else:
        for l in data["lines"]:
            l["id"] = f"BK{n}-{l['id'][2:]}"
            l["part"] = n
        balances = dict(data.get("balances") or {})
        if not part["entity_column"]:
            _relabel(data["lines"], ingest.SINGLE_ENTITY, stem, "id")
            if ingest.SINGLE_ENTITY in balances:
                balances[stem] = balances.pop(ingest.SINGLE_ENTITY)
        for i, p in enumerate(s.files[kind]["parts"], start=1):
            if not p.get("entity_column") and p.get("filename"):
                old_stem = Path(p["filename"]).stem
                _relabel([l for l in existing["lines"] if l.get("part") == i], ingest.SINGLE_ENTITY, old_stem, "id")
                if ingest.SINGLE_ENTITY in existing["balances"]:
                    existing["balances"][old_stem] = existing["balances"].pop(ingest.SINGLE_ENTITY)
        existing["lines"] += data["lines"]
        existing["balances"].update(balances)
    _record(s, kind, part, multi=True)


def _premasked_report(s: SandboxSession) -> None:
    """The step-2 report for files masked in the browser: counts only. The
    before/after view lives in the browser, which is the only place that has
    the real names."""
    totals: Dict[str, int] = {}
    sensitive: List[str] = []
    for f in s.files.values():
        for p in f.get("parts", []):
            for k, v in (p.get("mask_counts") or {}).items():
                totals[k] = totals.get(k, 0) + v
    roles = {"Customer": set(), "Supplier": set(), "Party": set()}
    for l in (s.data.get("gl") or {}).get("lines", []):
        cp = l.get("counterparty") or ""
        if scrub.TOKEN.match(cp):
            roles[cp.split(" ")[0]].add(cp)
    s.scrub_report = {"masked_in": s.masked_in or "browser", "counts": totals,
                      "pseudonyms": {"customers": len(roles["Customer"]), "suppliers": len(roles["Supplier"]),
                                     "other": len(roles["Party"])},
                      "sensitive_columns": sensitive, "rows_changed": None, "bank_lines_changed": None,
                      "preview": [], "bank_preview": []}


def add_pulled_gl(s: SandboxSession, gl: dict, issues: List[dict], preview: dict, source_name: str,
                  by: str = "") -> Dict[str, str]:
    """A ledger pulled by the server from a connected system. The connector
    returns real names, so they are masked here, before anything is stored.
    Returns {real name: token} once, for the browser to show real names; the
    server keeps no copy of it."""
    pseudonyms = scrub.build_pseudonyms(gl["lines"])
    masked, _, report = scrub.apply(gl, None, [], pseudonyms=pseudonyms)
    for l in masked["lines"]:
        l["part"] = 1
    s.data["gl"] = masked
    s.masked_in = "server"
    part = {"source": source_name, "filename": None, "sha256": None, "size": 0, "rows": preview["rows_read"],
            "entity_column": True, "masked_in": "server", "pulled_at": preview.get("pulled_at"),
            "mask_counts": dict(report["counts"])}
    _record(s, "gl", part, multi=False)
    s.files["gl"]["issues"] = issues
    s.files["gl"]["preview"] = preview
    s.scrub_report = {**report, "masked_in": "server", "preview": [], "bank_preview": []}
    counts = ", ".join(f"{v} {k}" for k, v in report["counts"].items()) or "nothing needed masking"
    audit.append(s.audit, "1. Upload", f"Pulled general ledger from {source_name}",
                 data={"source": source_name, "rows": preview["rows_read"], "entities": preview["entities"],
                       "quarter": s.quarter, "masked_in": "server"},
                 rule={"id": "scrub", "name": "Masking on Sidwell's server",
                       "params": {"patterns": sorted({p[0] for p in scrub.PATTERNS})}},
                 reason=f"Read from {source_name} by Sidwell's server and masked there immediately, before "
                        "anything was stored",
                 outcome=f"{preview['rows_read']} lines; masked: {counts}", by=by)
    return pseudonyms


def load_sample(s: SandboxSession, by: str = "") -> None:
    for kind, (name, content) in sample.build_files().items():
        add_file(s, kind, name, content, by=by)
    s.context = dict(sample.CONTEXT)
    s.ai_enabled = True


# --- step 2: scrubbing ------------------------------------------------------------------

def _need(s: SandboxSession, *kinds: str) -> None:
    missing = [KINDS[k] for k in kinds if k not in s.raw and k not in s.data]
    if missing:
        raise StepError(f"Upload the {' and '.join(m.lower() for m in missing)} first.")


def sensitive_candidates(s: SandboxSession) -> List[str]:
    gl = s.raw.get("gl") or s.data.get("gl")
    extra = set()
    for l in (gl or {}).get("lines", [])[:2000]:
        extra |= set(l.get("extra", {}))
    return ["Memo", "Description"] + sorted(extra)


def scrub_preview(s: SandboxSession, sensitive: List[str]) -> dict:
    if s.scrub_report and not s.raw.get("gl"):
        return s.scrub_report
    _need(s, "gl")
    _, _, report = scrub.apply(s.raw["gl"], s.raw.get("bank"), sensitive)
    return report


def apply_scrub(s: SandboxSession, sensitive: List[str], by: str = "") -> dict:
    _need(s, "gl")
    if not s.raw.get("gl"):
        return s.scrub_report
    gl, bank, report = scrub.apply(s.raw["gl"], s.raw.get("bank"), sensitive)
    s.data = {"gl": gl, "bank": bank, "budget": s.raw.get("budget"), "reported": s.raw.get("reported")}
    s.raw = {}  # the unmasked rows are gone from here on
    # The preview's "before" column is original text too, so it goes as well.
    for row in report["preview"]:
        row["before"] = None
    for row in report["bank_preview"]:
        row["before"] = None
    s.scrub_report = report
    counts = ", ".join(f"{v} {k}" for k, v in report["counts"].items()) or "nothing to mask"
    audit.append(s.audit, "2. Scrub", "Masked names and personal data",
                 data={"rows_changed": report["rows_changed"], "bank_lines_changed": report["bank_lines_changed"],
                       "sensitive_columns": report["sensitive_columns"]},
                 rule={"id": "scrub", "name": "Scrubbing",
                       "params": {"patterns": sorted({p[0] for p in scrub.PATTERNS}),
                                  "sensitive_columns": report["sensitive_columns"]}},
                 reason="Runs before any processing, so later steps only ever see masked data",
                 outcome=counts, by=by)
    return report


# --- step 3: context ----------------------------------------------------------------------

def save_context(s: SandboxSession, answers: Dict[str, str], by: str = "") -> None:
    s.context = {q["id"]: (answers.get(q["id"]) or "").strip()[:1200] for q in ctx.QUESTIONS}
    s.context_saved = True
    filled = sum(1 for v in s.context.values() if v)
    audit.append(s.audit, "3. Context", "Saved company context",
                 data={"answered": filled, "of": len(ctx.QUESTIONS)},
                 reason="Used in the wording of every explanation", outcome=f"{filled} of {len(ctx.QUESTIONS)} answered",
                 by=by)
    mat = ctx.parse_materiality(s.context.get("materiality", ""))
    if mat:
        new = {"amount": mat[0], "pct": mat[1]}
        if new != s.params.get("materiality"):
            old = dict(s.params.get("materiality") or {})
            s.params["materiality"] = new
            audit.append(s.audit, "3. Context", "Set materiality from your answer",
                         rule={"id": "materiality", "name": "Materiality", "params": new, "previous": old},
                         reason=f"Your answer: \"{s.context['materiality']}\"", by=by)
            if s.results:
                run(s, by=by, reason="Materiality changed")


# --- steps 4-6: the run -----------------------------------------------------------------------

def _wording(s: SandboxSession, v: dict, ds: List[dict], fixture: Dict[str, dict], cache: Dict[str, dict]) -> dict:
    code = {"text": explain.code_wording(v, ds, s.context, v.get("to_check")), "by": "code", "note": None,
            "checked": None, "basis": "Written by code from the figures and drivers above"}
    if not s.ai_enabled:
        return code
    facts = explain.ai_facts(v, ds, s.context)
    key = explain.facts_key(facts)
    if s.source == "sample":
        hit = fixture.get(key)
        if hit and explain.validate({"explanation": hit["text"], "cited_txn_ids": hit.get("cited_txn_ids", [])},
                                    facts) is None:
            return {"text": hit["text"], "by": "ai", "note": "Prepared in advance from these scrubbed facts",
                    "cited_txn_ids": hit.get("cited_txn_ids", []),
                    "checked": explain.checked(hit["text"], hit.get("cited_txn_ids", []))}
        return {**code, "note": "No prepared AI wording for these facts (a setting changed), so code wrote this"}
    if key not in cache:
        from app.close.explain import default_llm
        cache[key] = explain.ai_wording(facts, LIVE_LLM or default_llm)
    got = cache[key]
    if "error" in got:
        return {**code, "note": f"AI wording not used: {got['error']}"}
    return {"text": got["text"], "by": "ai", "note": "Written by AI from the scrubbed facts, checked against them",
            "cited_txn_ids": got["cited_txn_ids"], "checked": explain.checked(got["text"], got["cited_txn_ids"])}


def _align_single_entity(s: SandboxSession) -> None:
    """A ledger with one named entity (a QuickBooks pull, or an export with an
    Entity column) next to files without an Entity column: those files are read
    as the default entity, so treat them as the ledger's one entity."""
    ents = (s.data.get("gl") or {}).get("entities") or []
    if len(ents) != 1 or ents[0] == ingest.SINGLE_ENTITY:
        return
    one, default = ents[0], ingest.SINGLE_ENTITY + "||"
    rep = s.data.get("reported")
    if rep:
        rep["by_entity"] = {(one + "||" + k[len(default):] if k.startswith(default) else k): v
                            for k, v in rep["by_entity"].items()}
    bud = s.data.get("budget")
    if bud:
        bud["amounts"] = {(one + "||" + k[len(default):] if k.startswith(default) else k): v
                          for k, v in bud["amounts"].items()}
    bank = s.data.get("bank")
    if bank:
        for l in bank["lines"]:
            if l["entity"] == ingest.SINGLE_ENTITY:
                l["entity"] = one
        if ingest.SINGLE_ENTITY in (bank.get("balances") or {}):
            bank["balances"][one] = bank["balances"].pop(ingest.SINGLE_ENTITY)


def run(s: SandboxSession, by: str = "", reason: str = "Run requested") -> dict:
    if not s.data.get("gl"):
        raise StepError("Scrub the data first: nothing is processed until names and personal data are masked.")
    if not s.data.get("reported"):
        raise StepError("Upload the reported figures first, so there is something to reproduce.")
    _align_single_entity(s)
    params = s.params
    for rid, defaults in rules.default_params().items():
        params.setdefault(rid, dict(defaults))
    start, end, months = ingest.quarter_bounds(s.quarter)
    gl = s.data["gl"]["lines"]
    entities = s.data["gl"]["entities"]
    multi = len(entities) > 1
    rule_params = lambda rid: {"id": rid, "name": rules.RULES[rid]["name"], "params": dict(params[rid])}

    computed = tieout.compute(gl, months, entities)
    rows = tieout.compare(computed, s.data["reported"], params["tieout_tolerance"]["amount"])
    txns = rules.transactions(gl)
    flags = []
    by_rule = {}
    for rid, fn in (("receipt_without_bill", lambda: rules.receipt_without_bill(txns, params[rid], end)),
                    ("duplicate_invoice", lambda: rules.duplicate_invoice(txns, params[rid])),
                    ("cutoff_late_invoice", lambda: rules.cutoff_late_invoice(txns, params[rid], end, months))):
        got = fn()
        by_rule[rid] = got
        flags += got
    bank_flags, recs = rules.bank_ledger_unmatched(gl, s.data.get("bank"), params["bank_ledger_unmatched"], start, end)
    by_rule["bank_ledger_unmatched"] = bank_flags
    flags += bank_flags
    flags.sort(key=lambda f: (f["severity"] != "issue", f["letter"], f["entity"], f["month"]))

    for r in rows:
        if r["status"] != "mismatch":
            continue
        for f in flags:
            if f["month"] == r["month"] and (r["entity"] == tieout.GROUP or f["entity"] == r["entity"]) \
                    and abs(f["amount"] - abs(r["difference"])) <= max(params["tieout_tolerance"]["amount"], 0.01):
                r["explained_by"] = {"flag_id": f["id"], "status": "Confirmed", "rule": f["rule"], "letter": f["letter"],
                                     "text": f"The difference equals the amount flagged by rule {f['letter']} "
                                             f"({f['rule']}): {f['title']}.",
                                     "txn_ids": f["txn_ids"], "why": f["why"]}
                break

    mat = params["materiality"]
    all_vars = explain.variances(gl, s.data.get("budget"), months, entities, mat["amount"], mat["pct"])
    notes = ctx.notes(s.context)
    fixture = _fixture() if (s.ai_enabled and s.source == "sample") else {}
    cache = s.__dict__.setdefault("_ai_cache", {})
    material = []
    for v in all_vars:
        if not v["material"]:
            continue
        got = explain.explain_variance(v, gl, flags, notes)
        ds = got["drivers"]
        v["comparison"] = got["comparison"]
        v["drivers"] = ds
        v["to_check"] = got["to_check"]
        v["signature"] = explain.signature(ds)
        v["wording"] = _wording(s, v, ds, fixture, cache)
        material.append(v)

    previous = s.results
    reset = []
    for key, so in list(s.signoffs.items()):
        now = next((v for v in material if v["key"] == key), None)
        if so["status"] == "signed_off" and (now is None or now["signature"] != so["signature"]):
            so["status"] = "needs_review"
            reset.append(key)
    for v in material:
        so = s.signoffs.get(v["key"])
        v["signoff"] = so or {"status": "draft"}
    for f in flags:
        f["action"] = s.actions.get(_action_key("flag", f["id"]))
    for r in rows:
        if r["status"] == "mismatch":
            r["action"] = s.actions.get(_action_key("tieout", _tieout_id(r)))

    compared = [r for r in rows if r["status"] != "not_reported"]
    s.results = {
        "run_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "months": months, "entities": entities, "multi_entity": multi,
        "tieout": rows,
        "tieout_counts": {"compared": len(compared), "matched": sum(r["status"] == "match" for r in compared),
                          "mismatched": sum(r["status"] == "mismatch" for r in compared)},
        "exceptions": flags,
        "exception_counts": {"issues": sum(f["severity"] == "issue" for f in flags),
                             "timing": sum(f["severity"] == "timing" for f in flags),
                             "by_rule": {rid: len(v) for rid, v in by_rule.items()}},
        "reconciliations": recs,
        "variances": material,
        "variance_counts": {"lines": len(all_vars), "material": len(material)},
    }
    if s.first_results_at is None:
        s.first_results_at = time.time()

    for rid in ("receipt_without_bill", "duplicate_invoice", "bank_ledger_unmatched", "cutoff_late_invoice"):
        before = (previous or {}).get("exception_counts", {}).get("by_rule", {}).get(rid)
        n = len(by_rule[rid])
        audit.append(s.audit, "5. Exceptions", f"Ran rule {rules.RULES[rid]['letter']}: {rules.RULES[rid]['name']}",
                     data={"transactions": len(txns), "bank_lines": len((s.data.get("bank") or {}).get("lines", []))},
                     rule=rule_params(rid), reason=reason,
                     outcome=f"{n} flag{'s' if n != 1 else ''}" + (f" (was {before})" if before is not None and before != n else ""),
                     by=by)
    for f in flags[:MAX_FLAG_ENTRIES]:
        audit.append(s.audit, "5. Exceptions", f"Flagged: {f['title']}",
                     data={"flag": f["id"], "entity": f["entity"], "month": f["month"], "amount": f["amount"],
                           "txn_ids": f["txn_ids"][:20], "bank_ids": f["bank_ids"][:20]},
                     rule={"id": f["rule_id"], "name": f["rule"],
                           "params": {x["key"]: x["value"] for x in f["why"]["settings"]}},
                     reason=" ".join(f["why"]["checks"])[:1200],
                     outcome="Timing" if f["severity"] == "timing" else "Issue", by=by)
    if len(flags) > MAX_FLAG_ENTRIES:
        audit.append(s.audit, "5. Exceptions", f"{len(flags) - MAX_FLAG_ENTRIES} more flags",
                     data={"flags": [f["id"] for f in flags[MAX_FLAG_ENTRIES:]][:500]},
                     reason="Each is listed with its reasons in step 5; the log records the first "
                            f"{MAX_FLAG_ENTRIES} one by one", by=by)
    tc = s.results["tieout_counts"]
    audit.append(s.audit, "4. Tie-out", "Reproduced reported figures",
                 data={"gl_lines": len(gl), "entities": entities, "months": months},
                 rule=rule_params("tieout_tolerance"), reason=reason,
                 outcome=f"{tc['matched']} of {tc['compared']} figures match; {tc['mismatched']} don't", by=by)
    before = (previous or {}).get("variance_counts", {}).get("material")
    audit.append(s.audit, "6. Explanations", "Found and explained material variances",
                 data={"variance_lines": len(all_vars), "context_notes": len(notes),
                       "wording": "AI" if s.ai_enabled else "code",
                       "against_budget": sum(v["comparison"] == "budget" for v in material),
                       "against_actuals_confirmed_only": sum(v["comparison"] == "actuals" for v in material),
                       "items_to_check": sum(len(v["to_check"]) for v in material)},
                 rule=rule_params("materiality"), reason=reason,
                 outcome=f"{len(material)} material" + (f" (was {before})" if before is not None and before != len(material) else ""),
                 by=by)
    for key in reset:
        audit.append(s.audit, "6. Explanations", "Sign-off reset", data={"variance": key},
                     reason="Its drivers changed after a re-run, so it needs reviewing again", by=by)
    return s.results


def set_rule(s: SandboxSession, rule_id: str, values: Dict[str, float], by: str = "") -> dict:
    if rule_id not in rules.RULES:
        raise StepError(f"Unknown rule {rule_id!r}.")
    for rid, defaults in rules.default_params().items():
        s.params.setdefault(rid, dict(defaults))
    spec = rules.RULES[rule_id]["params"]
    new = dict(s.params[rule_id])
    for k, v in values.items():
        if k not in spec:
            raise StepError(f"{rules.RULES[rule_id]['name']} has no setting {k!r}.")
        try:
            v = float(v)
        except (TypeError, ValueError):
            raise StepError(f"{spec[k]['label']} must be a number.")
        if not spec[k]["min"] <= v <= spec[k]["max"]:
            raise StepError(f"{spec[k]['label']} must be between {spec[k]['min']} and {spec[k]['max']}.")
        new[k] = v
    old = s.params[rule_id]
    if new == old:
        return s.results
    s.params[rule_id] = new
    audit.append(s.audit, "7. Audit", f"Changed rule {rules.RULES[rule_id]['letter']}: {rules.RULES[rule_id]['name']}",
                 rule={"id": rule_id, "name": rules.RULES[rule_id]["name"], "params": new, "previous": old},
                 reason="Changed by the user", by=by)
    if s.results:
        return run(s, by=by, reason=f"Re-run after changing {rules.RULES[rule_id]['name'].lower()}")
    return None


def set_ai(s: SandboxSession, enabled: bool, by: str = "") -> None:
    if s.ai_enabled == enabled:
        return
    s.ai_enabled = enabled
    audit.append(s.audit, "6. Explanations", f"AI wording turned {'on' if enabled else 'off'}",
                 reason=("Prepared wording for the sample company; nothing is sent during the session"
                         if s.source == "sample" else
                         "Scrubbed facts for material variances will be sent to the AI provider" if enabled else
                         "Nothing is sent beyond Sidwell's server"), by=by)
    if s.results:
        run(s, by=by, reason="Wording mode changed")


def ai_payload(s: SandboxSession) -> dict:
    from app.core import llm
    from app.core.config import settings
    if not s.results:
        raise StepError("Run the review first.")
    items = [explain.ai_facts(v, v["drivers"], s.context) for v in s.results["variances"]]
    return {"provider": settings.LLM_PROVIDER, "model": llm.EXPLAINER_MODEL,
            "host": settings.LLM_BASE_URL or ("bedrock" if settings.LLM_PROVIDER == "bedrock" else "openrouter.ai"),
            "sample_prepared": s.source == "sample",
            "fields": ["entity", "entity_description", "business", "account", "month", "actual", "budget",
                       "variance_vs_budget", "variance_vs_budget_pct", "prior_month", "prior_month_actual",
                       "variance_vs_prior_month", "drivers (status, description, impact, txn_ids)", "budget_owner"],
            "items": items}


def sign_off(s: SandboxSession, key: str, by: str, note: str = "") -> dict:
    if not s.results:
        raise StepError("Run the review first.")
    v = next((x for x in s.results["variances"] if x["key"] == key), None)
    if v is None:
        raise StepError("That explanation isn't in the current results.")
    so = {"status": "signed_off", "by": by or "Reviewer", "at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
          "signature": v["signature"], "note": (note or "")[:500], "wording": v["wording"]["text"]}
    s.signoffs[key] = so
    v["signoff"] = so
    audit.append(s.audit, "6. Explanations", "Signed off explanation",
                 data={"variance": key, "drivers": len(v["drivers"]), "wording_by": v["wording"]["by"]},
                 reason=note or "Reviewer agreed with the explanation", outcome="Signed off", by=by)
    return so


# --- what was done about a flag or a figure that doesn't match ---------------------------------

ACTION_STATUSES = {"open": "Open", "investigating": "Investigating", "explained": "Explained",
                   "needs_adjustment": "Needs adjustment"}
MAX_ACTION_NOTE = 500


def _action_key(kind: str, item_id: str) -> str:
    return f"{kind}:{item_id}"


def _tieout_id(r: dict) -> str:
    return f"{r['entity']}|{r['month']}|{r['figure']}"


def set_action(s: SandboxSession, kind: str, item_id: str, status: str, note: str = "", by: str = "") -> dict:
    """Record what the reviewer did about one flag (kind 'flag') or one figure that
    doesn't match what was reported (kind 'tieout'). Each change is an audit entry,
    so it is in the hash chain and the exports."""
    if not s.results:
        raise StepError("Run the review first.")
    if status not in ACTION_STATUSES:
        raise StepError(f"Status must be one of: {', '.join(ACTION_STATUSES.values())}.")
    note = (note or "").strip()[:MAX_ACTION_NOTE]
    if kind == "flag":
        item = next((f for f in s.results["exceptions"] if f["id"] == item_id), None)
        if item is None:
            raise StepError("That flag isn't in the current results.")
        step = "5. Exceptions"
        data = {"flag": item["id"], "rule": item["rule"], "entity": item["entity"], "month": item["month"],
                "amount": item["amount"]}
        what = item["title"]
    elif kind == "tieout":
        item = next((r for r in s.results["tieout"] if r["status"] == "mismatch" and _tieout_id(r) == item_id), None)
        if item is None:
            raise StepError("That figure isn't a mismatch in the current results.")
        step = "4. Tie-out"
        data = {"figure": item["figure"], "entity": item["entity"], "month": item["month"],
                "reported": item["reported"], "calculated": item["calculated"], "difference": item["difference"]}
        what = f"{item['entity']} {item['figure']} {item['month']}"
    else:
        raise StepError("Actions can be recorded on a flag or on a figure that doesn't match.")
    key = _action_key(kind, item_id)
    previous = s.actions.get(key)
    act = {"status": status, "label": ACTION_STATUSES[status], "note": note, "by": by or "Reviewer",
           "at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    s.actions[key] = act
    item["action"] = act
    audit.append(s.audit, step, f"Recorded action: {act['label']}",
                 data={**data, "item": what, "previous_status": previous["label"] if previous else None},
                 reason=note or "No note", outcome=act["label"], by=by)
    return act


def _action_counts(s: SandboxSession) -> Dict[str, int]:
    r = s.results
    items = [f.get("action") for f in r["exceptions"]] + \
        [x.get("action") for x in r["tieout"] if x["status"] == "mismatch"]
    counts = {label: 0 for label in ACTION_STATUSES.values()}
    for a in items:
        counts[(a or {}).get("label", "Open")] += 1
    return counts


def log_export(s: SandboxSession, by: str = "") -> None:
    audit.append(s.audit, "8. Summary", "Exported summary to PDF", reason="Requested by the user", by=by)


def summary(s: SandboxSession) -> Optional[dict]:
    r = s.results
    if not r:
        return None
    mism = [x for x in r["tieout"] if x["status"] == "mismatch" and x["entity"] != tieout.GROUP]
    signed = sum(1 for v in r["variances"] if (s.signoffs.get(v["key"]) or {}).get("status") == "signed_off")
    return {
        "elapsed_seconds": int(time.time() - s.created_at),
        "time_to_results_seconds": int((s.first_results_at or time.time()) - s.created_at),
        "figures_compared": r["tieout_counts"]["compared"],
        "figures_matched": r["tieout_counts"]["matched"],
        "figures_mismatched": r["tieout_counts"]["mismatched"],
        "mismatches_explained": sum(1 for x in mism if x["explained_by"]),
        "entity_mismatches": len(mism),
        "issues_found": r["exception_counts"]["issues"],
        "issues_by_rule": r["exception_counts"]["by_rule"],
        "explanations": len(r["variances"]),
        "signed_off": signed,
        "actions": _action_counts(s),
        "audit_entries": len(s.audit),
        "audit_chain_ok": audit.verify(s.audit),
    }


def state(s: SandboxSession) -> dict:
    for rid, defaults in rules.default_params().items():
        s.params.setdefault(rid, dict(defaults))
    return {
        "id": s.id, "source": s.source, "quarter": s.quarter, "created_at": s.created_iso,
        "masked_in": s.masked_in,
        "elapsed_seconds": int(time.time() - s.created_at),
        "files": s.files, "scrubbed": bool(s.data.get("gl")), "scrub_report": s.scrub_report,
        "sensitive_candidates": sensitive_candidates(s) if (s.raw.get("gl") or s.data.get("gl")) else [],
        "context": s.context or ctx.blank(), "context_saved": s.context_saved, "questions": ctx.QUESTIONS,
        "rules": rules.catalogue(s.params), "ai_enabled": s.ai_enabled,
        "action_statuses": [{"id": k, "label": v} for k, v in ACTION_STATUSES.items()],
        "results": s.results, "summary": summary(s), "audit": s.audit,
        "entities": (s.data.get("gl") or s.raw.get("gl") or {}).get("entities", []),
    }


def transactions(s: SandboxSession, txn_ids: List[str], bank_ids: List[str]) -> dict:
    want, bwant = set(txn_ids), set(bank_ids)
    gl = (s.data.get("gl") or {}).get("lines", [])
    lines = [{k: l[k] for k in ("line_id", "txn_id", "date", "entity", "account_name", "txn_type", "doc",
                                "counterparty", "memo", "amount")} for l in gl if l["txn_id"] in want]
    bank = [b for b in ((s.data.get("bank") or {}).get("lines", [])) if b["id"] in bwant]
    return {"lines": lines[:500], "bank": bank, "truncated": len(lines) > 500}

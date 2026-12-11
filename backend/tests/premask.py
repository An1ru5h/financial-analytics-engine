"""Masks files the way the browser does before upload (frontend
components/sandbox/masking/maskCore.js), for tests. Uses the same rules the
browser fetches from GET /api/sandbox/masking-rules, so a test that passes
here describes what the browser sends."""
from __future__ import annotations

import csv
import hashlib
import io
from collections import Counter
from typing import Dict, List, Optional, Tuple

from app.close.uploads import _headers, find_header, read_grid
from app.sandbox import ingest, scrub


STRUCTURAL = {
    "gl": ["date", "entity", "code", "account", "type", "txn_type", "doc", "debit", "credit", "amount"],
    "bank": ["date", "entity", "account", "debit", "credit", "amount", "balance"],
}


def _cols(headers: List[str], kind: str) -> Dict[str, Optional[str]]:
    return ingest._columns(headers, kind)


def mapping_for(gl_name: str, gl_content: bytes) -> Dict[str, str]:
    grid = read_grid(gl_content, gl_name)
    h = find_header(grid, tuple(ingest.COLUMN_HINTS["gl"]["keywords"]))
    headers = _headers(grid[h])
    col = _cols(headers, "gl")
    rows = []
    for r in grid[h + 1:]:
        d = dict(zip(headers, r))
        code = d.get(col["code"], "") if col["code"] else ""
        name = d.get(col["account"], "") if col["account"] else code
        atype = ingest.normalise_type(d.get(col["type"], "") if col["type"] else "", code, name)
        rows.append({"counterparty": (d.get(col["counterparty"]) or "").strip() if col["counterparty"] else "",
                     "txn_type": d.get(col["txn_type"], "") if col["txn_type"] else "",
                     "section": ingest.PNL_TYPES.get(atype)})
    return scrub.build_pseudonyms(rows)


def mask_file(kind: str, name: str, content: bytes, mapping: Dict[str, str],
              sensitive: List[str] = ()) -> Tuple[bytes, dict]:
    """(masked CSV bytes, form fields to send with it)."""
    grid = read_grid(content, name)
    counts: Counter = Counter()
    if kind in ("gl", "bank"):
        h = find_header(grid, tuple(ingest.COLUMN_HINTS[kind]["keywords"]))
        headers = _headers(grid[h])
        col = _cols(headers, kind)
        cp_idx = headers.index(col["counterparty"]) if kind == "gl" and col.get("counterparty") else None
        sens = {i for i, hd in enumerate(headers) if hd in set(sensitive)}
        # Structure (dates, entities, accounts, amounts) is never rewritten:
        # only the counterparty column and text columns, as maskCore.js does.
        structural = {col[k] for k in STRUCTURAL[kind] if col.get(k)}
        text = {i for i, hd in enumerate(headers) if hd not in structural and i != cp_idx}
        name_re = scrub._name_regex(list(mapping))
        out = grid[:h + 1]
        for r in grid[h + 1:]:
            new = list(r)
            for i, v in enumerate(r):
                if not v:
                    continue
                if i in sens:
                    new[i] = "[masked]"
                    counts["sensitive column values"] += 1
                elif i == cp_idx:
                    if v.strip() in mapping:
                        new[i] = mapping[v.strip()]
                        counts["names"] += 1
                elif i in text:
                    new[i] = scrub.mask_text(v, mapping, name_re, counts)
            out.append(new)
        grid = out
    buf = io.StringIO()
    csv.writer(buf).writerows(grid)
    data = buf.getvalue().encode()
    fields = {"premasked": "1", "original_sha256": hashlib.sha256(content).hexdigest(),
              "mask_counts": dict(counts), "sensitive_columns": list(sensitive)}
    return data, fields


def premask_all(files: Dict[str, Tuple[str, bytes]], sensitive: List[str] = ()) -> Dict[str, Tuple[str, bytes, dict]]:
    gl_name, gl_content = files["gl"]
    mapping = mapping_for(gl_name, gl_content)
    out = {}
    for kind, (name, content) in files.items():
        masked, fields = mask_file(kind, name, content, mapping, sensitive)
        out[kind] = (name.rsplit(".", 1)[0] + ".csv", masked, fields)
    return out

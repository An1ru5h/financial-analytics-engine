"""Write the shared fixture that keeps browser masking (frontend
components/sandbox/masking/maskCore.js) in step with the server's rules.

The frontend test masks fixture GL and bank files with the rules in
rules.json and must get exactly expected.json, which this script produces
with tests/premask.py (the Python mirror of maskCore.js). Re-run after
changing app/sandbox/scrub.py, ingest.COLUMN_HINTS or the sample company;
tests/test_masking_fixture.py fails until you do.

    venv/Scripts/python.exe scripts/build_masking_fixture.py
"""
from __future__ import annotations

import csv
import io
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.sandbox import sample, scrub  # noqa: E402
from tests.premask import mapping_for, mask_file  # noqa: E402

OUT = ROOT.parent / "frontend" / "src" / "components" / "sandbox" / "masking" / "__fixtures__"
GL_ROWS, BANK_ROWS = 400, 120


def fixture_files() -> dict:
    files = sample.build_files()
    out = {}
    for kind, n in (("gl", GL_ROWS), ("bank", BANK_ROWS)):
        name, content = files[kind]
        lines = content.decode("utf-8").splitlines(keepends=True)
        out[kind] = (name, "".join(lines[: n + 1]))
    return out


def build() -> dict:
    files = fixture_files()
    gl_name, gl_text = files["gl"]
    mapping = mapping_for(gl_name, gl_text.encode())
    expected = {"mapping": mapping, "masked": {}}
    for kind, (name, text) in files.items():
        for sensitive in ([], ["Memo"] if kind == "gl" else ["Description"]):
            data, fields = mask_file(kind, name, text.encode(), mapping, sensitive)
            key = f"{kind}{'_sensitive' if sensitive else ''}"
            expected["masked"][key] = {"rows": list(csv.reader(io.StringIO(data.decode()))),
                                       "counts": fields["mask_counts"], "sensitive": sensitive}
    return {"rules.json": scrub.masking_rules(),
            "sample_gl.csv": gl_text, "sample_bank.csv": files["bank"][1],
            "expected.json": expected}


def write() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    for name, body in build().items():
        text = body if isinstance(body, str) else json.dumps(body, indent=1, sort_keys=True, ensure_ascii=False)
        (OUT / name).write_text(text, encoding="utf-8", newline="")
    print(f"Wrote {OUT}")


if __name__ == "__main__":
    write()

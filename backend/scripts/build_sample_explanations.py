"""Prepare the AI wording for the sample company, so /demo makes no live AI calls.

Runs the sample company through the sandbox with its default context and
settings, sends each material variance's scrubbed facts to the configured
model (LLM_PROVIDER in backend/.env), keeps only answers that pass the same
validation the live path uses, and writes app/sandbox/sample_explanations.json.

Re-run this whenever app/sandbox/sample.py, the sample context, or the
explanation drivers change. tests/test_sandbox.py fails if a material variance
has no prepared wording.

Usage, from v1/backend:

    venv/Scripts/python scripts/build_sample_explanations.py
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from dotenv import load_dotenv  # noqa: E402

load_dotenv(Path(__file__).resolve().parents[1] / ".env")

from app.close.explain import default_llm  # noqa: E402
from app.core import llm  # noqa: E402
from app.sandbox import explain, pipeline, store  # noqa: E402

ATTEMPTS = 3


def main() -> int:
    s = store.create("sample", "2026-Q4", None)
    pipeline.load_sample(s)
    pipeline.apply_scrub(s, [])
    pipeline.save_context(s, s.context)
    s.ai_enabled = False  # build the facts without consulting the old fixture
    results = pipeline.run(s)
    out, failed = {}, []
    for v in results["variances"]:
        facts = explain.ai_facts(v, v["drivers"], s.context)
        key = explain.facts_key(facts)
        got = None
        for _ in range(ATTEMPTS):
            got = explain.ai_wording(facts, default_llm)
            if "error" not in got:
                break
        if "error" in got:
            failed.append((v["key"], got["error"]))
            continue
        out[key] = {"variance": v["key"], "text": got["text"], "cited_txn_ids": got["cited_txn_ids"],
                    "model": llm.EXPLAINER_MODEL}
        print(f"ok   {v['key']}: {got['text']}")
    for k, why in failed:
        print(f"FAIL {k}: {why}")
    pipeline.FIXTURE_PATH.write_text(json.dumps(out, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(f"Wrote {len(out)} of {len(results['variances'])} to {pipeline.FIXTURE_PATH}")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())

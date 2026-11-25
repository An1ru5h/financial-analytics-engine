"""Finance eval set: 50 questions about a consolidated group, each with an
answer computed from the consolidation itself, and a scorer.

    python -m app.consolidation.evals                 # reference answerer (checks the harness)
    python -m app.consolidation.evals --ask           # score Ask Sidwell in-process (--no-ai: facts only)
    python -m app.consolidation.evals --url URL --token TOKEN   # score Ask Sidwell over HTTP

Questions are generated from a run result, so they stay correct whenever the
demo data or the engine changes. Scoring:
- number questions pass when the answer contains a figure within 0.5% (or 1.00)
  of the expected value, sign ignored, and no more than MAX_FIGURES figures in
  all -- a dump of every number isn't an answer. Citations like [3], entity
  codes like IN01, dates and account codes before a name don't count;
- cause questions pass when the answer names the right cause.
"""
from __future__ import annotations

import argparse
import json
import re
from typing import Callable, Dict, List, Optional

CAUSE_WORDS = {
    "in_transit": ("in transit", "timing", "not yet recorded", "hasn't recorded"),
    "fx": ("exchange rate", "fx", "currency", "translation rate"),
    "not_booked": ("not booked", "nothing booked", "missing"),
    "mismatch": ("mismatch", "unexplained", "differ"),
    None: ("matched", "agree", "no break", "no difference"),
}


def build_questions(run: dict) -> List[dict]:
    """run: the run JSON the API returns (translations, intercompany, consolidated_tb, summary)."""
    cur = run["presentation_currency"]
    month = run["month"]
    qs: List[dict] = []

    def num(category, q, value):
        qs.append({"id": f"q{len(qs) + 1:02d}", "category": category, "kind": "number", "question": q,
                   "expected": round(value, 2)})

    s = run["summary"]
    num("summary", f"How many intercompany breaks are there in {month}?", s["ic_breaks"])
    num("summary", f"What is the total of all intercompany breaks in {month} in {cur}?", s["ic_break_total"])
    num("summary", f"What is the group's total translation reserve movement for {month} in {cur}?", s["cta_total"])
    num("summary", f"How many entities were consolidated for {month}?", s["entities"])
    tb = {r["code"]: r for r in run["consolidated_tb"]["rows"]}
    for t in run["translations"]:
        cash = sum(l["translated"] for l in t["lines"] if l["code"] == "1000")
        num("translation", f"What is {t['code']}'s cash at bank in {cur} at the end of {month}?", cash)
        num("translation", f"What is {t['code']}'s foreign currency translation reserve (CTA) for {month} in {cur}?", t["cta"])
        sales = sum(l["translated"] for l in t["lines"] if l["code"] == "4000")
        num("translation", f"What were {t['code']}'s external sales for {month} in {cur}?", sales)
    for t in run["translations"]:
        if t["currency"] == cur:
            continue
        num("rates", f"What closing rate was used for {t['currency']} in {month} ({cur} per 1 {t['currency']})?",
            t["rates"]["closing_rate"])
        num("rates", f"What average rate was used for {t['currency']} in {month}?", t["rates"]["average_rate"])
    for code, r in tb.items():
        num("consolidated_tb", f"What is the consolidated balance of {code} {r['name']} for {month} in {cur}, "
                               f"after approved eliminations?", r["consolidated"])
    for m in run["intercompany"]:
        num("intercompany", f"What is the intercompany difference for {m['pair']} in {month}?", m["difference"])
        qs.append({"id": f"q{len(qs) + 1:02d}", "category": "intercompany", "kind": "cause",
                   "question": f"Why does {m['pair']} not agree in {month}, or does it?", "expected": m["cause"]})
    return qs[:50]


MAX_FIGURES = 4
_NOT_FIGURES = re.compile(r"\[\d+\]|\b[A-Z]{2}\d{2}\b|\b\d{4}-\d{2}(?:-\d{2})?\b|\b\d{4}(?= [A-Z][a-z])|\bq\d+\b")
_NUM = re.compile(r"[−-]?\(?\d[\d,]*(?:\.\d+)?\)?")


def _numbers(text: str) -> List[float]:
    out = []
    for m in _NUM.findall(_NOT_FIGURES.sub(" ", text or "")):
        neg = m.startswith(("-", "−", "("))
        try:
            v = float(m.strip("()−-").replace(",", ""))
        except ValueError:
            continue
        out.append(-v if neg else v)
    return out


def score_one(q: dict, answer: str) -> bool:
    if q["kind"] == "number":
        exp = abs(q["expected"])
        nums = _numbers(answer)
        if len({round(abs(n), 2) for n in nums}) > MAX_FIGURES:
            return False
        return any(abs(abs(n) - exp) <= max(1.0 if exp >= 100 else 0.0005, 0.005 * exp) for n in nums)
    text = (answer or "").lower()
    return any(w in text for w in CAUSE_WORDS.get(q["expected"], ()))


def score(questions: List[dict], answer: Callable[[str], str]) -> Dict:
    results, by_cat = [], {}
    for q in questions:
        try:
            a = answer(q["question"])
        except Exception as exc:  # an answerer error is a failed question, not a crashed eval
            a = f"[error] {exc}"
        ok = score_one(q, a)
        results.append({**q, "answer": a, "pass": ok})
        c = by_cat.setdefault(q["category"], {"passed": 0, "total": 0})
        c["total"] += 1
        c["passed"] += ok
    passed = sum(r["pass"] for r in results)
    return {"passed": passed, "total": len(results), "score": round(passed / len(results), 3) if results else 0.0,
            "by_category": by_cat, "results": results}


def reference_answerer(questions: List[dict]) -> Callable[[str], str]:
    """Answers straight from the expected values: checks the harness scores 100%."""
    by_q = {q["question"]: q for q in questions}

    def answer(question: str) -> str:
        q = by_q[question]
        if q["kind"] == "number":
            return f"It is {q['expected']:,.2f}."
        return {"in_transit": "Timing: an invoice is in transit.", "fx": "An exchange rate difference.",
                "not_booked": "One side has not booked it.", "mismatch": "An unexplained mismatch.",
                None: "They are matched."}[q["expected"]]
    return answer


def http_answerer(url: str, token: str, dataset_id: Optional[int] = None) -> Callable[[str], str]:
    import urllib.request

    def answer(question: str) -> str:
        body = json.dumps({"message": question, "dataset_id": dataset_id}).encode()
        req = urllib.request.Request(f"{url.rstrip('/')}/api/chat/message", data=body, method="POST",
                                     headers={"Content-Type": "application/json", "Authorization": f"Bearer {token}"})
        with urllib.request.urlopen(req, timeout=120) as r:
            data = json.loads(r.read())
        return data.get("text") or data.get("response") or json.dumps(data)
    return answer


def ask_answerer(run: dict, use_ai: bool = True) -> Callable[[str], str]:
    """Ask Sidwell's consolidation answers, in-process: the configured AI model,
    or the facts fallback when it's off (use_ai=False forces the fallback)."""
    from app.consolidation import ask
    from app.core import llm
    call = ask.default_llm_call if (use_ai and llm.is_configured()) else None
    return lambda q: ask.answer(q, run, None, call)["text"]


def _demo_run() -> dict:
    """Build the demo group in a throwaway in-memory database and consolidate it."""
    import uuid

    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    from app.api.consolidation import _run_json
    from app.consolidation import demo
    from app.consolidation import engine as E
    from app.db import models
    from app.db.base import Base
    import app.db.session as S

    eng = create_engine("sqlite://", connect_args={"check_same_thread": False})
    Base.metadata.create_all(eng)
    S.SessionLocal = sessionmaker(bind=eng)  # connectors that open their own session use this database
    db = S.SessionLocal()
    org = models.Organization(name="Eval org")
    db.add(org)
    db.flush()
    user = models.User(org_id=org.id, firebase_uid=f"eval-{uuid.uuid4()}", email="eval@example.com", role="owner")
    db.add(user)
    db.flush()
    g = demo.create(db, user)
    run = E.run(db, g, demo.MONTH, user)
    db.commit()
    return _run_json(db, run) | {"month": demo.MONTH}


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--url", help="Sidwell API base URL to score Ask Sidwell")
    p.add_argument("--token", help="Bearer token for --url")
    p.add_argument("--dataset-id", type=int)
    p.add_argument("--ask", action="store_true", help="score Ask Sidwell in-process (AI model if configured)")
    p.add_argument("--no-ai", action="store_true", help="with --ask: score the facts fallback only")
    p.add_argument("--out", help="write full results JSON here")
    a = p.parse_args(argv)
    run = _demo_run()
    qs = build_questions(run)
    if a.url:
        answerer = http_answerer(a.url, a.token, a.dataset_id)
    elif a.ask:
        answerer = ask_answerer(run, use_ai=not a.no_ai)
    else:
        answerer = reference_answerer(qs)
    res = score(qs, answerer)
    print(f"Score: {res['passed']}/{res['total']} ({res['score']:.0%})")
    for cat, c in res["by_category"].items():
        print(f"  {cat:16s} {c['passed']}/{c['total']}")
    if a.out:
        with open(a.out, "w", encoding="utf-8") as f:
            json.dump(res, f, indent=2, default=str)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

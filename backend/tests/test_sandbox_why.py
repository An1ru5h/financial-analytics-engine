"""Every finding says which rule fired, with the settings used in that run and
the checks that led to it; every driver says why it is Confirmed or Likely;
AI wording records what was checked; the audit log has one entry per flag."""
import pytest

from app.sandbox import audit, pipeline, rules, sample, store


@pytest.fixture(autouse=True)
def _fresh_store():
    store.clear()
    yield
    store.clear()


def _run(ai=False):
    s = store.create("sample", sample.QUARTER, None)
    pipeline.load_sample(s)
    pipeline.apply_scrub(s, [])
    pipeline.save_context(s, s.context)
    s.ai_enabled = ai
    pipeline.run(s)
    return s


def test_every_flag_explains_itself_with_this_runs_settings():
    s = _run()
    for f in s.results["exceptions"]:
        why = f["why"]
        assert why["rule"]["id"] == f["rule_id"] and why["rule"]["description"]
        assert why["checks"] and all(isinstance(c, str) and c for c in why["checks"])
        settings = {x["key"]: x["value"] for x in why["settings"]}
        assert settings == s.params[f["rule_id"]]


def test_settings_are_a_snapshot_not_the_current_rule():
    s = _run()
    pipeline.set_rule(s, "duplicate_invoice", {"window_days": 7})
    flag = next(f for f in s.results["exceptions"] if f["rule_id"] == "duplicate_invoice")
    assert {x["key"]: x["value"] for x in flag["why"]["settings"]} == {"window_days": 7}
    assert "up to 7 days apart" in flag["why"]["checks"][-1]


def test_checks_name_the_values_involved():
    s = _run()
    by = {f["letter"]: f for f in s.results["exceptions"]}
    a = " ".join(by["A"]["why"]["checks"])
    assert "RCPT-L-1003" in a and "14 days" in a and "1% either way" in a
    assert "2026-11-18" in a  # the date the bill fell due
    b = " ".join(by["B"]["why"]["checks"])
    assert "INV-W-1067" in b and "INV-W-1068" in b and "1 day apart" in b
    d = " ".join(by["D"]["why"]["checks"])
    assert "2027-01-05" in d and "2026-12" in d
    c = " ".join(by["C"]["why"]["checks"])
    assert "0 to 5 days" in c


def test_mismatch_explanations_carry_the_flags_reasons():
    s = _run()
    explained = [r for r in s.results["tieout"] if r.get("explained_by")]
    assert explained and all(r["explained_by"]["why"]["checks"] for r in explained)


def test_every_driver_says_why_it_is_confirmed_or_likely():
    s = _run()
    for v in s.results["variances"]:
        for d in v["drivers"]:
            assert d.get("reason"), d
            assert d["reason"].startswith("Confirmed" if d["status"] == "Confirmed" else "Likely"), d


def test_ai_wording_records_what_was_checked():
    s = _run(ai=True)
    for v in s.results["variances"]:
        w = v["wording"]
        if w["by"] == "ai":
            assert w["checked"]["txn_ids"] >= 1
        else:
            assert w["checked"] is None and w["basis"]


def test_audit_has_one_entry_per_flag_pointing_at_its_rule():
    s = _run()
    flagged = [e for e in s.audit if e["action"].startswith("Flagged: ")]
    assert len(flagged) == len(s.results["exceptions"])
    for e, f in zip(flagged, s.results["exceptions"]):
        assert e["data"]["flag"] == f["id"]
        assert e["rule"]["id"] == f["rule_id"] and e["rule"]["params"] == s.params[f["rule_id"]]
        assert e["reason"].startswith(f["why"]["checks"][0][:40])
    assert audit.verify(s.audit)


def test_flag_entries_are_capped(monkeypatch):
    monkeypatch.setattr(pipeline, "MAX_FLAG_ENTRIES", 2)
    s = _run()
    assert sum(e["action"].startswith("Flagged: ") for e in s.audit) == 2
    assert any(e["action"].endswith("more flags") for e in s.audit)

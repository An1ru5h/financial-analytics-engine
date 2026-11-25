"""The explanation step sends Sidwell's product prompt, filled from real org data."""
import uuid

from app.db import models
from app.engine import orchestrator as orch_module
from app.engine.orchestrator import Orchestrator
from app.engine.sidwell_prompt import build_system_prompt, render


def _source(db, kind="quickbooks", write_enabled=True):
    org = models.Organization(name=f"Acme Pty Ltd {uuid.uuid4().hex[:6]}")
    db.add(org)
    db.flush()
    src = models.DataSource(org_id=org.id, name="Books", kind=kind, write_enabled=write_enabled)
    db.add(src)
    db.commit()
    return org, src


def test_render_fills_every_placeholder_and_drops_editor_notes():
    text = render({})
    assert "{{" not in text and "}}" not in text
    assert text.startswith("## 1. Who you are")
    assert "## 12. Examples" in text
    assert "## 13." not in text  # change log stays out of the model's context
    assert "Fields in `" not in text  # editor header stays out too
    assert "Locale: en-AU" in text
    assert "not configured" in text


def test_prompt_uses_org_and_accounting_system(db_session):
    org, src = _source(db_session)
    prompt = build_system_prompt(db_session, src, "Trial Balance")
    assert f"Company: {org.name}" in prompt
    assert "ERP / source system: QuickBooks Online" in prompt
    assert '"Trial Balance"' in prompt


def test_chat_never_claims_write_back_even_when_source_allows_it(db_session):
    _, src = _source(db_session, write_enabled=True)
    prompt = build_system_prompt(db_session, src, "Books")
    assert "Write-back enabled: false" in prompt
    assert "Recipe saving enabled: false" in prompt


def test_non_accounting_source_leaves_erp_unconfigured(db_session):
    _, src = _source(db_session, kind="postgres", write_enabled=False)
    prompt = build_system_prompt(db_session, src, "Warehouse")
    assert "ERP / source system: not configured" in prompt


def test_explainer_sends_prompt_as_system_message(db_session, monkeypatch):
    org, src = _source(db_session)
    captured = {}

    class _Msg:
        content = "ok"

    class _Choice:
        message = _Msg()

    class _Res:
        choices = [_Choice()]

    def fake_create(**kwargs):
        captured.update(kwargs)
        return _Res()

    monkeypatch.setattr(orch_module.client.chat.completions, "create", fake_create)
    out = Orchestrator(db_session)._explain("Why is opex up?", {"analysis": "variance"}, {"total": 1}, "Books", src)

    assert out == "ok"
    system, user = captured["messages"]
    assert system["role"] == "system" and "You are Sidwell" in system["content"]
    assert org.name in system["content"]
    assert user["role"] == "user" and user["content"].startswith("Why is opex up?")

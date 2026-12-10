"""Documents work on a provider with no embeddings model (Groq has none).

Before: the upload called the embeddings API from an async handler, which froze
the whole server while it waited, and then failed, so no document could be
added and document search never worked on such a provider.
"""
from types import SimpleNamespace

from app.core import llm
from app.engine import rag as R
from app.engine.orchestrator import _results_for_prompt


class _NoEmbeddings:
    """An OpenAI-compatible client whose provider has no embeddings endpoint."""
    embeddings = SimpleNamespace(create=lambda **_k: (_ for _ in ()).throw(RuntimeError("404 model not found")))


def test_upload_and_keyword_search_without_embeddings(make_org_owner, authed_client, db_session, monkeypatch):
    monkeypatch.setattr(llm, "client", _NoEmbeddings())
    user = make_org_owner()
    client = authed_client(user)

    note = (b"Board note, November 2026. Marketing ran the Summer Harvest campaign in November; "
            b"the CEO approved the extra advertising budget on 2 November.")
    r = client.post("/api/documents", files={"file": ("board_note.txt", note, "text/plain")},
                    data={"source_type": "other"})
    assert r.status_code == 200, r.text
    assert r.json()["chunk_count"] >= 1

    hits = R.retrieve(db_session, user.org_id, "Why did advertising rise in November?", _NoEmbeddings())
    assert hits and "Summer Harvest" in hits[0].text

    # A question that shares no terms with any document finds nothing, rather
    # than the least-bad passages being passed off as sources.
    assert R.retrieve(db_session, user.org_id, "payroll tax rates Singapore", _NoEmbeddings()) == []


def test_explainer_results_are_trimmed_and_say_so():
    rows = [{"txn_id": f"T{i}", "amount": i, "memo": "x" * 60} for i in range(600)]
    text = _results_for_prompt(rows)
    assert len(text) < 7000
    assert "of 600 shown" in text
    small = [{"month": "2026-11", "amount": 1}]
    assert _results_for_prompt(small) == '[{"month": "2026-11", "amount": 1}]'


def test_chunker_terminates_and_covers_the_text():
    # Every document used to loop forever here (short and long alike).
    short = "A short board note about the November marketing campaign and its budget."
    assert [c.text for c in R._chunk_text(short)] == [short]
    long_text = " ".join(f"Sentence {i} about revenue, costs and margin." for i in range(400))
    chunks = R._chunk_text(long_text)
    assert 10 < len(chunks) < 100
    assert chunks[-1].text.endswith("Sentence 399 about revenue, costs and margin.")

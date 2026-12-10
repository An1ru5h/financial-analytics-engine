"""Requests to act in the app are recognised, answered honestly, and change nothing."""
import pytest

from app.engine.app_actions import try_answer


@pytest.mark.parametrize("q,view,kind", [
    ("Open the Data sources tab.", "database", "navigate"),
    ("go to documents", "documents", "navigate"),
    ("Take me to the monthly close page", "close", "navigate"),
    ("Connect QuickBooks for me.", "database", "connect"),
    ("Start the November month-end close.", "close", "start_close"),
    ("Delete the Harbourline Foods GL dataset.", "database", "delete"),
    ("Remove the board note document", "documents", "delete"),
    ("Change the department of transaction HF-00006 to Sales.", None, "edit"),
    ("Upload a new file", "database", "create"),
])
def test_actions_recognised(q, view, kind):
    r = try_answer(q)
    assert r is not None, q
    assert r["plan"]["analysis"] == "app_action" and r["plan"]["kind"] == kind
    assert (r["plan"]["action"] or {}).get("view") == view
    # Never claims to have done it.
    assert "I can't" in r["text"]


@pytest.mark.parametrize("q", [
    "What was total revenue in November?",
    "Show me spend by department",
    "Which accounts changed most from October to November?",
    "How did the close go for November?",
    "What does the board note say about the campaign?",
    "Why did the amount for Rent change?",
    "Draft a journal entry to accrue the November audit fee",
])
def test_data_questions_pass_through(q):
    assert try_answer(q) is None


def test_action_answered_whatever_dataset_is_selected(make_org_owner, authed_client):
    client = authed_client(make_org_owner())
    r = client.post("/api/chat/message", json={"message": "Open the Data sources tab", "dataset_id": 1})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["plan"]["action"]["view"] == "database"

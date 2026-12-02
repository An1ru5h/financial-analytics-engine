"""Shared fixtures for API-level tests (FastAPI TestClient + dependency
overrides instead of real Firebase tokens).

The env vars below MUST be set before anything imports app.core.config /
app.db.session — those build the module-level engine/Settings singleton at
import time from APP_DATABASE_URL, and would otherwise touch the real dev
sidwell.db. Because pytest always imports a directory's conftest.py before
collecting its test modules, this ordering is safe.
"""
import atexit
import os
import tempfile
import uuid

_fd, _TEST_DB_PATH = tempfile.mkstemp(suffix=".db")
os.close(_fd)
os.environ["APP_DATABASE_URL"] = f"sqlite:///{_TEST_DB_PATH}"
os.environ["DATABASE_URL"] = f"sqlite:///{_TEST_DB_PATH}"
os.environ.setdefault("AUTH_OPTIONAL", "true")

# A developer machine has backend/.env with a real AI key; CI has neither the
# file nor the vars. That difference silently changed what the suite proved:
# llm._run_check() consults is_configured() before it calls the client a test
# installed, so the health-verification tests passed locally and failed in CI
# with every status collapsed to "not_configured". Emptying the keys here
# means tests run against the CI environment, not the developer's, and a test
# that needs a configured provider says so itself with monkeypatch.
#
# Emptying the keys alone is not enough. is_configured() consults LLM_BASE_URL
# for every provider that is not openrouter or bedrock, so a developer who
# points .env at an OpenAI-compatible endpoint reopens the same gap with a
# different variable: configured locally, not configured in CI. The provider
# is pinned to the CI default here, and a test that needs a live-looking one
# sets it itself with monkeypatch.
os.environ["LLM_API_KEY"] = ""
os.environ["OPENROUTER_API_KEY"] = ""
os.environ["LLM_PROVIDER"] = "openrouter"
os.environ["LLM_BASE_URL"] = ""


def _cleanup_test_db():
    try:
        os.remove(_TEST_DB_PATH)
    except OSError:
        pass


atexit.register(_cleanup_test_db)

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402
from app.core.auth import get_current_user, get_optional_current_user  # noqa: E402
from app.db import models  # noqa: E402
from app.db.session import SessionLocal  # noqa: E402


@pytest.fixture(autouse=True)
def _no_real_ai_in_consolidation(monkeypatch):
    """Consolidation's AI calls (mapping suggestions, Ask answers) never reach a
    real model in tests; a test that wants one installs a fake."""
    from app.consolidation import ask, mapping

    def _off(*_a, **_k):
        raise RuntimeError("AI model disabled in tests")
    monkeypatch.setattr(mapping, "default_ai", lambda: None)
    monkeypatch.setattr(ask, "default_llm_call", _off)


@pytest.fixture
def db_session():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


@pytest.fixture
def make_org_owner(db_session):
    """Factory: creates a fresh Organization + owner User row, returns the User.

    The backing sqlite file is shared (not rolled back) across the whole test
    session, so identifiers are uuid-based rather than test-local counters to
    stay unique across tests, not just within one.
    """
    def _factory(email=None):
        uid = uuid.uuid4().hex
        org = models.Organization(name=f"Test Org {uid[:8]}")
        db_session.add(org)
        db_session.flush()
        user = models.User(
            firebase_uid=f"test-owner-{uid}",
            email=email or f"owner-{uid[:8]}@example.com",
            name="Test Owner",
            org_id=org.id,
            role="owner",
        )
        db_session.add(user)
        db_session.commit()
        db_session.refresh(user)
        return user

    return _factory


@pytest.fixture
def authed_client():
    """Factory: authed_client(user_row) -> TestClient authenticated as that
    ORM User row (bypasses real Firebase token verification)."""
    def _factory(user_row):
        app.dependency_overrides[get_current_user] = lambda: user_row
        return TestClient(app)

    yield _factory
    app.dependency_overrides.pop(get_current_user, None)


@pytest.fixture
def as_new_firebase_user():
    """Factory: simulates a brand-new, already-signed-in Firebase user who has
    no User row yet (for invite-accept tests), bypassing real token
    verification for get_optional_current_user."""
    def _factory(uid, email=None, name=None):
        from app.core.auth import AuthenticatedUser

        app.dependency_overrides[get_optional_current_user] = (
            lambda: AuthenticatedUser(uid=uid, email=email, name=name)
        )
        return TestClient(app)

    yield _factory
    app.dependency_overrides.pop(get_optional_current_user, None)

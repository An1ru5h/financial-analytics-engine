"""Running Sidwell in a customer's own environment (docs/deployment/):
settings checks, secrets from files, the outbound allowlist, the AI gateway,
health probes and request ids."""
import json
import logging
from unittest.mock import patch

import pytest

from app.core import config, egress, llm, logs
from app.core.config import Settings, check_settings, secret


def _settings(**overrides) -> Settings:
    s = Settings()
    for k, v in overrides.items():
        setattr(s, k, v)
    return s


PRIVATE_OK = dict(
    DEPLOYMENT_MODE="private", ENVIRONMENT="production", AUTH_OPTIONAL=False,
    APP_DATABASE_URL="postgresql://sidwell@db.internal/sidwell", APP_SECRET_KEY="k" * 44,
    LLM_PROVIDER="openai_compatible", LLM_BASE_URL="http://llm.internal:8000/v1",
    SEED_SAMPLE_DATA=False, EGRESS_ALLOWLIST=[],
    AUTH_PROVIDER="oidc", OIDC_ISSUER="https://login.firm.internal/realms/sidwell", OIDC_CLIENT_ID="sidwell",
)


@pytest.fixture
def private(monkeypatch):
    """Put the running app's settings in private mode for one test."""
    for k, v in PRIVATE_OK.items():
        monkeypatch.setattr(config.settings, k, v)
    return config.settings


# --- settings ----------------------------------------------------------------------

def test_secret_reads_a_mounted_file(tmp_path, monkeypatch):
    f = tmp_path / "key"
    f.write_text("s3cret\n")
    monkeypatch.setenv("SOME_KEY_FILE", str(f))
    monkeypatch.setenv("SOME_KEY", "from-env")
    assert secret("SOME_KEY") == "s3cret"  # the file wins, trailing newline stripped
    monkeypatch.delenv("SOME_KEY_FILE")
    assert secret("SOME_KEY") == "from-env"


def test_a_good_private_install_passes():
    assert check_settings(_settings(**PRIVATE_OK)) == []


@pytest.mark.parametrize("override, expect", [
    ({"AUTH_OPTIONAL": True}, "AUTH_OPTIONAL must be false"),
    ({"APP_DATABASE_URL": "sqlite:///./sidwell.db"}, "use PostgreSQL"),
    ({"APP_SECRET_KEY": ""}, "APP_SECRET_KEY is not set"),
    ({"LLM_PROVIDER": "openrouter"}, "public service"),
    ({"LLM_BASE_URL": "https://api.some-ai.com/v1"}, "isn't in EGRESS_ALLOWLIST"),
    ({"SEED_SAMPLE_DATA": True}, "without demo data"),
    ({"LLM_PROVIDER": "gpt"}, "LLM_PROVIDER must be one of"),
])
def test_unsafe_private_settings_are_named(override, expect):
    problems = check_settings(_settings(**{**PRIVATE_OK, **override}))
    assert any(expect in p for p in problems), problems


def test_an_allowlisted_ai_endpoint_is_fine():
    s = _settings(**{**PRIVATE_OK, "LLM_BASE_URL": "https://ai.firm.com/v1", "EGRESS_ALLOWLIST": ["ai.firm.com"]})
    assert check_settings(s) == []


def test_local_development_is_not_held_to_production_rules():
    s = _settings(DEPLOYMENT_MODE="cloud", ENVIRONMENT="development", AUTH_OPTIONAL=True,
                  APP_DATABASE_URL="sqlite:///./x.db", APP_SECRET_KEY="", LLM_PROVIDER="openrouter")
    assert check_settings(s) == []


# --- outbound allowlist --------------------------------------------------------------

def test_cloud_mode_allows_any_host():
    assert egress.check("https://openrouter.ai/api/v1", "AI") == "https://openrouter.ai/api/v1"


def test_private_mode_blocks_hosts_not_allowed(private, monkeypatch, caplog):
    monkeypatch.setattr(private, "EGRESS_ALLOWLIST", ["quickbooks.api.intuit.com", ".firm.com"])
    for ok in ("https://quickbooks.api.intuit.com/v3", "https://ai.firm.com", "https://firm.com",
               "http://llm:8000", "http://10.2.3.4/x", "https://erp.corp/api", "http://warehouse.svc.cluster.local"):
        assert egress.check(ok, "test") == ok
    with caplog.at_level(logging.ERROR, logger="sidwell.egress"):
        with pytest.raises(egress.EgressBlocked, match="api.resend.com"):
            egress.check("https://api.resend.com/emails", "sign-in code email")
    assert "Blocked outbound call to api.resend.com" in caplog.text
    with pytest.raises(egress.EgressBlocked):
        egress.check("https://evilfirm.com", "test")  # ".firm.com" doesn't match a lookalike


def test_quickbooks_calls_are_checked_before_they_leave(private):
    from app.connectors import quickbooks_connector as qbo

    with patch("app.connectors.quickbooks_connector.requests.post") as post:
        with pytest.raises(egress.EgressBlocked):
            qbo.exchange_code_for_tokens("code", "https://x/callback")
        post.assert_not_called()


def test_database_sources_outside_the_network_are_blocked(private):
    from app.connectors.sqlalchemy_connector import build_url

    assert build_url("postgres", {"host": "erp-db.internal", "database": "gl"}, "pw").startswith("postgresql")
    with pytest.raises(egress.EgressBlocked):
        build_url("postgres", {"host": "db.someone-else.com", "database": "gl"}, "pw")


# --- AI gateway -----------------------------------------------------------------------

def test_disabled_ai_raises_a_clear_error(monkeypatch):
    monkeypatch.setattr(config.settings, "LLM_PROVIDER", "disabled")
    client = llm.build_client()
    with pytest.raises(llm.LLMUnavailable, match="turned off"):
        client.chat.completions.create(model="x", messages=[])
    assert llm.is_configured() is False


def test_close_explanations_fall_back_to_code_when_ai_is_off(monkeypatch):
    from app.close import explain as X

    monkeypatch.setattr(config.settings, "LLM_PROVIDER", "disabled")
    monkeypatch.setattr(llm, "client", llm.build_client())
    line = {"account_id": "2", "account_name": "Advertising", "section": "Expenses", "actual": 1800.0,
            "budget": 400.0, "prior": 400.0, "variance": 1400.0, "variance_pct": 3.5}
    gl = [{"account_id": "2", "account_name": "Advertising", "txn_date": "2026-10-10", "txn_type": "Expense",
           "txn_id": "102", "doc_number": None, "counterparty": "AdCo", "memo": None, "split_account": None,
           "amount": 1800.0, "currency": "USD"}]
    out = X.ai_explanation(X.driver_facts(line, gl, []))
    assert out["explained_by"] == "code" and "AdCo" in out["explanation"]
    assert "turned off" in out["rejected_reason"] or "unavailable" in out["rejected_reason"].lower()


def test_customer_hosted_and_azure_models(monkeypatch):
    monkeypatch.setattr(config.settings, "LLM_PROVIDER", "openai_compatible")
    monkeypatch.setattr(config.settings, "LLM_BASE_URL", "http://llm.internal:8000/v1")
    assert str(llm.build_client().base_url).startswith("http://llm.internal:8000/v1")
    monkeypatch.setattr(config.settings, "LLM_PROVIDER", "azure_openai")
    monkeypatch.setattr(config.settings, "LLM_BASE_URL", "https://firm-ai.openai.azure.com")
    assert "firm-ai.openai.azure.com" in str(llm.build_client().base_url)


def test_an_ai_endpoint_outside_the_allowlist_turns_ai_off(private, monkeypatch):
    monkeypatch.setattr(private, "LLM_BASE_URL", "https://api.some-ai.com/v1")
    with pytest.raises(llm.LLMUnavailable, match="api.some-ai.com"):
        llm.build_client().chat.completions.create(model="x", messages=[])


# --- health probes and logs -----------------------------------------------------------

def test_health_probes(authed_client, make_org_owner, monkeypatch):
    api = authed_client(make_org_owner())
    assert api.get("/api/health/live").json() == {"status": "ok"}
    r = api.get("/api/health/ready")
    assert r.status_code == 200 and r.json()["database"] == "healthy"

    # In production the schema must be migrated to this code's version. The
    # test database is built with create_all(), so it isn't.
    monkeypatch.setattr(config.settings, "ENVIRONMENT", "production")
    r = api.get("/api/health/ready")
    assert r.status_code == 503 and r.json()["migrations"]["at_head"] is False

    health = api.get("/api/health").json()
    assert set(health["llm"]) >= {"provider", "configured"} and "key" not in json.dumps(health["llm"]).lower()


def test_request_ids_are_echoed_and_logged(authed_client, make_org_owner):
    api = authed_client(make_org_owner())
    assert api.get("/api/health/live", headers={"X-Request-ID": "lb-123"}).headers["X-Request-ID"] == "lb-123"
    generated = api.get("/api/health/live", headers={"X-Request-ID": "bad id with spaces"}).headers["X-Request-ID"]
    assert generated != "bad id with spaces" and len(generated) == 32

    token = logs.request_id.set("req-9")
    try:
        record = logging.makeLogRecord({"name": "sidwell.test", "levelname": "INFO", "msg": "closed %s",
                                        "args": ("2026-10",), "period_id": 4})
        logs._RequestIdFilter().filter(record)
        line = json.loads(logs.JsonFormatter().format(record))
    finally:
        logs.request_id.reset(token)
    assert line["message"] == "closed 2026-10" and line["request_id"] == "req-9" and line["period_id"] == 4


# --- in-region AI gateway ----------------------------------------------------------------

def test_bedrock_runs_in_the_configured_region(monkeypatch):
    monkeypatch.setattr(config.settings, "LLM_PROVIDER", "bedrock")
    monkeypatch.setattr(config.settings, "LLM_REGION", "ap-southeast-2")
    monkeypatch.setattr(config.settings, "LLM_BASE_URL", "")
    monkeypatch.setattr(config.settings, "LLM_API_KEY", "bedrock-api-key")
    assert str(llm.build_client().base_url).startswith("https://bedrock-runtime.ap-southeast-2.amazonaws.com/openai/v1")
    assert llm.is_configured() and llm.describe()["region"] == "ap-southeast-2"
    assert any("needs LLM_REGION" in p for p in check_settings(_settings(LLM_PROVIDER="bedrock", LLM_REGION="")))


def test_the_model_must_run_where_the_data_lives():
    base = {**PRIVATE_OK, "DATA_REGIONS": ["australiaeast", "ap-southeast-2"]}
    assert any("must say where the AI model runs" in p for p in check_settings(_settings(**base, LLM_REGION="")))
    assert any("outside DATA_REGIONS" in p for p in check_settings(_settings(**base, LLM_REGION="us-east-1")))
    assert check_settings(_settings(**base, LLM_REGION="australiaeast")) == []
    bedrock = {**base, "LLM_PROVIDER": "bedrock", "LLM_BASE_URL": "", "LLM_REGION": "ap-southeast-2"}
    assert any("bedrock-runtime.ap-southeast-2.amazonaws.com isn't in EGRESS_ALLOWLIST" in p
               for p in check_settings(_settings(**bedrock)))
    ok = {**bedrock, "EGRESS_ALLOWLIST": ["bedrock-runtime.ap-southeast-2.amazonaws.com"]}
    assert check_settings(_settings(**ok)) == []
    assert check_settings(_settings(**{**base, "LLM_PROVIDER": "disabled", "LLM_REGION": ""})) == []


# --- the database URL: driver, not luck --------------------------------------
# A bare postgresql:// URL leaves the DBAPI to SQLAlchemy's default, and that
# default changed in SQLAlchemy 2.1 from psycopg2 to psycopg (v3). We ship
# psycopg2-binary, so an unbounded install resolved to 2.1 on Render and the
# service died inside `alembic upgrade head`:
#   ModuleNotFoundError: No module named 'psycopg'
# These tests pin the rule that replaced that coincidence.

def test_a_bare_postgresql_url_names_psycopg2():
    assert config._db_url("postgresql://u:p@h/db") == "postgresql+psycopg2://u:p@h/db"


def test_a_render_style_postgres_url_is_normalised_and_gets_the_driver():
    # Render, Heroku and Supabase hand out postgres://, which SQLAlchemy has
    # not accepted since 1.4.
    assert config._db_url("postgres://u:p@h/db") == "postgresql+psycopg2://u:p@h/db"


def test_a_url_that_already_names_a_driver_is_left_alone():
    for url in ("postgresql+psycopg2://u:p@h/db", "postgresql+asyncpg://u:p@h/db",
                "mysql+pymysql://u:p@h/db"):
        assert config._db_url(url) == url


def test_sqlite_is_untouched():
    # check_settings keys off the sqlite prefix, so this must not drift.
    assert config._db_url("sqlite:///./sidwell.db") == "sqlite:///./sidwell.db"
    assert check_settings(_settings(
        ENVIRONMENT="production", AUTH_OPTIONAL=False, APP_SECRET_KEY="k" * 44,
        APP_DATABASE_URL=config._db_url("sqlite:///./sidwell.db"),
    )) == ["APP_DATABASE_URL points at SQLite; use PostgreSQL."]


def test_the_engine_and_alembic_agree_on_the_driver():
    # alembic/env.py sets sqlalchemy.url from settings.APP_DATABASE_URL, and
    # session.py builds the engine from the same value. If only one of them
    # were normalised, migrations and the app would use different DBAPIs.
    from app.db import session
    assert session._normalize("postgres://u:p@h/db") == config._db_url("postgres://u:p@h/db")


def test_the_query_string_survives_normalisation():
    # Neon's string carries sslmode and channel_binding; losing them would
    # turn a TLS-required connection into a plaintext attempt.
    url = "postgres://u:p@ep-x.aws.neon.tech/neondb?sslmode=require&channel_binding=require"
    assert config._db_url(url) == (
        "postgresql+psycopg2://u:p@ep-x.aws.neon.tech/neondb"
        "?sslmode=require&channel_binding=require"
    )


# --- is the AI model actually usable? ----------------------------------------
# `configured` only means a key is present. A revoked OpenRouter key is
# well-formed and reads as healthy right up until a user asks a question and
# the provider answers `401 {"message": "User not found."}`. These tests cover
# the check that closes that gap -- and the limits that keep it from being a
# way to spend the deployment's credits from an unauthenticated endpoint.

class _Boom:
    """A client whose one call raises, counting how often it was called."""

    def __init__(self, exc):
        self.exc, self.calls = exc, 0

    @property
    def chat(self):
        return self

    @property
    def completions(self):
        return self

    def create(self, **kwargs):
        self.calls += 1
        raise self.exc


class _Fine(_Boom):
    def __init__(self):
        super().__init__(None)

    def create(self, **kwargs):
        self.calls += 1
        return object()


def _fresh_verify(monkeypatch, client):
    """A clean verification cache pointed at `client`."""
    monkeypatch.setattr(config.settings, "LLM_PROVIDER", "openrouter")
    monkeypatch.setattr(config.settings, "LLM_API_KEY", "test-key")
    monkeypatch.setattr(llm, "client", client)
    monkeypatch.setitem(llm._verify_state, "checked_at", None)
    monkeypatch.setitem(llm._verify_state, "status", "unverified")
    monkeypatch.setitem(llm._verify_state, "detail", None)
    monkeypatch.setitem(llm._verify_state, "model", None)
    return client


def _http_error(name, status):
    """An exception shaped like the OpenAI SDK's, by name and status_code."""
    exc = type(name, (Exception,), {})("upstream said no")
    exc.status_code = status
    return exc


def test_a_model_that_has_not_been_checked_reports_unverified_and_calls_nothing(monkeypatch):
    c = _fresh_verify(monkeypatch, _Fine())
    assert llm.describe()["verified"]["status"] == "unverified"
    # The whole point: describing the deployment must not cost a request.
    assert c.calls == 0


def test_a_working_model_verifies_ok(monkeypatch):
    c = _fresh_verify(monkeypatch, _Fine())
    v = llm.describe(verify=True)["verified"]
    assert v["status"] == "ok" and v["detail"] is None and c.calls == 1


def test_a_revoked_key_is_reported_as_unauthorized_with_something_to_do(monkeypatch):
    c = _fresh_verify(monkeypatch, _Boom(_http_error("AuthenticationError", 401)))
    v = llm.describe(verify=True)["verified"]
    assert v["status"] == "unauthorized"
    assert "revoked" in v["detail"] and "restart" in v["detail"]
    assert c.calls == 1


@pytest.mark.parametrize("name,status,expected", [
    ("AuthenticationError", 401, "unauthorized"),
    ("PermissionDeniedError", 403, "unauthorized"),
    ("NotFoundError", 404, "model_unavailable"),
    # 402 is the only status that cannot be cleared by waiting, so it must not
    # be folded into rate_limited: the two call for opposite advice.
    ("PaymentRequiredError", 402, "insufficient_credit"),
    ("RateLimitError", 429, "rate_limited"),
    ("APIConnectionError", None, "unreachable"),
    ("APITimeoutError", None, "unreachable"),
    ("InternalServerError", 500, "error"),
])
def test_each_failure_is_told_apart(monkeypatch, name, status, expected):
    _fresh_verify(monkeypatch, _Boom(_http_error(name, status)))
    assert llm.describe(verify=True)["verified"]["status"] == expected


def test_the_check_reserves_what_a_real_answer_reserves(monkeypatch):
    """A one-token probe cannot detect an exhausted account.

    OpenRouter prices a request against its whole reserved output budget, so
    `max_tokens=1` stayed affordable at a balance where every real request
    was refused with 402. Production reported "ok" while the app could not
    answer a single question. The probe now reserves the explainer's own
    ceiling, so what it proves is what the next real call needs.
    """
    class _Recorder:
        def __init__(self):
            self.kwargs = None
            self.chat = self
            self.completions = self

        def create(self, **kwargs):
            self.kwargs = kwargs
            return object()

    rec = _Recorder()
    _fresh_verify(monkeypatch, rec)
    assert llm.describe(verify=True)["verified"]["status"] == "ok"
    assert rec.kwargs["max_tokens"] == config.settings.LLM_EXPLAINER_MAX_TOKENS
    assert rec.kwargs["max_tokens"] > 1


def test_out_of_credit_does_not_invite_a_retry(monkeypatch):
    """The failure the live app actually hit: a 402 from the provider.

    Retrying a 402 can never succeed, so the chat endpoint must not answer
    with "try again in a moment". It passes 402 through, which also makes the
    streaming path's `retryable = status >= 500` come out false by itself.
    """
    from app.api import chat

    err = chat._orchestration_http_error(_http_error("PaymentRequiredError", 402))
    assert err.status_code == 402
    assert "try again" not in err.detail.lower()
    assert "credit" in err.detail.lower()

    other = chat._orchestration_http_error(RuntimeError("something else"))
    assert other.status_code == 502 and "try again" in other.detail.lower()


def test_the_providers_own_message_never_reaches_the_response(monkeypatch, caplog):
    # Same rule as _database_status: a health endpoint is reachable by more
    # people than the logs are, and upstream errors can echo request details.
    _fresh_verify(monkeypatch, _Boom(_http_error("AuthenticationError", 401)))
    with caplog.at_level(logging.ERROR, logger="sidwell.llm"):
        v = llm.describe(verify=True)["verified"]
    assert "upstream said no" not in str(v)
    assert "upstream said no" in caplog.text


def test_the_check_is_cached_so_an_open_endpoint_cannot_burn_credits(monkeypatch):
    c = _fresh_verify(monkeypatch, _Fine())
    for _ in range(25):
        llm.describe(verify=True)
    # 25 requests, one upstream call: the TTL, not the caller, decides.
    assert c.calls == 1


def test_a_stale_verdict_is_rechecked(monkeypatch):
    c = _fresh_verify(monkeypatch, _Fine())
    llm.describe(verify=True)
    assert c.calls == 1
    monkeypatch.setattr(config.settings, "LLM_VERIFY_TTL_SECONDS", 0)
    llm.describe(verify=True)
    assert c.calls == 2


def test_age_is_never_negative(monkeypatch):
    # The check takes time, so a `now` captured before it ran would make the
    # reported age negative.
    _fresh_verify(monkeypatch, _Fine())
    assert llm.describe(verify=True)["verified"]["age_seconds"] >= 0


def test_a_deliberately_disabled_model_is_not_a_failure(monkeypatch):
    _fresh_verify(monkeypatch, _Fine())
    monkeypatch.setattr(config.settings, "LLM_PROVIDER", "disabled")
    v = llm.describe(verify=True)["verified"]
    assert v["status"] == "disabled"


def test_health_reports_a_dead_key_as_degraded(authed_client, make_org_owner, monkeypatch):
    api = authed_client(make_org_owner())

    # Nothing checked yet: not a failure, and nothing is called.
    c = _fresh_verify(monkeypatch, _Fine())
    body = api.get("/api/health").json()
    assert body["llm"]["verified"]["status"] == "unverified"
    assert body["status"] == "ok" and c.calls == 0

    # A provider that refuses us is degraded, not ok -- the point of the whole
    # change. Before it, a revoked key read as healthy until a user asked a
    # question and got a refusal.
    _fresh_verify(monkeypatch, _Boom(_http_error("AuthenticationError", 401)))
    body = api.get("/api/health?verify_ai=true").json()
    assert body["llm"]["verified"]["status"] == "unauthorized"
    assert body["status"] == "degraded"

    # And the key is still never in the response.
    assert "key" not in json.dumps(body["llm"]).lower() or "API key" in json.dumps(body["llm"])


def test_health_does_not_degrade_for_a_model_turned_off_on_purpose(
    authed_client, make_org_owner, monkeypatch
):
    api = authed_client(make_org_owner())
    _fresh_verify(monkeypatch, _Fine())
    monkeypatch.setattr(config.settings, "LLM_PROVIDER", "disabled")
    body = api.get("/api/health?verify_ai=true").json()
    assert body["llm"]["verified"]["status"] == "disabled"
    assert body["status"] == "ok"


@pytest.mark.parametrize("env,expected", [
    ({}, "local"),
    ({"RENDER_GIT_COMMIT": "abcdef1234567890"}, "abcdef123456"),
    # The case that was broken in production: the image defines the variable
    # but leaves it empty, so the platform's commit must still win.
    ({"SIDWELL_BUILD": "", "RENDER_GIT_COMMIT": "abcdef1234567890"}, "abcdef123456"),
    ({"SIDWELL_BUILD": "deadbeefcafe", "RENDER_GIT_COMMIT": "abcdef1234567890"}, "deadbeefcafe"),
])
def test_health_reports_the_commit_that_is_answering(monkeypatch, env, expected):
    """Every deployed image said "build": "local".

    main.py read os.getenv("SIDWELL_BUILD", os.getenv("RENDER_GIT_COMMIT")),
    and the Dockerfile always defines SIDWELL_BUILD -- so the fallback was
    unreachable and no deploy could be identified from outside. During a
    release that is the one question worth asking.
    """
    import os as _os
    from fastapi.testclient import TestClient
    from app.main import app

    for key in ("SIDWELL_BUILD", "RENDER_GIT_COMMIT"):
        monkeypatch.delenv(key, raising=False)
    for key, value in env.items():
        monkeypatch.setenv(key, value)

    with TestClient(app) as c:
        assert c.get("/api/health").json()["build"] == expected

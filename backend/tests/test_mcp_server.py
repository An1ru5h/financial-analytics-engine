"""Tests for the per-DataSource MCP tool server (app/connectors/mcp_server.py)
and its HTTP bridge (app/api/mcp.py) -- see also app/api/sources.py's
`enable_mcp` flag on POST /api/sources.
"""
import asyncio
import os
import tempfile
import time

import pytest
from sqlalchemy import create_engine, text

from app.connectors.mcp_server import (
    TOOL_NAMES,
    build_mcp_server,
    call_tool,
    get_session,
    revoke_session,
    spawn_mcp_server,
)
from app.connectors.sqlalchemy_connector import SQLAlchemyConnector
from mcp.server.mcpserver.exceptions import ToolError


class FakeDataSource:
    """Stand-in for models.DataSource -- only the fields mcp_server touches."""

    def __init__(self, id=1, org_id=1, kind="sqlite"):
        self.id = id
        self.org_id = org_id
        self.kind = kind
        self.config_json = {}
        self.secret_ciphertext = None


@pytest.fixture
def sqlite_connector():
    fd, path = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    eng = create_engine(f"sqlite:///{path}")
    with eng.begin() as c:
        c.execute(text("CREATE TABLE widgets (id INTEGER, name TEXT)"))
        for i in range(5):
            c.execute(text("INSERT INTO widgets VALUES (:i, :n)"), {"i": i, "n": f"w{i}"})
    connector = SQLAlchemyConnector("sqlite", {"database": path}, None)
    yield connector
    eng.dispose()
    if connector._engine is not None:
        connector._engine.dispose()
    try:
        os.remove(path)
    except (PermissionError, OSError):
        pass


# -- build_mcp_server ---------------------------------------------------
#
# No pytest-asyncio in this project yet, so async calls are driven with a
# plain asyncio.run() from ordinary (sync) test functions rather than adding
# a new test-only dependency for three tools' worth of coverage.


def test_build_mcp_server_registers_exactly_the_expected_tools(sqlite_connector):
    server = build_mcp_server(FakeDataSource(), connector=sqlite_connector)
    tools = asyncio.run(server.list_tools())
    assert {t.name for t in tools} == set(TOOL_NAMES)


def test_test_connection_tool(sqlite_connector):
    server = build_mcp_server(FakeDataSource(), connector=sqlite_connector)
    result = asyncio.run(call_tool(_Session(server), "test_connection"))
    assert result["success"] is True


def test_list_tables_tool(sqlite_connector):
    server = build_mcp_server(FakeDataSource(), connector=sqlite_connector)
    result = asyncio.run(call_tool(_Session(server), "list_tables"))
    assert any(t["name"] == "widgets" for t in result["tables"])


def test_query_tool_returns_rows(sqlite_connector):
    server = build_mcp_server(FakeDataSource(), connector=sqlite_connector)
    result = asyncio.run(call_tool(_Session(server), "query", {"sql": "SELECT * FROM widgets"}))
    assert result["row_count"] == 5
    assert {r["name"] for r in result["rows"]} == {f"w{i}" for i in range(5)}


def test_query_tool_caps_rows_at_limit(sqlite_connector):
    server = build_mcp_server(FakeDataSource(), connector=sqlite_connector)
    result = asyncio.run(
        call_tool(_Session(server), "query", {"sql": "SELECT * FROM widgets", "limit": 2})
    )
    assert result["row_count"] == 2


def test_query_tool_rejects_non_select(sqlite_connector):
    server = build_mcp_server(FakeDataSource(), connector=sqlite_connector)
    with pytest.raises(ToolError):
        asyncio.run(call_tool(_Session(server), "query", {"sql": "DELETE FROM widgets"}))


def test_query_tool_rejects_smuggled_write_keyword(sqlite_connector):
    server = build_mcp_server(FakeDataSource(), connector=sqlite_connector)
    with pytest.raises(ToolError):
        asyncio.run(call_tool(_Session(server), "query", {"sql": "SELECT 1; DROP TABLE widgets;"}))


def test_query_tool_rejects_bad_sql(sqlite_connector):
    server = build_mcp_server(FakeDataSource(), connector=sqlite_connector)
    with pytest.raises(ToolError):
        asyncio.run(
            call_tool(_Session(server), "query", {"sql": "SELECT * FROM nope_this_table_doesnt_exist"})
        )


def test_read_table_tool_returns_rows(sqlite_connector):
    server = build_mcp_server(FakeDataSource(), connector=sqlite_connector)
    result = asyncio.run(call_tool(_Session(server), "read_table", {"table": "widgets"}))
    assert result["row_count"] == 5
    assert {r["name"] for r in result["rows"]} == {f"w{i}" for i in range(5)}


def test_read_table_tool_caps_rows_at_limit(sqlite_connector):
    server = build_mcp_server(FakeDataSource(), connector=sqlite_connector)
    result = asyncio.run(call_tool(_Session(server), "read_table", {"table": "widgets", "limit": 2}))
    assert result["row_count"] == 2


def test_read_table_tool_rejects_unknown_table(sqlite_connector):
    server = build_mcp_server(FakeDataSource(), connector=sqlite_connector)
    with pytest.raises(ToolError):
        asyncio.run(call_tool(_Session(server), "read_table", {"table": "no_such_table"}))


def test_read_table_tool_works_for_a_non_sql_connector_where_query_cannot():
    """The reason read_table exists: QuickBooks (and anything else without a
    real SQL engine) can't use `query` at all -- read_table is the only read
    path for it. Mocks Intuit's HTTP calls; see test_quickbooks_connector.py."""
    from datetime import datetime, timedelta
    from unittest.mock import MagicMock, patch

    from app.connectors.quickbooks_connector import QuickBooksConnector

    qbo = QuickBooksConnector(
        data_source_id=1,
        org_id=1,
        realm_id="123",
        environment="sandbox",
        access_token="tok",
        refresh_token="refresh",
        access_token_expires_at=datetime.utcnow() + timedelta(hours=1),
    )
    server = build_mcp_server(FakeDataSource(kind="quickbooks"), connector=qbo)

    with pytest.raises(ToolError, match="do not support direct SQL query"):
        asyncio.run(call_tool(_Session(server), "query", {"sql": "SELECT * FROM accounts"}))

    with patch("app.connectors.quickbooks_connector.requests.get") as mock_get:
        mock_get.return_value = MagicMock(
            status_code=200,
            json=lambda: {"QueryResponse": {"Account": [{"Id": "1", "Name": "Checking"}]}},
        )
        result = asyncio.run(call_tool(_Session(server), "read_table", {"table": "accounts"}))
    assert result["row_count"] == 1
    assert result["rows"][0]["name"] == "Checking"


class _Session:
    """Minimal stand-in for MCPSession -- call_tool() only reads `.server`."""

    def __init__(self, server):
        self.server = server


# -- spawn_mcp_server / get_session lifecycle ----------------------------


def test_spawn_mcp_server_creates_a_retrievable_session():
    src = FakeDataSource(id=42, org_id=7, kind="sample")
    session = spawn_mcp_server(src)
    try:
        assert session.token
        assert session.org_id == 7
        assert session.source_id == 42
        assert get_session(session.token) is session
    finally:
        revoke_session(session.token)


def test_get_session_returns_none_for_unknown_token():
    assert get_session("not-a-real-token") is None


def test_get_session_evicts_expired_sessions():
    src = FakeDataSource(id=1, org_id=1, kind="sample")
    session = spawn_mcp_server(src)
    session.created_at = time.time() - 999999  # force expiry
    assert get_session(session.token) is None
    assert get_session(session.token) is None  # stays gone, not re-added


def test_revoke_session_removes_it():
    src = FakeDataSource(id=1, org_id=1, kind="sample")
    session = spawn_mcp_server(src)
    revoke_session(session.token)
    assert get_session(session.token) is None


# -- HTTP bridge: POST /api/sources (enable_mcp) + /api/mcp/{token} -----


def test_create_source_without_enable_mcp_has_no_mcp_block(monkeypatch, make_org_owner, authed_client):
    _patch_get_connector(monkeypatch)
    owner = make_org_owner()
    api = authed_client(owner)
    resp = api.post(
        "/api/sources",
        json={
            "name": "No MCP",
            "kind": "postgres",
            "config": {"host": "db.internal", "database": "app", "username": "u"},
            "password": "pw",
        },
    )
    assert resp.status_code == 200
    assert "mcp" not in resp.json()


def test_create_source_with_enable_mcp_spawns_a_working_session(
    monkeypatch, make_org_owner, authed_client
):
    _patch_get_connector(monkeypatch)
    owner = make_org_owner()
    api = authed_client(owner)

    resp = api.post(
        "/api/sources",
        json={
            "name": "With MCP",
            "kind": "postgres",
            "config": {"host": "db.internal", "database": "app", "username": "u"},
            "password": "pw",
            "enable_mcp": True,
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["mcp"]["session_token"]
    assert set(body["mcp"]["tools"]) == set(TOOL_NAMES)
    token = body["mcp"]["session_token"]

    tools_resp = api.get(f"/api/mcp/{token}/tools")
    assert tools_resp.status_code == 200
    assert {t["name"] for t in tools_resp.json()} == set(TOOL_NAMES)

    call_resp = api.post(f"/api/mcp/{token}/call", json={"tool": "list_tables", "arguments": {}})
    assert call_resp.status_code == 200
    tables = call_resp.json()["result"]["tables"]
    assert any(t["name"] == "transactions" for t in tables)


def test_mcp_call_rejects_unknown_tool(monkeypatch, make_org_owner, authed_client):
    _patch_get_connector(monkeypatch)
    owner = make_org_owner()
    api = authed_client(owner)
    src = api.post(
        "/api/sources",
        json={
            "name": "Unknown Tool Source",
            "kind": "postgres",
            "config": {"host": "db.internal", "database": "app", "username": "u"},
            "password": "pw",
            "enable_mcp": True,
        },
    ).json()
    token = src["mcp"]["session_token"]

    resp = api.post(f"/api/mcp/{token}/call", json={"tool": "drop_everything", "arguments": {}})
    assert resp.status_code == 400


def test_mcp_call_rejects_write_query_via_http(monkeypatch, make_org_owner, authed_client):
    _patch_get_connector(monkeypatch)
    owner = make_org_owner()
    api = authed_client(owner)
    src = api.post(
        "/api/sources",
        json={
            "name": "Write Rejected Source",
            "kind": "postgres",
            "config": {"host": "db.internal", "database": "app", "username": "u"},
            "password": "pw",
            "enable_mcp": True,
        },
    ).json()
    token = src["mcp"]["session_token"]

    resp = api.post(
        f"/api/mcp/{token}/call",
        json={"tool": "query", "arguments": {"sql": "DELETE FROM transactions"}},
    )
    assert resp.status_code == 400


def test_mcp_endpoints_404_for_unknown_session_token():
    from fastapi.testclient import TestClient

    from app.main import app

    client = TestClient(app)
    assert client.get("/api/mcp/not-a-real-token/tools").status_code == 404
    assert (
        client.post("/api/mcp/not-a-real-token/call", json={"tool": "list_tables"}).status_code == 404
    )


def _patch_get_connector(monkeypatch):
    """POST /api/sources only accepts kind='postgres'/'mysql', but there's no
    live Postgres/MySQL in CI -- swap in the always-available SampleConnector
    so create_source's own test_connection() call and any MCP tool calls
    against the spawned session hit the seeded app-state DB instead."""
    import app.api.sources as sources_module
    import app.connectors.mcp_server as mcp_server_module
    from app.connectors.sample_connector import SampleConnector

    monkeypatch.setattr(sources_module, "get_connector", lambda src: SampleConnector())
    monkeypatch.setattr(mcp_server_module, "get_connector", lambda src: SampleConnector())

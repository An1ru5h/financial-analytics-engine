"""MCP (Model Context Protocol) server wrapper around a single customer
SourceConnector.

Exposes a minimal, read-only tool surface -- test_connection, list_tables,
query, read_table -- so an MCP client (eventually a customer-side data
agent) can talk to one data source directly, without going through the
chat/analysis pipeline. `query` only works against a SQL-backed connector
(one with a real sa_engine()); `read_table` is the universal fallback that
works against any connector, including non-SQL ones like QuickBooks. Each
spawned server is scoped to exactly one DataSource and lives only in this
process's memory for the life of its session.

This wraps mcp.server.MCPServer's tool registry and in-process call_tool()
dispatch. It does not stand up the wire-level stdio/HTTP transport an
external agent process would speak to -- see app/api/mcp.py, which bridges
an authenticated HTTP request straight to call_tool() for that reason.
"""
from __future__ import annotations

import json
import re
import secrets
import time
from dataclasses import dataclass, field
from typing import Any, Dict, Optional

from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from sqlalchemy import text

from app.connectors.base import SourceConnector
from app.connectors.factory import get_connector
from app.db import models

# Sessions are cheap to re-spawn (POST /api/sources with enable_mcp again),
# so there's no reason to let one outlive a normal work session.
SESSION_TTL_SECONDS = 60 * 60
MAX_QUERY_ROWS = 500

_READ_ONLY_PREFIX = re.compile(r"^\s*(select|with)\b", re.IGNORECASE)
_FORBIDDEN_KEYWORDS = re.compile(
    r"\b(insert|update|delete|drop|alter|truncate|grant|revoke|create|attach|pragma|vacuum)\b",
    re.IGNORECASE,
)

TOOL_NAMES = ("test_connection", "list_tables", "query", "read_table")


def build_mcp_server(
    data_source: models.DataSource, connector: Optional[SourceConnector] = None
) -> MCPServer:
    """Build an MCPServer exposing exactly one data source, read-only."""
    connector = connector or get_connector(data_source)
    server: MCPServer = MCPServer(name=f"sidwell-source-{data_source.id}")

    @server.tool()
    def test_connection() -> dict:
        """Check whether the underlying data source is reachable."""
        return connector.test_connection().as_dict()

    @server.tool()
    def list_tables() -> dict:
        """List the tables and views visible on this data source."""
        # A bare list return isn't eligible for structured output and gets
        # encoded as one content block per item -- indistinguishable on the
        # wire from a single dict result when there's exactly one table.
        # Wrapping in an object keeps the encoding (and decoding in
        # call_tool()) uniform with the other two tools.
        return {"tables": [t.as_dict() for t in connector.list_tables()]}

    @server.tool()
    def query(sql: str, limit: int = 100) -> dict:
        """Run a read-only SELECT and return up to `limit` rows.

        Only SELECT/WITH statements are accepted; anything else -- or a
        statement that smuggles a write keyword in (e.g. a CTE feeding an
        UPDATE) -- is rejected before it reaches the database.
        """
        if not _READ_ONLY_PREFIX.match(sql) or _FORBIDDEN_KEYWORDS.search(sql):
            raise ToolError("Only read-only SELECT statements are allowed.")
        eng = connector.sa_engine()
        if eng is None:
            raise ToolError(f"'{connector.kind}' sources do not support direct SQL query.")
        capped = max(1, min(int(limit), MAX_QUERY_ROWS))
        # Wrapping (rather than trusting a caller-supplied LIMIT/OFFSET) keeps
        # the row cap authoritative regardless of what the inner SQL does.
        wrapped = f"SELECT * FROM ({sql.rstrip().rstrip(';')}) AS _sidwell_mcp_query LIMIT :_limit"
        try:
            with eng.connect() as conn:
                result = conn.execute(text(wrapped), {"_limit": capped})
                rows = [dict(r._mapping) for r in result]
        except Exception as e:
            raise ToolError(f"Query failed: {e}") from e
        return {"rows": rows, "row_count": len(rows)}

    @server.tool()
    def read_table(table: str, limit: int = 100) -> dict:
        """Read up to `limit` rows from one of this source's tables.

        Unlike `query`, this works for every connector -- including ones with
        no SQL surface at all, like QuickBooks. `list_tables` names what's
        available; for a SQL-backed source, `query` is more flexible, but
        this is the only read path for a non-SQL one.
        """
        capped = max(1, min(int(limit), MAX_QUERY_ROWS))
        try:
            df = connector.read_table(table, limit=capped)
        except Exception as e:
            raise ToolError(f"Read failed: {e}") from e
        rows = df.to_dicts() if df.height else []
        return {"rows": rows, "row_count": len(rows)}

    return server


@dataclass
class MCPSession:
    """One live MCP server bound to one DataSource, addressed by an opaque token."""

    token: str
    org_id: int
    source_id: int
    server: MCPServer
    created_at: float = field(default_factory=time.time)

    def is_expired(self) -> bool:
        return time.time() - self.created_at > SESSION_TTL_SECONDS


# In-memory only: a session is a handle to a live connector, not durable
# state, and does not survive a process restart. Callers re-spawn as needed.
_SESSIONS: Dict[str, MCPSession] = {}


def spawn_mcp_server(data_source: models.DataSource) -> MCPSession:
    """Build a fresh MCP server for one DataSource and register a session token."""
    session = MCPSession(
        token=secrets.token_urlsafe(32),
        org_id=data_source.org_id,
        source_id=data_source.id,
        server=build_mcp_server(data_source),
    )
    _SESSIONS[session.token] = session
    return session


def get_session(token: str) -> Optional[MCPSession]:
    session = _SESSIONS.get(token)
    if session is None:
        return None
    if session.is_expired():
        _SESSIONS.pop(token, None)
        return None
    return session


def revoke_session(token: str) -> None:
    _SESSIONS.pop(token, None)


async def call_tool(session: MCPSession, name: str, arguments: Optional[dict] = None) -> Any:
    """Invoke one tool on a session's server and return its decoded result.

    All three tools return a single JSON object, so -- whether or not this
    SDK version populates `structured_content` for a bare `dict` return
    annotation -- the result is always exactly one content block to decode.

    Raises ToolError for anticipated failures (bad SQL, unsupported source,
    unknown tool/arguments) -- callers should map that to a 4xx, not a 500.
    """
    result = await session.server.call_tool(name, arguments or {})
    if result.is_error:
        message = result.content[0].text if result.content else "Tool call failed."
        raise ToolError(message)
    if result.structured_content is not None:
        return result.structured_content
    if not result.content:
        return None
    text_block = getattr(result.content[0], "text", None)
    if text_block is None:
        return None
    try:
        return json.loads(text_block)
    except (ValueError, TypeError):
        return text_block

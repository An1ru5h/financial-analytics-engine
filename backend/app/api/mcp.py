"""HTTP bridge for the per-DataSource MCP tool servers built in
app/connectors/mcp_server.py.

A real external MCP client speaks stdio or the MCP StreamableHTTP wire
protocol. This router is a smaller, in-process bridge: it authenticates a
request by the opaque session token minted in POST /api/sources (see
mcp_server.spawn_mcp_server) and dispatches straight into
MCPServer.list_tools() / call_tool() -- no separate transport or connection
lifecycle to manage. The session token is the only credential; possession of
it is enough, same as a share link.
"""
from typing import Any, Dict, Optional

from fastapi import APIRouter, HTTPException
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import BaseModel

from app.connectors.mcp_server import TOOL_NAMES, call_tool, get_session

router = APIRouter(prefix="/api/mcp", tags=["mcp"])


class ToolCallRequest(BaseModel):
    tool: str
    arguments: Optional[Dict[str, Any]] = None


def _require_session(token: str):
    session = get_session(token)
    if session is None:
        raise HTTPException(status_code=404, detail="MCP session not found or expired.")
    return session


@router.get("/{token}/tools")
async def list_tools(token: str):
    session = _require_session(token)
    tools = await session.server.list_tools()
    return [
        {"name": t.name, "description": t.description, "input_schema": t.input_schema}
        for t in tools
    ]


@router.post("/{token}/call")
async def call(token: str, req: ToolCallRequest):
    session = _require_session(token)
    if req.tool not in TOOL_NAMES:
        raise HTTPException(
            status_code=400, detail=f"Unknown tool '{req.tool}'. Available: {list(TOOL_NAMES)}"
        )
    try:
        result = await call_tool(session, req.tool, req.arguments)
    except ToolError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return {"result": result}

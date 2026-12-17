"""
EngramVault — Agent API Engine & Model Context Protocol (MCP) Server (Issue #11 / #8).

Supports:
1. In-process execution for FastAPI endpoints (`/api/v1/agent/*` and `POST /mcp` Streamable HTTP / SSE)
2. Standalone `stdio` MCP Server (`python -m engramvault.mcp_server`) that proxies to `ENGRAMVAULT_API_URL`
   (`http://localhost:5006`) with automatic local database fallback.
"""

import json
import os
import sys
from typing import Any, Dict, Optional

import httpx

from engramvault.config import DEFAULT_DB_PATH
from engramvault.db.engine import Database
from engramvault.knowledge.query_planner import QueryPlanner
from engramvault.mcp.builders import build_agent_conversation_response, build_agent_search_response
from engramvault.mcp.handlers import handle_mcp_tool_call
from engramvault.mcp.schemas import MCP_INSTRUCTIONS, MCP_SERVER_INFO, MCP_TOOLS_SCHEMA

DEFAULT_REMOTE_URL = (
    os.environ.get("ENGRAMVAULT_API_URL")
    or os.environ.get("MEMORIA_API_URL")
    or os.environ.get("MEMORIA_PUBLIC_URL")
    or "http://localhost:8080"
).rstrip("/")


def handle_mcp_jsonrpc(
    payload: Dict[str, Any],
    db: Database,
    planner: QueryPlanner,
    base_url: str = DEFAULT_REMOTE_URL,
) -> Optional[Dict[str, Any]]:
    """Processes a single MCP JSON-RPC 2.0 request and returns the JSON-RPC 2.0 response dict."""
    method = payload.get("method", "")
    req_id = payload.get("id")
    params = payload.get("params") or {}

    if req_id is None and method.startswith("notifications/"):
        return None

    if method == "initialize":
        client_proto = params.get("protocolVersion", "2024-11-05")
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "protocolVersion": client_proto,
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": MCP_SERVER_INFO,
                "instructions": MCP_INSTRUCTIONS,
            },
        }

    if method == "ping":
        return {"jsonrpc": "2.0", "id": req_id, "result": {}}

    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": req_id, "result": {"tools": MCP_TOOLS_SCHEMA}}

    if method == "tools/call":
        call_result = handle_mcp_tool_call(
            name=params.get("name", ""),
            arguments=params.get("arguments") or {},
            db=db,
            planner=planner,
            base_url=base_url,
        )
        return {"jsonrpc": "2.0", "id": req_id, "result": call_result}

    return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32601, "message": f"Method not found: {method}"}}


def _forward_to_remote_mcp(
    payload: Dict[str, Any],
    remote_url: str,
    api_token: Optional[str] = None,
) -> Optional[Dict[str, Any]]:
    """Forwards an MCP JSON-RPC request to the remote container (`http://localhost:5006/mcp`)."""
    headers = {"Content-Type": "application/json", "Accept": "application/json"}
    token = api_token or os.environ.get("ENGRAMVAULT_API_TOKEN") or os.environ.get("MEMORIA_API_TOKEN")
    if token:
        headers["Authorization"] = f"Bearer {token}"

    resp = httpx.post(
        f"{remote_url}/mcp",
        json=payload,
        headers=headers,
        timeout=25.0,
    )
    resp.raise_for_status()
    raw = resp.text.strip()
    return json.loads(raw) if raw else None


def run_stdio_server():
    """Runs the MCP Server over stdio, forwarding to `MEMORIA_API_URL` (localhost:5006) with local SQLite fallback."""
    local_db: Optional[Database] = None
    local_planner: Optional[QueryPlanner] = None

    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            payload = json.loads(line)
        except Exception:
            continue

        try:
            resp = _forward_to_remote_mcp(payload, DEFAULT_REMOTE_URL)
        except Exception:
            if local_db is None:
                local_db = Database(DEFAULT_DB_PATH)
                local_planner = QueryPlanner(local_db)
            resp = handle_mcp_jsonrpc(payload, local_db, local_planner, base_url=DEFAULT_REMOTE_URL)

        if resp is not None:
            sys.stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
            sys.stdout.flush()


__all__ = [
    "DEFAULT_REMOTE_URL",
    "MCP_SERVER_INFO",
    "MCP_INSTRUCTIONS",
    "MCP_TOOLS_SCHEMA",
    "build_agent_search_response",
    "build_agent_conversation_response",
    "handle_mcp_tool_call",
    "handle_mcp_jsonrpc",
    "run_stdio_server",
]

if __name__ == "__main__":
    run_stdio_server()

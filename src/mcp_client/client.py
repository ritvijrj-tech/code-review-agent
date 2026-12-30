"""
A thin async context manager that spawns the GitHub MCP server as a
subprocess over stdio, performs the MCP handshake, and gives the caller a
simple `call(tool_name, **kwargs)` helper that returns already-parsed JSON
instead of raw MCP content blocks.

This is intentionally the only place in the codebase that knows about the
MCP wire protocol — everything above it (the agent) just calls
`await session.call("get_pull_request_files", repo=..., pr_number=...)` and
gets plain Python data back.
"""
import json
import sys
from contextlib import asynccontextmanager
from typing import Any, AsyncIterator

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


class MCPSession:
    def __init__(self, session: ClientSession):
        self._session = session

    async def call(self, tool_name: str, **kwargs) -> Any:
        """Call an MCP tool by name and return its result as parsed Python
        data (dict / list / str / etc.) rather than raw MCP content blocks.

        Prefers `structured_content` when the server populated it (this is
        the reliable path — the MCP SDK returns the exact Python value when
        a tool's return type is a parameterized type like Dict[str, Any] or
        List[Dict[str, Any]]). Falls back to parsing text content blocks for
        servers/tools that don't produce structured output: a tool that
        returns a bare, unparameterized `list` gets serialized as one text
        block PER ITEM rather than a single JSON array, so the multi-block
        branch below reassembles those into one list.
        """
        result = await self._session.call_tool(tool_name, arguments=kwargs)

        is_error = getattr(result, "is_error", getattr(result, "isError", False))
        if is_error:
            text = "; ".join(
                block.text for block in result.content if hasattr(block, "text")
            )
            raise RuntimeError(f"MCP tool '{tool_name}' failed: {text}")

        structured = getattr(result, "structured_content", None)
        if structured is not None:
            # Scalar/list/Optional returns come back wrapped as {"result": value};
            # dict-shaped returns come back as the dict itself.
            if isinstance(structured, dict) and set(structured.keys()) == {"result"}:
                return structured["result"]
            return structured

        texts = [block.text for block in result.content if hasattr(block, "text")]
        if not texts:
            return None
        if len(texts) == 1:
            try:
                return json.loads(texts[0])
            except (json.JSONDecodeError, ValueError):
                return texts[0]
        # Multiple blocks: a bare `list` return was split one item per block.
        items = []
        for t in texts:
            try:
                items.append(json.loads(t))
            except (json.JSONDecodeError, ValueError):
                items.append(t)
        return items

    async def list_tools(self):
        resp = await self._session.list_tools()
        return [t.name for t in resp.tools]


@asynccontextmanager
async def github_mcp_session() -> AsyncIterator[MCPSession]:
    """Spawn the GitHub MCP server as a subprocess and yield a connected,
    initialized session. Use as:

        async with github_mcp_session() as mcp:
            prs = await mcp.call("list_pull_requests", repo="owner/repo")
    """
    server_params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "src.mcp_server.github_server"],
    )
    async with stdio_client(server_params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            yield MCPSession(session)

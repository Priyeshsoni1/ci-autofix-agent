"""MCP client hub: connects to the MCP servers and exposes their tools to agents."""

from __future__ import annotations

import time
from contextlib import AsyncExitStack
from typing import Any

from mcp import Client

from app.llm.types import ToolSpec
from app.mcp_servers.servers import ToolContext, build_servers
from app.observability.audit import AuditLogger

MAX_TOOL_OUTPUT = 12_000


class MCPToolHub:
    def __init__(self, ctx: ToolContext, audit: AuditLogger | None = None,
                 servers: list[str] | None = None) -> None:
        self.ctx = ctx
        self.audit = audit
        self.server_names = servers
        self._stack = AsyncExitStack()
        self._clients: dict[str, Client] = {}
        self._tool_owner: dict[str, str] = {}
        self._specs: list[ToolSpec] = []

    async def __aenter__(self) -> "MCPToolHub":
        servers = build_servers(self.ctx)
        for name, srv in servers.items():
            if self.server_names and name not in self.server_names:
                continue
            client = await self._stack.enter_async_context(Client(srv))
            self._clients[name] = client
            listed = await client.list_tools()
            for t in listed.tools:
                self._tool_owner[t.name] = name
                self._specs.append(ToolSpec(name=t.name, description=t.description or "",
                                            parameters=t.input_schema or {"type": "object", "properties": {}}))
        return self

    async def __aexit__(self, *exc: Any) -> None:
        await self._stack.aclose()

    def tools(self, servers: list[str] | None = None) -> list[ToolSpec]:
        if not servers:
            return list(self._specs)
        return [t for t in self._specs if self._tool_owner.get(t.name) in servers]

    async def call(self, name: str, arguments: dict[str, Any]) -> tuple[str, bool]:
        owner = self._tool_owner.get(name)
        started = time.perf_counter()
        if owner is None:
            text, ok = f"ERROR: unknown tool '{name}'", False
        else:
            try:
                result = await self._clients[owner].call_tool(name, arguments or {})
                text = "\n".join(getattr(c, "text", "") for c in result.content if getattr(c, "text", None))
                ok = not result.is_error and not text.startswith("ERROR:")
            except Exception as e:  # noqa: BLE001
                text, ok = f"ERROR: tool call failed: {e}", False
        if len(text) > MAX_TOOL_OUTPUT:
            text = text[:MAX_TOOL_OUTPUT] + f"\n… [{len(text) - MAX_TOOL_OUTPUT} chars truncated]"
        latency = int((time.perf_counter() - started) * 1000)
        if self.audit:
            await self.audit.tool_call(f"{owner or '?'}.{name}", arguments, text, latency, ok)
        return text, ok

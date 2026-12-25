"""MCP sessions owned by the application, outside LangGraph state."""

import json
import re
from collections.abc import Iterable
from contextlib import AsyncExitStack
from datetime import timedelta

import httpx
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.client.streamable_http import streamable_http_client
from mcp.shared.exceptions import McpError
from mcp.types import Tool as RemoteTool
from pydantic import AnyUrl

from qtrade_agent.tools.registry import Tool, ToolRegistry


class MCPToolError(RuntimeError):
    """Remote failure. Server error bodies are not included in lifecycle events."""


def _adapter(
    session: ClientSession, server: str, remote: RemoteTool, *, write: bool, version: str
) -> Tool:
    async def call(arguments, operation_id):
        meta = {"qtrade/operation_id": operation_id} if operation_id else None
        try:
            result = await session.call_tool(remote.name, arguments, meta=meta)
        except McpError as exc:
            if exc.error.code in (408, -32001):
                raise TimeoutError("MCP request timed out") from None
            raise MCPToolError(f"MCP request failed ({exc.error.code})") from None
        if result.isError:
            raise MCPToolError(f"MCP tool failed: {server}/{remote.name}")
        if result.structuredContent is not None:
            return result.structuredContent
        if len(result.content) == 1 and result.content[0].type == "text":
            return result.content[0].text
        return [
            item.model_dump(mode="json", by_alias=True, exclude_none=True)
            for item in result.content
        ]

    return Tool(
        call,
        write=write,
        description=remote.description or remote.name,
        schema_json=json.dumps(remote.inputSchema, sort_keys=True),
        source=f"mcp:{server}:{version}:{remote.name}",
    )


async def _pages(method, field: str):
    cursor = None
    seen = set()
    while True:
        page = await method(cursor=cursor)
        for item in getattr(page, field):
            yield item
        cursor = page.nextCursor
        if not cursor:
            return
        if cursor in seen:
            raise ValueError("Repeated MCP pagination cursor")
        seen.add(cursor)


class MCPClientManager:
    """Connect sequentially in the owning task. Use the bound tools from any graph node."""

    def __init__(self, registry: ToolRegistry, *, timeout_seconds: float = 30):
        if timeout_seconds <= 0:
            raise ValueError("Expected a positive MCP timeout")
        self.registry = registry
        self.timeout = timedelta(seconds=timeout_seconds)
        self._sessions: dict[str, ClientSession] = {}
        self._stack: AsyncExitStack | None = None

    async def __aenter__(self):
        if self._stack is not None:
            raise RuntimeError("MCP manager already open")
        self._stack = AsyncExitStack()
        return self

    async def __aexit__(self, *exc):
        stack, self._stack = self._stack, None
        self._sessions.clear()
        await stack.aclose()

    async def connect_stdio(
        self,
        name: str,
        *,
        command: str,
        args: Iterable[str] = (),
        env: dict[str, str] | None = None,
        read_only: Iterable[str] = (),
        version: str = "1",
    ) -> tuple[str, ...]:
        params = StdioServerParameters(command=command, args=list(args), env=env)
        return await self._connect(name, stdio_client(params), read_only, version)

    async def connect_http(
        self,
        name: str,
        *,
        url: str,
        headers: dict[str, str] | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
        read_only: Iterable[str] = (),
        version: str = "1",
    ) -> tuple[str, ...]:
        client = httpx.AsyncClient(
            headers=headers, timeout=self.timeout.total_seconds(), transport=transport
        )
        return await self._connect(
            name, streamable_http_client(url, http_client=client), read_only, version, client
        )

    async def _connect(self, name, transport, read_only, version, client=None):
        if self._stack is None:
            raise RuntimeError("Use async with MCPClientManager(...)")
        if not re.fullmatch(r"[A-Za-z0-9_-]+", name) or name in self._sessions:
            raise ValueError("Invalid or duplicate MCP server name")
        if isinstance(read_only, str):
            raise TypeError("read_only must be a collection of remote tool names")
        trusted_reads = set(read_only)
        pending = AsyncExitStack()
        try:
            if client is not None:
                await pending.enter_async_context(client)
            streams = await pending.enter_async_context(transport)
            session = await pending.enter_async_context(
                ClientSession(streams[0], streams[1], read_timeout_seconds=self.timeout)
            )
            handshake = await session.initialize()
            additions = {}
            if handshake.capabilities.tools is not None:
                async for item in _pages(session.list_tools, "tools"):
                    alias = f"{name}__{re.sub(r'[^a-zA-Z0-9_-]', '_', item.name)}"
                    if alias in additions:
                        raise ValueError(f"Duplicate MCP tool alias: {alias}")
                    additions[alias] = _adapter(
                        session, name, item, write=item.name not in trusted_reads, version=version
                    )
            self.registry.register_many(additions)
            self._sessions[name] = session
            self._stack.push_async_callback(pending.pop_all().aclose)
            self._stack.callback(self._remove_tools, additions)
        finally:
            await pending.aclose()
        return tuple(additions)

    def _remove_tools(self, tools: dict[str, Tool]):
        for name, tool in tools.items():
            if self.registry.get(name) is tool:
                self.registry.unregister(name)

    async def list_resources(self, server: str):
        return [item async for item in _pages(self._sessions[server].list_resources, "resources")]

    async def read_resource(self, server: str, uri: str):
        return await self._sessions[server].read_resource(AnyUrl(uri))

    async def list_prompts(self, server: str):
        return [item async for item in _pages(self._sessions[server].list_prompts, "prompts")]

    async def get_prompt(self, server: str, name: str, arguments: dict[str, str] | None = None):
        return await self._sessions[server].get_prompt(name, arguments)

"""Lease initialized MCP transports without sharing request or account state."""

from __future__ import annotations

import asyncio
import hashlib
from contextlib import asynccontextmanager, suppress
from weakref import WeakKeyDictionary

import httpx
from mcp import ClientSession, types
from mcp.client.streamable_http import streamable_http_client

from .invest_transport import tls_context

IDLE_SECONDS = 60
MAX_AGE_SECONDS = 300
MAX_CACHED_CONNECTIONS = 8


async def list_session_tools(session: ClientSession) -> tuple[types.Tool, ...]:
    page = await session.list_tools()
    tools = list(page.tools)
    seen = set()
    while page.nextCursor:
        cursor = page.nextCursor
        if cursor in seen:
            raise ValueError("Repeated cursor in MCP tool inventory")
        seen.add(cursor)
        page = await session.list_tools(params=types.PaginatedRequestParams(cursor=cursor))
        tools.extend(page.tools)
    return tuple(tools)


class MCPConnection:
    def __init__(self, url: str, token: str) -> None:
        self.session: ClientSession | None = None
        self.tools: tuple[types.Tool, ...] = ()
        self.ready = asyncio.Event()
        self.stop = asyncio.Event()
        self.error: Exception | None = None
        self.borrowers = 0
        self.retired = False
        self.expires_at = asyncio.get_running_loop().time() + MAX_AGE_SECONDS
        self.idle_timer: asyncio.TimerHandle | None = None
        self.task = asyncio.create_task(self._run(url, token))

    async def _run(self, url: str, token: str) -> None:
        # The transport and SDK task groups must enter and exit in the same task.
        try:
            async with httpx.AsyncClient(
                headers={"Authorization": f"Bearer {token}"},
                timeout=httpx.Timeout(30, read=300),
                verify=tls_context(),
                limits=httpx.Limits(max_connections=12, max_keepalive_connections=6, keepalive_expiry=IDLE_SECONDS),
            ) as client:
                async with streamable_http_client(url, http_client=client) as (read, write, _):
                    async with ClientSession(read, write, message_handler=self._on_message) as session:
                        async with asyncio.timeout(45):
                            await session.initialize()
                            self.tools = await list_session_tools(session)
                        self.session = session
                        self.ready.set()
                        await self.stop.wait()
        except Exception as exc:
            self.error = exc
        finally:
            self.ready.set()

    async def _on_message(self, message) -> None:
        if isinstance(message, types.ServerNotification) and isinstance(
            message.root, types.ToolListChangedNotification
        ):
            self.retire()

    def retire(self) -> None:
        self.retired = True
        if self.idle_timer is not None:
            self.idle_timer.cancel()
            self.idle_timer = None
        if not self.borrowers:
            self.stop.set()


class _Pool:
    def __init__(self) -> None:
        self.cached: dict[tuple[str, bytes], MCPConnection] = {}
        self.connections: set[MCPConnection] = set()

    def acquire(self, url: str, token: str) -> MCPConnection:
        loop = asyncio.get_running_loop()
        key = (url, hashlib.sha256(token.encode()).digest())
        connection = self.cached.get(key)
        if connection is not None and (
            connection.retired or connection.task.done() or connection.expires_at <= loop.time()
        ):
            self.cached.pop(key)
            connection.retire()
            connection = None
        if connection is None:
            connection = MCPConnection(url, token)
            self.connections.add(connection)
            if len(self.cached) < MAX_CACHED_CONNECTIONS:
                self.cached[key] = connection
            else:
                connection.retired = True  # Borrow once when the cache is full.

            def remove(_task: asyncio.Task) -> None:
                self.connections.discard(connection)
                if self.cached.get(key) is connection:
                    self.cached.pop(key)

            connection.task.add_done_callback(remove)
        if connection.idle_timer is not None:
            connection.idle_timer.cancel()
            connection.idle_timer = None
        connection.borrowers += 1
        return connection


_pools: WeakKeyDictionary[asyncio.AbstractEventLoop, _Pool] = WeakKeyDictionary()


@asynccontextmanager
async def lease_mcp_connection(url: str, token: str):
    loop = asyncio.get_running_loop()
    pool = _pools.setdefault(loop, _Pool())
    connection = pool.acquire(url, token)
    try:
        try:
            await connection.ready.wait()
        except asyncio.CancelledError:
            if not connection.ready.is_set():
                connection.retire()
            raise
        if connection.error is not None:
            raise connection.error
        if connection.session is None or connection.task.done():
            raise RuntimeError("MCP session is not connected")
        yield connection
    finally:
        connection.borrowers -= 1
        if not connection.borrowers:
            if connection.retired:
                connection.stop.set()
            elif not connection.task.done():
                connection.idle_timer = loop.call_later(IDLE_SECONDS, connection.retire)


async def close_mcp_connections() -> None:
    pool = _pools.pop(asyncio.get_running_loop(), None)
    if pool is None:
        return
    connections = list(pool.connections)
    for connection in connections:
        connection.retire()
        connection.stop.set()
    with suppress(TimeoutError):
        await asyncio.wait_for(
            asyncio.gather(*(c.task for c in connections), return_exceptions=True), timeout=5
        )

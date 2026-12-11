import asyncio
import json
from collections import Counter

import httpx
import pytest
from mcp import McpError, types

from bond_agent import mcp_transport
from bond_agent.config import PRODUCTION_MCP_URL, SANDBOX_MCP_URL
from bond_agent.mcp_gateway import TInvestMCPGateway


class Broker:
    def __init__(self):
        self.requests = []
        self.clients = []
        self.expire = set()

    def respond(self, request):
        data = json.loads(request.content)
        method = data["method"]
        params = data.get("params", {})
        self.requests.append((request.url.host, request.headers["authorization"], method, params))
        if method == "notifications/initialized":
            return httpx.Response(202)
        if method == "initialize":
            result = {
                "protocolVersion": "2025-06-18",
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "test", "version": "1"},
            }
        elif method == "tools/list":
            result = {
                "tools": [
                    {"name": name, "inputSchema": {"type": "object"}}
                    for name in ("invest_get_positions", "invest_create_order")
                ]
            }
        else:
            name = params["name"]
            if name in self.expire:
                self.expire.remove(name)
                return httpx.Response(404)
            result = {"content": [{"type": "text", "text": "{}"}]}
        return httpx.Response(200, json={"jsonrpc": "2.0", "id": data["id"], "result": result})


@pytest.fixture
def broker(monkeypatch):
    broker = Broker()
    original = httpx.AsyncClient

    def client(**kwargs):
        instance = original(transport=httpx.MockTransport(broker.respond), **kwargs)
        broker.clients.append(instance)
        return instance

    monkeypatch.setattr(httpx, "AsyncClient", client)
    return broker


def test_concurrent_and_later_leases_share_connection_without_sharing_accounts(broker):
    async def scenario():
        try:
            async with (
                TInvestMCPGateway(SANDBOX_MCP_URL, "sandbox", "account-a") as a,
                TInvestMCPGateway(SANDBOX_MCP_URL, "sandbox", "account-b") as b,
            ):
                assert a.session is b.session
                await asyncio.gather(a.call("invest_get_positions", {}), b.call("invest_get_positions", {}))
                with pytest.raises(PermissionError, match="не выбранный"):
                    await a.call("invest_get_positions", {"accountId": "account-b"})
                session = a.session
            async with TInvestMCPGateway(SANDBOX_MCP_URL, "sandbox", "account-a") as c:
                assert c.session is session
                await c.call("invest_get_positions", {})
            async with TInvestMCPGateway(SANDBOX_MCP_URL, "rotated-token") as c:
                assert c.session is not session
            async with TInvestMCPGateway(PRODUCTION_MCP_URL, "sandbox") as c:
                assert c.session is not session
        finally:
            await mcp_transport.close_mcp_connections()
    asyncio.run(scenario())
    counts = Counter((host, auth, method) for host, auth, method, _ in broker.requests)
    sand = "sandbox-invest-public-api.tbank.ru"
    assert counts[sand, "Bearer sandbox", "initialize"] == 1
    assert counts[sand, "Bearer sandbox", "tools/list"] == 1
    assert counts[sand, "Bearer rotated-token", "initialize"] == 1
    assert counts["invest-public-api.tbank.ru", "Bearer sandbox", "initialize"] == 1
    assert sorted(params["arguments"]["accountId"] for _, _, method, params in broker.requests
                  if method == "tools/call") == ["account-a", "account-a", "account-b"]
    assert len(broker.clients) == 3 and all(c.is_closed for c in broker.clients)


def test_expired_session_restarts_read_and_never_replays_trade(broker):
    async def scenario():
        try:
            async with TInvestMCPGateway(SANDBOX_MCP_URL, "token", "account") as g:
                original = g.session
                broker.expire.add("invest_get_positions")
                await g.call("invest_get_positions", {})
                assert g.session is not original
                broker.expire.add("invest_create_order")
                with pytest.raises(McpError, match="Session terminated"):
                    await g.call_confirmed_trade("invest_create_order", {})
            async with TInvestMCPGateway(SANDBOX_MCP_URL, "token", "account") as g:
                await g.call("invest_get_positions", {})
        finally:
            await mcp_transport.close_mcp_connections()
    asyncio.run(scenario())
    calls = Counter(params["name"] for _, _, method, params in broker.requests if method == "tools/call")
    assert calls == {"invest_get_positions": 3, "invest_create_order": 1}
    assert sum(method == "initialize" for _, _, method, _ in broker.requests) == 3


def test_idle_connection_closes_and_reopens(broker, monkeypatch):
    monkeypatch.setattr(mcp_transport, "IDLE_SECONDS", 0.002)

    async def scenario():
        try:
            async with TInvestMCPGateway(SANDBOX_MCP_URL, "token") as g:
                connection = g._connection
            await asyncio.wait_for(connection.task, timeout=1)
            assert broker.clients[0].is_closed
            async with TInvestMCPGateway(SANDBOX_MCP_URL, "token") as g:
                assert g._connection is not connection
        finally:
            await mcp_transport.close_mcp_connections()
    asyncio.run(scenario())


def test_provider_notification_retires_cached_tool_inventory(broker):
    async def scenario():
        try:
            async with TInvestMCPGateway(SANDBOX_MCP_URL, "token", "a") as first:
                connection = first._connection
                await connection._on_message(types.ServerNotification(types.ToolListChangedNotification()))
                async with TInvestMCPGateway(SANDBOX_MCP_URL, "token", "b") as second:
                    assert second.session is not first.session
                    await asyncio.gather(
                        first.call("invest_get_positions", {}),
                        second.call("invest_get_positions", {}),
                    )
            await asyncio.wait_for(connection.task, timeout=1)
        finally:
            await mcp_transport.close_mcp_connections()
    asyncio.run(scenario())
    assert sum(method == "tools/list" for _, _, method, _ in broker.requests) == 2


def test_list_tools_reads_cursor_pages():
    class Session:
        async def list_tools(self, *, params=None):
            if params:
                assert params.cursor == "second"
            return types.ListToolsResult(
                tools=[types.Tool(name="second_tool" if params else "first_tool", inputSchema={})],
                nextCursor=None if params else "second",
            )

    inventory = asyncio.run(mcp_transport.list_session_tools(Session()))
    assert [tool.name for tool in inventory] == ["first_tool", "second_tool"]


def test_mcp_read_deadline_retries_on_a_fresh_session(broker, monkeypatch):
    from bond_agent import mcp_gateway

    monkeypatch.setattr(mcp_gateway, "_MCP_READ_TIMEOUTS", (0.02, 2))
    monkeypatch.setattr("bond_agent.invest_transport._READ_BACKOFF_SECONDS", 0)
    original = mcp_transport.ClientSession.call_tool
    attempts = []

    async def delayed(session, name, *, arguments):
        attempts.append((session, name, arguments))
        if len(attempts) == 1:
            await asyncio.sleep(10)
        return await original(session, name, arguments=arguments)

    monkeypatch.setattr(mcp_transport.ClientSession, "call_tool", delayed)

    async def scenario():
        try:
            async with TInvestMCPGateway(SANDBOX_MCP_URL, "token", "selected") as gateway:
                await gateway.call("invest_get_positions", {})
        finally:
            await mcp_transport.close_mcp_connections()

    asyncio.run(scenario())
    assert len(attempts) == 2
    assert attempts[0][0] is not attempts[1][0]
    assert attempts[0][1:] == attempts[1][1:] == ("invest_get_positions", {"accountId": "selected"})


def test_tinvest_retries_read_once_and_never_retries_trade_on_timeout(broker, monkeypatch):
    from bond_agent.errors import TInvestReadError

    monkeypatch.setattr("bond_agent.invest_transport._READ_BACKOFF_SECONDS", 0)
    attempts = []

    async def timeout(session, name, *, arguments):
        attempts.append(name)
        raise TimeoutError()

    monkeypatch.setattr(mcp_transport.ClientSession, "call_tool", timeout)

    async def scenario():
        try:
            async with TInvestMCPGateway(SANDBOX_MCP_URL, "token", "selected") as gateway:
                with pytest.raises(TInvestReadError, match="invest_get_positions"):
                    await gateway.call("invest_get_positions", {})
                with pytest.raises(TimeoutError):
                    await gateway.call_confirmed_trade("invest_create_order", {})
        finally:
            await mcp_transport.close_mcp_connections()

    asyncio.run(scenario())
    assert attempts == ["invest_get_positions", "invest_get_positions", "invest_create_order"]


@pytest.mark.asyncio
async def test_rest_read_retries_transient_status_and_sandbox_write_has_one_attempt(monkeypatch):
    from types import SimpleNamespace
    from bond_agent import sandbox_accounts
    from bond_agent.invest_transport import close_clients

    calls = []

    async def respond(request):
        method = request.url.path.rsplit("/", 1)[-1]
        calls.append(method)
        if method == "OpenSandboxAccount":
            raise httpx.ReadTimeout("Lost response", request=request)
        return httpx.Response(503 if len(calls) == 1 else 200, json={"accounts": []})

    original = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kwargs: original(transport=httpx.MockTransport(respond), **kwargs))
    monkeypatch.setattr("bond_agent.invest_transport._READ_BACKOFF_SECONDS", 0)
    settings = SimpleNamespace(t_invest_token="token", t_invest_mcp_url=SANDBOX_MCP_URL)
    try:
        assert await sandbox_accounts.list_sandbox_accounts(settings) == []
        with pytest.raises(httpx.ReadTimeout):
            await sandbox_accounts.create_sandbox_account(settings, "Test")
    finally:
        await close_clients()
    assert calls == ["GetSandboxAccounts", "GetSandboxAccounts", "OpenSandboxAccount"]

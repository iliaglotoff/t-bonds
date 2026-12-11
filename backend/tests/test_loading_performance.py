"""Concurrency, request counts and isolation invariants, without live trading."""
import asyncio
import ssl
from decimal import Decimal
from uuid import uuid4

import httpx
import pytest

import mobile_api
from bond_agent import invest_read, invest_transport, sandbox_accounts, portfolio_view
from bond_agent.config import Settings


def settings():
    return Settings(_env_file=None, openrouter_api_key="test", t_invest_token="test")


def test_account_balances_are_filtered_before_io_and_read_concurrently(monkeypatch):
    ids = [str(uuid4()) for _ in range(6)]
    calls = []

    async def run():
        together = asyncio.Event()
        async def post(s, method, payload):
            if method == "GetSandboxAccounts":
                return {"accounts": [{"id": id, "name": str(i)} for i, id in enumerate(ids)]}
            calls.append(payload["accountId"])
            if len(calls) == 2:
                together.set()
            await asyncio.wait_for(together.wait(), 1)
            return {"totalAmountPortfolio": {"units": "123", "nano": 0}}
        monkeypatch.setattr(sandbox_accounts, "_post", post)
        return await sandbox_accounts.list_sandbox_accounts(settings(), owned_ids=set(ids[:2]))

    result = asyncio.run(run())
    assert calls == ids[:2]
    assert [row["id"] for row in result] == ids[:2]
    assert all(row["balance"] == Decimal(123) for row in result)


def test_rest_reuses_connections_but_not_financial_responses_or_credentials(monkeypatch):
    clients, requests = [], []
    original = httpx.AsyncClient
    def handle(request):
        requests.append(request)
        return httpx.Response(200, json={"totalAmountPortfolio": {"units": str(len(requests))}})
    def factory(**kwargs):
        client = original(**kwargs, transport=httpx.MockTransport(handle))
        clients.append(client)
        return client
    monkeypatch.setattr(httpx, "AsyncClient", factory)

    async def run():
        first = settings()
        second = first.model_copy(update={"t_invest_token": "other-token"})
        try:
            a = await invest_read.read(first, "OperationsService", "GetPortfolio", {"accountId": "first"})
            b = await invest_read.read(first, "OperationsService", "GetPortfolio", {"accountId": "first"})
            await invest_read.read(second, "OperationsService", "GetPortfolio", {"accountId": "second"})
            assert a != b
            assert len(clients) == 2
        finally:
            await invest_transport.close_clients()
    asyncio.run(run())
    assert len(requests) == 3
    assert [r.headers["authorization"] for r in requests] == ["Bearer test", "Bearer test", "Bearer other-token"]
    assert all(c.is_closed for c in clients)


def test_sandbox_mutation_is_never_replayed_by_connection_pool(monkeypatch):
    calls = []
    original = httpx.AsyncClient
    def fail(request):
        calls.append(request)
        raise httpx.ReadError("lost response")
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: original(**kw, transport=httpx.MockTransport(fail)))
    async def run():
        try:
            with pytest.raises(httpx.ReadError):
                await sandbox_accounts._post(settings(), "SandboxPayIn", {"accountId": "test"})
        finally:
            await invest_transport.close_clients()
    asyncio.run(run())
    assert len(calls) == 1


def test_portfolio_names_use_exact_uid_without_mcp_and_share_metadata_cache(monkeypatch):
    mobile_api._instrument_names.clear()
    portfolio_view._bond_cache.clear()
    calls = []
    async def read(s, service, method, payload):
        calls.append(payload["id"])
        return {"instrument": {"name": "Выпуск " + payload["id"]}}
    monkeypatch.setattr(portfolio_view, "_rest", read)
    c = mobile_api.Ctx(None, settings(), None)
    rows = [{"instrumentUid": uid, "instrumentType": "bond"} for uid in ["a", "b", "a"]]
    async def run():
        names = await mobile_api._bond_names(c, rows)
        assert names["a"] == "Выпуск a" and names["b"] == "Выпуск b"
        await portfolio_view._bond(c.settings, "a")
        await mobile_api._bond_names(c, rows)
    asyncio.run(run())
    assert calls == ["a", "b"]


def test_news_and_chart_verify_russian_ca_without_sending_broker_credentials(monkeypatch):
    from bond_agent import bond_news as news, bond_news_chart as chart
    clients = []
    original = httpx.AsyncClient
    def factory(**kwargs):
        context = kwargs.get("verify")
        assert isinstance(context, ssl.SSLContext)
        assert context.verify_mode == ssl.CERT_REQUIRED and context.check_hostname
        assert any("Russian Trusted Root CA" in str(c["subject"]) for c in context.get_ca_certs())
        client = original(**kwargs)
        assert "authorization" not in client.headers
        clients.append(client)
        return client
    async def source(client, cache, name, now):
        return {"articles": [], "source": name, "available": True, "error": None, "fetched_at": now.isoformat()}
    async def holdings(settings):
        return [], ""
    async def prices(*args):
        return {}
    monkeypatch.setattr(httpx, "AsyncClient", factory)
    monkeypatch.setattr(news, "source_news", source)
    monkeypatch.setattr(news, "portfolio_bonds", holdings)
    monkeypatch.setattr(news, "price_history", prices)
    async def run():
        await news.bond_news(settings(), cache=object())
        await chart.load_chart(settings(), news.Bond("Bond", "TICKER", "Issuer"), cache=object())
    asyncio.run(run())
    assert len(clients) == 2 and all(c.is_closed for c in clients)

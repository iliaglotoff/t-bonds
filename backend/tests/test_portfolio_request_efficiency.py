"""Regression coverage for broker call counts and account-scoped display reads."""
import asyncio
import json
from collections import Counter
from contextlib import asynccontextmanager
from datetime import date, datetime, timedelta, timezone
from uuid import uuid4

import httpx
import pytest

import mobile_api
from bond_agent import account_reads, bond_catalog, invest_transport, monitor, portfolio_view, sandbox_accounts, taxes
from bond_agent.config import Settings
from bond_agent.portfolio_analytics import portfolio_reminders
from test_mobile_api import _login, client


def settings():
    return Settings(_env_file=None, t_invest_token="synthetic", openrouter_api_key="test")


def test_home_uses_one_portfolio_read_and_trade_checks_read_again(client, monkeypatch):
    headers = _login(client)
    account = str(uuid4())
    c = mobile_api.ctx(headers["Authorization"])
    c.store.assign_sandbox_account(c.user.user_id, account)
    c.store.set_sandbox_account(c.user.user_id, account)
    calls = Counter()

    async def broker(settings, method, query):
        calls[method] += 1
        return {"GetSandboxAccounts": {"accounts": [{"id": account}]}, "GetSandboxPortfolio": {"positions": []},
                "GetSandboxPositions": {"money": []}, "GetSandboxOperationsByCursor": {"items": []}}[method]

    for module, name in [(mobile_api, "sandbox_post"), (sandbox_accounts, "_post"),
                         (portfolio_view, "_post"), (monitor, "_post")]:
        monkeypatch.setattr(module, name, broker)
    monkeypatch.setattr(bond_catalog, "warm", lambda *args: None)
    monkeypatch.setattr(taxes, "warm_coupons", lambda *args: None)
    for path in ("/v1/accounts", f"/v1/accounts/{account}/portfolio", f"/v1/accounts/{account}/overview?period=day"):
        assert client.get(path, headers=headers).status_code == 200
    assert calls["GetSandboxPortfolio"] == 1
    asyncio.run(monitor.read_account(c.settings, account))
    assert calls["GetSandboxPortfolio"] == 2


def test_reminders_skip_quotes_and_only_fetch_upcoming_events():
    calls = Counter()
    today = date.today()
    last = today + timedelta(days=30)

    class Gateway:
        async def call(self, name, args):
            calls[name] += 1
            if name == "invest_get_portfolio":
                data = {"positions": [{"ticker": "RU0001", "classCode": "TQCB", "name": "Bond",
                                       "maturityDate": last.isoformat(), "quantity": {"value": "3"}}]}
            else:
                assert name == "invest_get_bond_events"
                assert args["from"].startswith(str(today)) and args["to"].startswith(str(last))
                data = {"events": [{"eventType": "EVENT_TYPE_CALL", "eventDate": str(last), "operationType": op}
                                   for op in ("C", "O")]}
            return json.dumps({"structuredContent": data})

    rows = asyncio.run(portfolio_reminders(Gateway()))
    assert [r["kind"] for r in rows] == ["put_offer", "maturity"]
    assert all(r["quantity"] == 3 and r["days_left"] == 30 for r in rows)
    assert calls == {"invest_get_portfolio": 1, "invest_get_bond_events": 1}


def test_daily_chart_reuses_closed_history_and_keeps_accrued_and_boundary(monkeypatch):
    now = datetime(2026, 12, 4, 10, tzinfo=timezone.utc)
    cutoff = "2026-12-03T00:00:00Z"
    old = {"date": "2021-01-02T00:00:00Z", "operationType": "OPERATION_TYPE_INPUT"}
    buy = {"id": "buy", "instrumentUid": "sold", "quantityDone": 1, "accruedInt": {"units": 5},
           "date": "2026-12-02T00:00:00Z", "operationType": "OPERATION_TYPE_BUY"}
    sell = {"id": "sell", "date": cutoff, "instrumentUid": "sold", "operationType": "OPERATION_TYPE_SELL"}
    calls = []

    async def ops(settings, account, begin, end):
        calls.append((account, begin))
        return [sell] if begin == cutoff else [sell, buy, old]

    monkeypatch.setattr(portfolio_view, "executed_operations", ops)
    async def run():
        for account in ["one", "one", "two"]:
            result = await portfolio_view.chart_operations(settings(), account, "day", now)
            assert result.count(sell) == 1 and buy in result
            assert min(portfolio_view._ts(op["date"]) for op in result) == portfolio_view._ts(old["date"])
    asyncio.run(run())
    assert calls == [("one", "2020-01-01T00:00:00Z"), ("one", cutoff), ("two", "2020-01-01T00:00:00Z")]


@pytest.mark.parametrize("statuses,success", [([403], False), ([503, 503], False), ([503, 200], True)])
def test_account_retries_only_transient_once(monkeypatch, statuses, success):
    calls = []
    async def run():
        async def handle(req):
            status = statuses[len(calls)]
            calls.append(status)
            return httpx.Response(status, json={"positions": []})
        async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as mock:
            @asynccontextmanager
            async def client_for(*args):
                yield mock
            monkeypatch.setattr(sandbox_accounts, "client_for", client_for)
            monkeypatch.setattr(invest_transport, "_READ_BACKOFF_SECONDS", 0)
            if success:
                assert (await monitor.read_account(settings(), "account")).complete
            else:
                with pytest.raises((httpx.HTTPStatusError, invest_transport.TInvestReadError)):
                    await monitor.read_account(settings(), "account")
    asyncio.run(run())
    assert calls == statuses


def test_invalidation_detaches_old_inflight_preview_and_preserves_other_owner():
    async def run():
        s = settings().for_user("alice")
        scope = account_reads.account_scope(s, "one")
        other = account_reads.account_scope(settings().for_user("bob"), "one")
        started, release = asyncio.Event(), asyncio.Event()
        async def slow():
            started.set()
            await release.wait()
            return "old"
        async def fresh():
            return "new"
        cache = account_reads.previews
        await cache.get(other, (), fresh)
        old = asyncio.create_task(cache.get(scope, (), slow))
        await started.wait()
        with account_reads.account_mutation(s, "one"):
            pass
        assert await cache.get(scope, (), fresh) == "new"
        release.set()
        assert await old == "new"
        assert await cache.get(scope, (), slow) == "new"
        assert await cache.get(other, (), slow) == "new"
        account_reads.observe(s, "one", "free_cash", "500")
        assert await cache.get(scope, (), slow) == "old"
    asyncio.run(run())


def test_payin_evicts_only_this_accounts_preview_and_display(monkeypatch):
    s = settings().for_user("alice")
    account = str(uuid4())
    scope = account_reads.account_scope(s, account)
    balance = 9985

    async def broker(settings, method, data):
        nonlocal balance
        if method == "GetSandboxAccounts":
            return {"accounts": [{"id": account}]}
        assert method == "SandboxPayIn"
        balance += int(data["amount"]["units"])
        return {"balance": {"units": str(balance)}}

    async def preview():
        return balance

    async def portfolio():
        return {"totalAmountCurrencies": {"units": str(balance)}}

    monkeypatch.setattr(sandbox_accounts, "_post", broker)
    async def run():
        for expected in [9985, 10485]:
            data = await account_reads.display_portfolio(s, account, portfolio)
            assert int(data["totalAmountCurrencies"]["units"]) == expected
            assert await account_reads.previews.get(scope, (), preview) == expected
            if expected == 9985:
                assert await sandbox_accounts.pay_in_sandbox_account(s, account, 500) == 10485
    asyncio.run(run())

"""Merged portfolio features must preserve account ownership and trading mode."""
import json
from pathlib import Path

import pytest

import mobile_api
from bond_agent import portfolio_yield, taxes
from test_mobile_api import client, _login


@pytest.mark.parametrize("mode", ["sandbox", "production"])
@pytest.mark.parametrize("endpoint,module,function", [
    ("taxes", taxes, "tax_summary"),
    ("yield", portfolio_yield, "portfolio_yield"),
])
def test_portfolio_read_checks_owner_and_passes_selected_mode(client, monkeypatch, mode, endpoint, module, function):
    monkeypatch.setenv("ALLOW_PRODUCTION_MCP", "true")
    monkeypatch.setenv("PRODUCTION_T_INVEST_TOKEN", "prod-test-token")
    monkeypatch.setenv("PRODUCTION_OWNER_USERNAME", "demo_user")
    mobile_api.base_settings.cache_clear()
    path = f"/v1/accounts/owned-account/{endpoint}"
    assert client.get(path).status_code == 401
    headers = _login(client)
    assert client.put("/v1/trading-mode", headers=headers, json={"mode": mode}).status_code == 200
    context = mobile_api.ctx(headers["Authorization"])
    assign = context.store.assign_sandbox_account if mode == "sandbox" else context.store.assign_production_account
    assign(context.user.user_id, "owned-account")
    cases = json.loads((Path(__file__).resolve().parents[2] / "api/fixtures/v1.json").read_text())["cases"]
    response = next(c["response"] for c in cases if c["path"] == f"/v1/accounts/{{account_id}}/{endpoint}")
    calls = []

    async def read(settings, account_id):
        assert settings.is_sandbox == (mode == "sandbox")
        assert settings.t_invest_token == ("prod-test-token" if mode == "production" else "t-test-secret")
        calls.append(account_id)
        return response

    monkeypatch.setattr(module, function, read)
    assert client.get(f"/v1/accounts/not-owned/{endpoint}", headers=headers).status_code == 403
    assert calls == []
    result = client.get(path, headers=headers)
    assert result.status_code == 200, result.text
    assert result.json() == response
    assert calls == ["owned-account"]


def test_yield_is_recomputed_after_holdings_change(monkeypatch):
    """Ручной тест 3 декабря 2026: после сборки нового портфеля экран 15 минут показывал старую доходность (15,1% вместо 18%)."""
    import asyncio

    from bond_agent.config import Settings

    held = {"positions": [{"instrumentType": "bond", "instrumentUid": "a", "quantity": {"units": "10", "nano": 0},
                           "currentPrice": {"units": "1000", "nano": 0}}]}
    yields, market_calls = {"A_TQCB": "15.1"}, []

    async def account_read(settings, method, payload):
        return held

    async def bond(settings, uid):
        return {"ticker": uid.upper(), "classCode": "TQCB"}

    class Gateway:
        def __init__(self, *args):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

    async def batches(gateway, ids):
        market_calls.append(sorted(ids))
        return [json.dumps({"instruments": [{"ticker": i.split("_")[0], "classCode": "TQCB", "values": [
            {"type": "INSTRUMENT_VALUE_YIELD", "value": {"value": yields[i]}}]} for i in ids]})]

    monkeypatch.setattr(portfolio_yield, "_cache", {})
    monkeypatch.setattr(portfolio_yield, "_account_read", account_read)
    monkeypatch.setattr(portfolio_yield, "_bond", bond)
    monkeypatch.setattr(portfolio_yield, "TInvestMCPGateway", Gateway)
    monkeypatch.setattr(portfolio_yield, "market_batches", batches)
    monkeypatch.setattr(portfolio_yield, "_decode", json.loads)
    settings = Settings(openrouter_api_key="x", t_invest_token="t")
    assert asyncio.run(portfolio_yield.portfolio_yield(settings, "acc"))["yield_pct"] == 15.1
    assert asyncio.run(portfolio_yield.portfolio_yield(settings, "acc"))["yield_pct"] == 15.1
    assert len(market_calls) == 1                                       # тот же состав — из кеша
    held["positions"] = [{"instrumentType": "bond", "instrumentUid": "b", "quantity": {"units": "12", "nano": 0},
                          "currentPrice": {"units": "990", "nano": 0}}]
    yields["B_TQCB"] = "18.0"
    assert asyncio.run(portfolio_yield.portfolio_yield(settings, "acc"))["yield_pct"] == 18.0

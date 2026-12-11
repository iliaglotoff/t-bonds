import asyncio

from bond_agent.config import Settings, PRODUCTION_MCP_URL
from bond_agent import trading, portfolio_view


def test_active_order_list_reads_full_account_data_without_submitting(monkeypatch):
    calls = []
    async def read(settings, method, payload):
        calls.append((settings.is_sandbox, method, payload))
        return {"orders": [{"orderId": "external", "instrumentUid": "bond-uid"}]}
    monkeypatch.setattr(portfolio_view, "_account_read", read)
    for sandbox in (True, False):
        settings = Settings(openrouter_api_key="test", t_invest_token="test", sandbox_account_id="account")
        if not sandbox:
            settings = settings.model_copy(update={"t_invest_mcp_url": PRODUCTION_MCP_URL,
                "allow_production_mcp": True, "allow_production_trading": True})
        result = asyncio.run(trading.list_active_orders(settings))
        assert result["orders"][0]["instrumentUid"] == "bond-uid"
    assert calls == [(True, "GetSandboxOrders", {"accountId": "account"}),
                     (False, "GetSandboxOrders", {"accountId": "account"})]

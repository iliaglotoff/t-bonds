"""Реальный счёт отправляет и рыночные, и лимитные заявки на любую сумму после подтверждения клиента."""
import asyncio
import json

import pytest

import bond_agent.trading as trading
from bond_agent.config import PRODUCTION_MCP_URL, Settings
from bond_agent.orders import SandboxBuyOrder
from bond_agent.trading import submit_confirmed_order


def production_settings() -> Settings:
    return Settings(
        _env_file=None,
        openrouter_api_key="x",
        t_invest_token="sandbox",
        t_invest_mcp_url=PRODUCTION_MCP_URL,
        allow_production_mcp=True,
        production_t_invest_token="production-secret",
        production_owner_username="owner",
        allow_production_trading=True,
        sandbox_account_id="prod-account-1",
    )


def order(**update) -> SandboxBuyOrder:
    return SandboxBuyOrder(
        account_id="prod-account-1",
        instrument_id="SU26241RMFS8_TQOB",
        instrument_name="ОФЗ 26241",
        quantity=500,
        direction="ORDER_DIRECTION_BUY",
        price="95",
        rationale="Проверка реального счёта",
        status="submitting",
    ).model_copy(update=update)


@pytest.fixture
def sent(monkeypatch):
    calls = []

    class Gateway:
        def __init__(self, *args, **kwargs):
            calls.append(kwargs)

        async def __aenter__(self): return self
        async def __aexit__(self, *exc): return False

        async def call_confirmed_trade(self, name, arguments):
            calls.append((name, arguments))
            return json.dumps({"structuredContent": {"orderId": "real-1"}})

    monkeypatch.setattr(trading, "TInvestMCPGateway", Gateway)
    return calls


@pytest.mark.parametrize("update", [{}, {"order_type": "ORDER_TYPE_MARKET", "price": None},
                                    {"order_type": "ORDER_TYPE_BESTPRICE", "price": None}])
def test_production_sends_every_order_type_without_an_amount_cap(sent, update):
    asyncio.run(submit_confirmed_order(production_settings(), order(**update)))
    gateway, (name, _) = sent
    assert gateway["production_confirmed"] is True and name == "invest_create_order"


def test_unconfirmed_production_order_is_never_sent(sent):
    with pytest.raises(PermissionError, match="не была подтверждена"):
        asyncio.run(submit_confirmed_order(production_settings(), order(status="pending")))
    assert not sent

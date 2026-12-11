"""Реальный счёт принимает те же заявки, что и песочница: рыночные по умолчанию, лимитные по выбору клиента."""
import asyncio
import json
import uuid
from decimal import Decimal

import pytest

import mobile_api
from bond_agent import trading
from bond_agent.basket import Basket, BasketLeg, prepare_execution
from bond_agent.config import Settings
from test_mobile_api import client, _login  # noqa: F401 — общая изолированная база и вход


class FakeGateway:
    book: dict = {}

    def __init__(self, *args, **kwargs): pass
    async def __aenter__(self): return self
    async def __aexit__(self, *exc): return False

    async def call(self, name, arguments):
        assert name == "invest_get_orderbook"
        return json.dumps({"structuredContent": FakeGateway.book})


@pytest.fixture
def gateway(monkeypatch):
    monkeypatch.setattr(trading, "TInvestMCPGateway", FakeGateway)
    return FakeGateway


def test_buy_takes_the_best_ask_and_sell_the_best_bid(gateway):
    gateway.book = {"asks": [{"price": {"value": "100.25"}}], "bids": [{"price": {"units": 99, "nano": 500000000}}]}
    s = Settings(openrouter_api_key="x", t_invest_token="t")
    assert asyncio.run(trading.limit_price_for(s, "RU000A1_TQCB", "buy", 100.0)) == Decimal("100.25")
    assert asyncio.run(trading.limit_price_for(s, "RU000A1_TQCB", "sell")) == Decimal("99.5")


def test_buy_goes_at_the_confirmed_price_to_take_every_offer_up_to_it(gateway):
    s = Settings(openrouter_api_key="x", t_invest_token="t")
    gateway.book = {"asks": [{"price": {"value": "98.5"}, "quantity": 1}], "bids": []}
    # Клиент подтвердил 98,9%: заявка забирает всё, что продают не дороже, а не только лучший уровень.
    assert asyncio.run(trading.limit_price_for(s, "RU000A1_TQCB", "buy", 98.9)) == Decimal("98.9")
    assert asyncio.run(trading.limit_price_for(s, "RU000A1_TQCB", "buy", 98.9, 0.25)) == Decimal("98.75")  # кратно шагу, вниз
    assert asyncio.run(trading.limit_price_for(s, "RU000A1_TQCB", "buy", 98.6, 0.25)) == Decimal("98.5")   # не ниже продавцов
    assert asyncio.run(trading.limit_price_for(s, "RU000A1_TQCB", "buy")) == Decimal("98.5")              # без корзины — как раньше


def test_buy_is_refused_when_the_price_ran_away_or_the_book_is_empty(gateway):
    s = Settings(openrouter_api_key="x", t_invest_token="t")
    gateway.book = {"asks": [{"price": {"value": "102.5"}}], "bids": []}
    with pytest.raises(PermissionError, match="Цена выросла"):
        asyncio.run(trading.limit_price_for(s, "RU000A1_TQCB", "buy", 100.0))
    gateway.book = {"asks": [], "bids": []}
    with pytest.raises(PermissionError, match="нет предложений"):
        asyncio.run(trading.limit_price_for(s, "RU000A1_TQCB", "buy", 100.0))


def _production_basket(client, monkeypatch, **extra):
    monkeypatch.setenv("ALLOW_PRODUCTION_MCP", "true")
    monkeypatch.setenv("PRODUCTION_T_INVEST_TOKEN", "prod-secret")
    monkeypatch.setenv("PRODUCTION_OWNER_USERNAME", "demo_user")
    mobile_api.base_settings.cache_clear()
    h = _login(client)
    assert client.put("/v1/trading-mode", json={"mode": "production"}, headers=h).status_code == 200
    context = mobile_api.ctx(h["Authorization"])
    context.store.assign_production_account(context.user.user_id, "real-test")
    context.store.set_production_account(context.user.user_id, "real-test")
    context = mobile_api.ctx(h["Authorization"])
    basket = Basket(request_id=str(uuid.uuid4()), account_id="real-test", title="Подборка", budget_rub=1000, cash_rub=1119,
                    total_rub=978.4, cash_left_rub=141, environment="production",
                    legs=[BasketLeg(instrument_id="RU000A10_TQCB", name="ХК Новотранс 001P-03", price_pct=97.84,
                                    quantity=1, lots=1, amount_rub=978.4, **extra)])
    if extra:
        basket.price_policy = "week_vwap"
    prepare_execution(basket, sandbox=False)
    mobile_api._baskets(context).save(basket, "basket_created")
    sent = []

    async def submit(settings, order):
        sent.append(order)
        return {"orderId": "real-1"}

    monkeypatch.setattr(mobile_api, "submit_confirmed_order", submit)
    r = client.post("/v1/basket/confirm", json={"request_id": basket.request_id, "confirm": True}, headers=h)
    assert r.status_code == 200, r.text
    assert r.json()["basket"]["status"] == "submitted"
    (order,) = sent
    return order


def test_production_basket_sends_market_orders_like_the_sandbox(client, monkeypatch):
    order = _production_basket(client, monkeypatch)
    assert (order.order_type, order.price) == ("ORDER_TYPE_MARKET", None)


def test_production_basket_keeps_the_limit_price_the_client_chose(client, monkeypatch):
    order = _production_basket(client, monkeypatch, limit_price_pct=97.9)
    assert (order.order_type, order.price, order.price_type) == ("ORDER_TYPE_LIMIT", Decimal("97.9"), "PRICE_TYPE_POINT")

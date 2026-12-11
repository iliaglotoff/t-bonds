"""Способ покупки из профиля: по рынку или лимитной заявкой по средневзвешенной цене за неделю."""
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from bond_agent import buy_policy
from bond_agent.buy_policy import limit_price, week_vwap
from bond_agent.declaration import CLIENT_ONLY_FIELDS, InvestmentDeclaration, profile_text
from test_mobile_api import client  # noqa: F401
from test_profile_purchase_validation import build, configure, rig  # noqa: F401

NOW = datetime(2026, 11, 27, 15, 0, tzinfo=timezone.utc)


def candle(days_ago: int, high: str, low: str, close: str, volume: int) -> dict:
    return {"time": (NOW - timedelta(days=days_ago)).isoformat().replace("+00:00", "Z"), "volume": str(volume),
            "high": {"units": high.split(".")[0], "nano": int(high.split(".")[1]) * 10**7},
            "low": {"units": low.split(".")[0], "nano": int(low.split(".")[1]) * 10**7},
            "close": {"units": close.split(".")[0], "nano": int(close.split(".")[1]) * 10**7}}


def test_week_vwap_weights_days_by_volume_and_ignores_old_or_empty_days():
    candles = [candle(1, "99.00", "97.00", "98.00", 100),    # цена дня 98
               candle(2, "100.00", "100.00", "100.00", 300),  # цена дня 100
               candle(3, "90.00", "90.00", "90.00", 0),       # без сделок
               candle(9, "50.00", "50.00", "50.00", 10_000)]  # старше недели
    assert week_vwap(candles, NOW) == Decimal("99.5")         # (98·100 + 100·300) / 400
    assert week_vwap([], NOW) is None
    assert week_vwap([candle(3, "90.00", "90.00", "90.00", 0)], NOW) is None


def test_limit_price_rounds_down_to_the_price_step():
    assert limit_price(Decimal("99.4999"), Decimal("0.01")) == Decimal("99.49")
    assert limit_price(Decimal("99.4999"), Decimal("0.05")) == Decimal("99.45")
    assert limit_price(Decimal("99.4999"), None) == Decimal("99.49")


def test_buy_mode_is_a_client_only_profile_parameter():
    assert InvestmentDeclaration().buy_price_mode == "market"
    assert "buy_price_mode" in CLIENT_ONLY_FIELDS  # модель в чате способ покупки не меняет
    assert "по рынку" in profile_text(InvestmentDeclaration())
    assert "средневзвешенной цены за неделю" in profile_text(InvestmentDeclaration(buy_price_mode="week_vwap"))


def test_market_mode_keeps_market_orders(rig):
    client, h, _, sent = rig
    configure(rig, 3)
    basket = build(rig)["basket"]
    assert basket["price_policy"] == "market" and basket["order_type"] == "ORDER_TYPE_MARKET"
    assert all(leg.get("limit_price_pct") is None for leg in basket["legs"])
    r = client.post("/v1/basket/confirm", headers=h, json={"request_id": basket["request_id"], "confirm": True})
    assert r.status_code == 200, r.text
    assert sent and all(order.order_type == "ORDER_TYPE_MARKET" and order.price is None for order in sent)


def test_week_vwap_mode_sends_limit_orders_at_the_weekly_average(rig, monkeypatch):
    client, h, _, sent = rig
    asked = []

    async def candles(settings, service, method, payload):
        assert (service, method) == ("MarketDataService", "GetCandles") and payload["interval"] == "CANDLE_INTERVAL_DAY"
        asked.append(payload["instrumentId"])
        now = datetime.now(timezone.utc)
        day = lambda ago, price, volume: {  # noqa: E731
            "time": (now - timedelta(days=ago)).isoformat(), "volume": str(volume),
            "high": {"units": str(price)}, "low": {"units": str(price)}, "close": {"units": str(price)}}
        return {"candles": [day(1, 96, 100), day(2, 98, 300)]}  # средневзвешенная 97,5

    monkeypatch.setattr(buy_policy, "read", candles)
    configure(rig, 3, buy_price_mode="week_vwap")
    basket = build(rig)["basket"]
    assert basket["price_policy"] == "week_vwap" and basket["order_type"] == "ORDER_TYPE_LIMIT"
    assert sorted(asked) == sorted(leg["instrument_id"] for leg in basket["legs"])
    assert all(leg["limit_price_pct"] == 97.5 for leg in basket["legs"])
    assert not sent  # до подтверждения клиента ничего не уходит
    r = client.post("/v1/basket/confirm", headers=h, json={"request_id": basket["request_id"], "confirm": True})
    assert r.status_code == 200, r.text
    assert len(sent) == len(basket["legs"])
    assert all(order.order_type == "ORDER_TYPE_LIMIT" and order.price == Decimal("97.5")
               and order.price_type == "PRICE_TYPE_POINT" for order in sent)


def test_week_without_trades_limits_at_the_price_the_client_saw(rig, monkeypatch):
    async def nothing(settings, service, method, payload):
        return {"candles": []}

    monkeypatch.setattr(buy_policy, "read", nothing)
    configure(rig, 3, buy_price_mode="week_vwap")
    basket = build(rig)["basket"]
    assert all(leg["limit_price_pct"] is not None and leg["limit_price_pct"] <= leg["price_pct"] for leg in basket["legs"])
    assert all(abs(leg["limit_price_pct"] - leg["price_pct"]) < 0.011 for leg in basket["legs"])

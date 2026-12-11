"""Подбор смотрит в стакан: в корзине только то, что можно купить прямо сейчас."""

import asyncio
from datetime import date, timedelta
from decimal import Decimal

from bond_agent import order_book
from bond_agent.order_book import Offer, best_offer, priced_at_offer
from bond_agent.order_book import buyable as real_buyable
from bond_agent.portfolio_builder import NO_SELLERS
from test_mobile_api import client  # noqa: F401
from test_profile_purchase_validation import build, configure, rig  # noqa: F401


def test_best_offer_reads_both_price_formats_and_counts_lots_near_the_best_price():
    book = {"asks": [{"price": {"units": "98", "nano": 500000000}, "quantity": "3"},
                     {"price": {"value": "99.4"}, "quantity": 5},
                     {"price": {"units": "101", "nano": 0}, "quantity": "40"},
                     {"price": {"units": "0", "nano": 0}, "quantity": "9"}, {"quantity": "7"}]}
    assert best_offer(book, Decimal(1)) == Offer(Decimal("98.5"), 8)  # 101% дальше допуска, пустые уровни не в счёт
    assert best_offer({"asks": []}, Decimal(1)) is None and best_offer({}, Decimal(1)) is None


def test_no_sellers_or_a_price_far_above_the_selection_is_not_buyable(monkeypatch):
    books = {"A_TQCB": {"asks": []},
             "B_TQCB": {"asks": [{"price": {"units": "98", "nano": 900000000}, "quantity": "10"}]},
             "C_TQCB": {"asks": [{"price": {"units": "98", "nano": 0}, "quantity": "4"}]}}

    async def read(settings, service, method, payload):
        assert (service, method, payload["depth"]) == ("MarketDataService", "GetOrderBook", order_book.BOOK_DEPTH)
        return books[payload["instrumentId"]]

    monkeypatch.setattr(order_book, "read", read)
    ask = lambda bond: asyncio.run(real_buyable(None, bond, Decimal("97.72")))  # noqa: E731
    assert ask("A_TQCB") is None           # продавцов нет
    assert ask("B_TQCB") is None           # 98,9% при цене подборки 97,72%: заявка всё равно не ушла бы
    assert ask("C_TQCB") == Offer(Decimal("98"), 4)


def test_price_of_sellers_replaces_the_last_price_and_lowers_the_yield():
    row = {"maturityDate": (date.today() + timedelta(days=731)).isoformat(), "m": {"price": 97.0, "yield": 18.0}}
    priced = priced_at_offer(row, Offer(Decimal("98"), 5), date.today())
    assert priced["m"]["price"] == 98.0 and 17.4 < priced["m"]["yield"] < 17.6  # 1 п.п. переплаты на два года
    assert row["m"] == {"price": 97.0, "yield": 18.0}                           # исходный выпуск не тронут
    cheaper = priced_at_offer(row, Offer(Decimal("96.5"), 5), date.today())
    assert cheaper["m"] == {"price": 96.5, "yield": 18.0}                       # дешевле — доходность не завышаем


def test_basket_holds_only_bonds_on_offer_at_the_price_of_sellers(rig, monkeypatch):  # noqa: F811
    client, h, market, sent = rig  # noqa: F811
    configure(rig, 2)
    before = build(rig)["basket"]
    gone = {leg["instrument_id"] for leg in before["legs"][:2]}
    asked = []

    async def buyable(settings, instrument_id, last_price_pct):
        asked.append(instrument_id)
        if instrument_id in gone:
            return None
        return Offer(Decimal(str(last_price_pct)) + Decimal("0.5"), 1)

    monkeypatch.setattr(order_book, "buyable", buyable)
    basket = build(rig)["basket"]
    bought = {leg["instrument_id"] for leg in basket["legs"]}
    assert basket["legs"] and not bought & gone and gone <= set(asked)
    assert all(leg["lots"] == 1 for leg in basket["legs"])           # в стакане по одному лоту — больше не берём
    prices = {leg["instrument_id"]: leg["price_pct"] for leg in before["legs"]}
    assert all(leg["price_pct"] == prices[leg["instrument_id"]] + 0.5 for leg in basket["legs"] if leg["instrument_id"] in prices)
    assert basket["total_rub"] == round(sum(leg["amount_rub"] for leg in basket["legs"]), 2)


def test_offer_knows_the_price_that_covers_a_volume():
    book = {"asks": [{"price": {"value": "99.4"}, "quantity": 5}, {"price": {"value": "98.5"}, "quantity": 3},
                     {"price": {"value": "99.5"}, "quantity": 20}, {"price": {"value": "101"}, "quantity": 40}]}
    offer = best_offer(book, Decimal(1))
    assert [offer.price_for(lots) for lots in (1, 3, 4, 8, 9, 28)] == [Decimal(p) for p in ("98.5", "98.5", "99.4", "99.4", "99.5", "99.5")]
    assert offer.price_for(500) == Decimal("99.5")                   # дальше допуска не идём: объём ограничен
    assert [offer.lots_at(Decimal(p)) for p in ("98.5", "99.4", "99.5")] == [3, 8, 28]
    assert Offer(Decimal("98"), 4).price_for(3) == Decimal("98") and Offer(Decimal("98"), 4).lots_at(Decimal("98")) == 4


def test_basket_price_is_the_book_level_that_fills_the_whole_volume(rig, monkeypatch):  # noqa: F811
    client, h, market, sent = rig  # noqa: F811
    configure(rig, 2)
    before = {leg["instrument_id"]: leg for leg in build(rig)["basket"]["legs"]}
    assert any(leg["lots"] > 1 for leg in before.values())

    async def buyable(settings, instrument_id, last_price_pct):
        best = Decimal(str(last_price_pct))                          # один лот по лучшей цене, остальные чуть дороже
        return Offer(best, 1000, ((best, 1), (best + Decimal("0.4"), 999)))

    monkeypatch.setattr(order_book, "buyable", buyable)
    basket = build(rig)["basket"]
    assert any(leg["lots"] > 1 for leg in basket["legs"])
    for leg in basket["legs"]:
        last = before[leg["instrument_id"]]
        deeper = leg["lots"] > 1
        assert leg["price_pct"] == round(last["price_pct"] + (0.4 if deeper else 0), 2), leg
        assert (leg["yield_pct"] < last["yield_pct"]) is deeper      # переплата уменьшает показанную доходность
    assert basket["total_rub"] == round(sum(leg["amount_rub"] for leg in basket["legs"]), 2)
    assert basket["total_rub"] <= basket["budget_rub"]


def test_no_basket_when_nothing_is_on_offer(rig, monkeypatch):  # noqa: F811
    client, h, market, sent = rig  # noqa: F811
    configure(rig, 2)

    async def buyable(settings, instrument_id, last_price_pct):
        return None

    monkeypatch.setattr(order_book, "buyable", buyable)
    r = client.post("/v1/portfolio/build", headers=h, json={"amount_rub": 20000})
    assert r.status_code == 200 and r.json()["basket"] is None
    assert "нет продавцов" in r.json()["reply"] and "нет продавцов" in NO_SELLERS


def test_closed_exchange_keeps_the_preview_without_reading_books(rig, monkeypatch):  # noqa: F811
    client, h, market, sent = rig  # noqa: F811
    configure(rig, 2)
    original = market.call

    async def call(name, args):
        if name == "invest_get_trading_statuses":
            import json
            return json.dumps({"tradingStatuses": [
                {"ticker": i.split("_")[0], "classCode": i.split("_")[1], "marketOrderAvailableFlag": False}
                for i in args["instrumentId"]]})
        return await original(name, args)

    async def buyable(settings, instrument_id, last_price_pct):
        raise AssertionError("при закрытой бирже стакан не читаем")

    monkeypatch.setattr(market, "call", call)
    monkeypatch.setattr(order_book, "buyable", buyable)
    r = build(rig)
    assert r["basket"]["legs"] and r["market_closed"] is True

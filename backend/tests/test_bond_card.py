"""Карточка облигации собирается из T‑Invest и рейтингов; упавший источник не ломает карточку."""
import asyncio
import json
from datetime import date, timedelta

import pytest

from bond_agent import bond_card as card_module
from bond_agent.config import Settings


def money(value):
    units, _, frac = f"{value:.2f}".partition(".")
    return {"currency": "rub", "units": units, "nano": int(frac) * 10_000_000}


SOON = (date.today() + timedelta(days=15)).isoformat()
LATER = (date.today() + timedelta(days=200)).isoformat()


class FakeGateway:
    fail = False

    def __init__(self, *args, **kwargs): pass
    async def __aenter__(self): return self
    async def __aexit__(self, *exc): return False

    async def call(self, name, arguments):
        if FakeGateway.fail:
            raise TimeoutError("T-Invest не ответил")
        if name == "invest_get_market_values":
            return json.dumps({"structuredContent": {"instruments": [{"values": [
                {"type": "INSTRUMENT_VALUE_LAST_PRICE", "value": {"value": "97.07"}},
                {"type": "INSTRUMENT_VALUE_YIELD", "value": {"value": "18.6"}}]}]}})
        assert name == "invest_get_bond_events"
        return json.dumps({"structuredContent": {"events": [
            {"eventType": "EVENT_TYPE_CPN", "payDate": f"{SOON}T00:00:00Z", "payOneBond": {"value": "14.65"}},
            {"eventType": "EVENT_TYPE_CALL", "eventDate": f"{LATER}T00:00:00Z", "operationType": "O"},
        ]}})


class FakeKnowledge:
    async def call(self, name, arguments):
        assert name == "lookup_credit_ratings"
        return json.dumps({"matches": [{"object_name": "ХК Новотранс", "subject_name": "ХК Новотранс", "agency": "АКРА",
                                        "rating": "AA-(RU)", "date": "2026-06-10"}]})


@pytest.fixture
def sources(monkeypatch):
    async def rest(settings, service, method, payload):
        assert (method, payload["id"], payload["classCode"]) == ("BondBy", "RU000A105CM4", "TQCB")
        return {"instrument": {"ticker": "RU000A105CM4", "classCode": "TQCB", "uid": "novotrans", "name": "ХК Новотранс 001P-03",
                               "isin": "RU000A105CM4", "nominal": money(500), "lot": 1, "aciValue": money(3.85),
                               "couponQuantityPerYear": 4, "maturityDate": "2027-10-26T00:00:00Z", "amortizationFlag": True,
                               "apiTradeAvailableFlag": True, "tradingStatus": "SECURITY_TRADING_STATUS_NORMAL_TRADING",
                               "brand": {"logoName": "novotrans.png", "logoBaseColor": "#4FA8D8"}}}

    async def account(settings, method, payload):
        return {"positions": [{"instrumentUid": "novotrans", "quantity": money(2), "currentPrice": money(485.35),
                               "currentNkd": money(3.85), "averagePositionPrice": money(480)}]}

    FakeGateway.fail = False
    monkeypatch.setattr(card_module, "_rest", rest)
    monkeypatch.setattr(card_module, "_account_read", account)
    monkeypatch.setattr(card_module, "TInvestMCPGateway", FakeGateway)
    return Settings(openrouter_api_key="x", t_invest_token="t", sandbox_account_id="acc")


def test_card_has_price_yield_coupon_offer_rating_and_holding(sources):
    card = asyncio.run(card_module.bond_card(sources, "RU000A105CM4_TQCB", FakeKnowledge()))
    assert (card["name"], card["issuer"], card["logo"]) == ("ХК Новотранс 001P-03", "ХК Новотранс", "novotrans.png")
    assert (card["price_pct"], card["price_rub"], card["yield_pct"], card["nkd_rub"]) == (97.07, 485.35, 18.6, 3.85)
    assert (card["next_coupon_date"], card["next_coupon_rub"], card["coupon_rate_pct"]) == (SOON, 14.65, 11.72)
    assert (card["offer_date"], card["offer_kind"]) == (LATER, "Выкуп по требованию владельцев")
    assert (card["maturity"], card["amortization"], card["trading"]) == ("2027-10-26", True, True)
    assert (card["rating"], card["rating_agency"]) == ("AA-(RU)", "АКРА")
    assert (card["held_quantity"], card["held_value_rub"], card["held_pnl_rub"]) == (2, 978.4, 10.7)


def test_card_still_comes_when_market_data_and_ratings_fail(sources):
    FakeGateway.fail = True
    card = asyncio.run(card_module.bond_card(sources, "RU000A105CM4_TQCB", None))
    assert card["name"] == "ХК Новотранс 001P-03" and card["price_pct"] is None and card["yield_pct"] is None
    assert card["rating"] is None and card["held_quantity"] == 2


def test_unknown_or_malformed_issue_is_rejected(sources):
    with pytest.raises(ValueError):
        asyncio.run(card_module.bond_card(sources, "../etc", None))


def test_card_lists_upcoming_coupons(sources):
    card = asyncio.run(card_module.bond_card(sources, "RU000A105CM4_TQCB", None))
    assert card["coupons"] == [{"date": SOON, "amount_rub": 14.65}]

import asyncio
import json
from dataclasses import replace
from datetime import date, timedelta
from decimal import Decimal as D

import pytest

from bond_agent.config import Settings
from bond_agent.monitor import Account
from bond_agent.rebalance_policy import make_rebalance_decision
from bond_agent.rebalance_sources import (
    RebalanceDataUnavailable, daily_volume, latest_rating, load_rebalance_inputs,
    require_no_active_orders, sector_allowed,
)
from test_rebalance_policy import NOW, bond, holding, plan, profile


def test_rating_uses_current_issue_or_issuer_and_lower_current_agency():
    matches = [
        {"subject_name": "Компания0", "agency": "АКРА", "date": "2026-01-01", "rating": "BBB(RU)"},
        {"subject_name": "Компания0", "agency": "АКРА", "date": "2026-11-01", "rating": "A(RU)"},
        {"subject_name": "Компания0", "agency": "Эксперт РА", "date": "02.11.2026", "rating": "ruA-"},
        {"subject_name": "Другой", "agency": "АКРА", "date": "2026-11-01", "rating": "AAA(RU)"},
    ]
    assert latest_rating(matches, bond().name, NOW.date()) == "A-"
    matches.append({"subject_name": "Компания0", "object_name": "Компания0 001Р-01", "agency": "АКРА", "date": "2026-11-03", "rating": "BBB+(RU)"})
    assert latest_rating(matches, bond().name, NOW.date()) == "BBB+"


@pytest.mark.parametrize("bad", [
    {"rating": "отозван", "date": "2026-11-10"},
    {"rating": "A", "date": "2023-01-01"},
    {"rating": "A", "date": "2030-01-01"},
    {"rating": "A", "date": ""},
    {"rating": "A", "date": "2026-11-10", "object_name": "Компания0 002Р-01", "isin": "RU_OTHER"},
])
def test_unusable_ratings_are_not_promoted_to_verified(bad):
    row = {"subject_name": "Компания0", "agency": "АКРА", **bad}
    assert latest_rating([row], bond().name, NOW.date(), "RU_CORRECT") == ""


def test_withdrawal_is_not_replaced_by_previous_good_rating():
    rows = [{"subject_name": "Компания0", "agency": "АКРА", "date": "2026-11-01", "rating": "A"},
            {"subject_name": "Компания0", "agency": "АКРА", "date": "2026-11-10", "rating": "отозван"}]
    assert latest_rating(rows, bond().name, NOW.date()) == ""


def test_daily_volume_uses_completed_days_and_counts_missing_days_as_zero():
    rows = [{"time": f"2026-11-{day}T00:00:00Z", "volume": 100, "isComplete": True} for day in (16, 17, 18, 19, 20)]
    assert daily_volume({"candles": rows}, NOW) == 100
    rows[0]["isComplete"] = False
    rows.append({"time": NOW.isoformat(), "volume": 1000000, "isComplete": True})
    assert daily_volume({"candles": rows}, NOW) == 80
    assert daily_volume({"candles": rows[2:4]}, NOW) == 0


def test_live_quote_adapter_keeps_points_lots_accrued_and_exchange_time(monkeypatch):
    from bond_agent import rebalance_sources as module
    from types import SimpleNamespace
    module._volume_cache.clear()
    async def read(settings, service, method, args):
        assert service == "MarketDataService"
        if method == "GetOrderBook":
            return {"orderbookTs": NOW.isoformat(),
                    "bids": [{"price": {"units": "99", "nano": 900000000}, "quantity": 7}],
                    "asks": [{"price": {"units": "100", "nano": 0}, "quantity": 9}]}
        assert method == "GetCandles" and args["candleSourceType"] == "CANDLE_SOURCE_EXCHANGE"
        return {"candles": [{"time": f"2026-11-{day}T00:00:00Z", "isComplete": True, "volume": 100} for day in range(16, 21)]}
    monkeypatch.setattr(module, "read", read)
    result = asyncio.run(module._quote(SimpleNamespace(t_invest_mcp_url="sandbox"), bond(lot=10), NOW))
    assert result.bid_pct == D("99.9") and result.ask_pct == 100
    assert result.bid_lots == 7 and result.ask_lots == 9 and result.daily_volume_lots == 100
    assert result.quoted_at == NOW and result.unit("buy") == 1010 and result.lot == 10


def test_excluded_sectors_understand_profile_keys_and_labels():
    assert not sector_allowed("Самолет 001Р-01", ["Девелопмент"])
    assert not sector_allowed("РЕСО-Лизинг БО-П08", ["leasing"])
    assert sector_allowed("Компания 001Р-01", ["Девелопмент"])


def test_active_orders_or_missing_order_snapshot_prevent_a_new_plan(monkeypatch):
    async def read(*args):
        return {"orders": [{"orderId": "open"}]}
    monkeypatch.setattr("bond_agent.rebalance_sources.read", read)
    with pytest.raises(RebalanceDataUnavailable, match="активные"):
        asyncio.run(require_no_active_orders(None, "account"))


def test_market_date_is_moscow_so_a_rating_assigned_today_counts_after_midnight():
    from datetime import datetime, timezone
    from bond_agent.rebalance_sources import market_today
    # 00:58 по Москве 28 ноября — на сервере (UTC) ещё 27-е.
    night = datetime(2026, 11, 27, 21, 58, tzinfo=timezone.utc)
    assert market_today(night) == date(2026, 11, 28)
    assert market_today(datetime(2026, 11, 27, 20, 59, tzinfo=timezone.utc)) == date(2026, 11, 27)
    today_rating = [{"subject_name": "Компания0", "agency": "АКРА", "date": "2026-11-28", "rating": "A(RU)"}]
    assert latest_rating(today_rating, bond().name, market_today(night)) == "A"
    # По дате сервера тот же рейтинг был «из будущего» и отбрасывался.
    assert latest_rating(today_rating, bond().name, night.date()) == ""


def test_loader_reads_catalog_ratings_quotes_and_free_money_without_trading(tmp_path, monkeypatch):
    from bond_agent import rebalance_sources as module
    # Дата рынка — московская: тест не зависит от часового пояса машины и времени запуска.
    today = module.market_today()
    seen = []
    row = {"ticker": "B0", "classCode": "TQCB", "name": "Компания0 001Р-01", "isin": "RU_CORRECT",
           "maturityDate": (today + timedelta(days=400)).isoformat(), "nominal": {"units": "1000", "currency": "rub"},
           "aciValue": {"units": "10"}, "lot": 1, "apiTradeAvailableFlag": True}
    class Gateway:
        async def call(self, name, args):
            seen.append(name)
            if name == "invest_get_positions":
                data = {"money": [{"currency": "rub", "units": "100000"}], "blocked": [{"currency": "rub", "units": "1000"}]}
            elif name == "invest_get_market_values":
                data = {"instruments": [{"ticker": "B0", "classCode": "TQCB", "values": [{"type": "INSTRUMENT_VALUE_YIELD", "value": {"value": "18"}}]}]}
            else:
                pytest.fail(f"Unexpected call: {name}")
            return json.dumps({"structuredContent": data})
        async def full_bond_catalog(self, args):
            return [row]
    class Knowledge:
        async def call(self, name, args):
            assert name == "lookup_credit_ratings"
            return json.dumps({"matches": [{"subject_name": "Компания0", "agency": "АКРА", "date": today.isoformat(), "rating": "A(RU)"}]})
    class Sources:
        knowledge = Knowledge()
        def __init__(self, *args): pass
        async def _gw(self): return Gateway()
        async def aclose(self): seen.append("closed")
    async def read(settings, service, method, args):
        seen.append(method)
        assert method == "GetOrders"
        return {"orders": []}
    async def quote(settings, b, now):
        return replace(b, bid_pct=D("99.9"), ask_pct=D(100), bid_lots=100, ask_lots=100,
                       daily_volume_lots=D(1000), quoted_at=now)
    monkeypatch.setattr(module, "LiveSources", Sources)
    monkeypatch.setattr(module, "read", read)
    monkeypatch.setattr(module, "_quote", quote)
    settings = Settings(_env_file=None, openrouter_api_key="test", t_invest_token="test", basket_path=tmp_path / "basket.json")
    account = Account("s", D(100000))
    data = asyncio.run(load_rebalance_inputs(settings, account, profile()))
    assert data.reserved == 1000 and len(data.bonds) == 1 and data.bonds[0].rating == "A"
    result = make_rebalance_decision(account, profile(), data.bonds, reserved=data.reserved)
    assert result.actions and result.actions[0].side == "buy"
    assert seen[-1] == "closed"
    assert not any("post_order" in name or "PostOrder" in name for name in seen)


def test_government_floor_is_funded_before_corporate_topups():
    gov = bond(100, name="ОФЗ 26241", issuer="офз", government=True, rating="AAA", yield_pct=16)
    corps = [bond(i) for i in range(10)]
    result = plan(Account("s", D(100000)), [gov, *corps], profile(min_gov_share_pct=30))
    assert result.actions[0].instrument_id == gov.instrument_id
    assert D(str(result.actions[0].amount_rub)) > 29000
    assert sum(D(str(a.amount_rub)) for a in result.actions) < 98500


def test_government_floor_can_require_risk_reduction_without_yield_gain():
    gov = bond(100, name="ОФЗ 26241", issuer="офз", government=True, rating="AAA", yield_pct=16)
    corps = [bond(i) for i in range(10)]
    account = Account("s", D(100), [holding(b, 9) for b in corps])
    result = plan(account, [gov, *corps], profile(min_gov_share_pct=30))
    assert result.stage == "risk" and result.actions and all(a.side == "sell" for a in result.actions)


def test_foreign_nominal_and_unavailable_trading_do_not_create_sells():
    for b in [bond(currency="usd"), bond(tradable=False)]:
        result = plan(Account("s", D(100), [holding(b, 100)]), [b])
        assert not result.actions

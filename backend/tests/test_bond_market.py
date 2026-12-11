"""График и стакан карточки облигации: только чтение, цены в % номинала."""
import asyncio

import pytest

from bond_agent import bond_market as market
from bond_agent.config import Settings
from bond_agent.source_cache import SourceCache


def q(value):
    units, _, frac = f"{value:.2f}".partition(".")
    return {"units": units, "nano": int(frac) * 10_000_000}


SETTINGS = Settings(openrouter_api_key="x", t_invest_token="t")


def test_chart_returns_closes_and_change(monkeypatch, tmp_path):
    calls = []

    async def rest(settings, service, method, payload):
        calls.append((method, payload["interval"]))
        return {"candles": [{"time": "2026-06-01T07:00:00Z", "close": q(95)}, {"time": "2026-11-20T07:00:00Z", "close": q(97.85)}]}

    monkeypatch.setattr(market, "_rest", rest)
    chart = asyncio.run(market.bond_chart(SETTINGS, "RU000A105CM4_TQCB", "6m", cache=SourceCache(tmp_path / "cache.db")))
    assert calls == [("GetCandles", "CANDLE_INTERVAL_DAY")]
    assert [p["price_pct"] for p in chart["points"]] == [95.0, 97.85] and chart["change_pct"] == 3.0


def test_day_chart_keeps_last_trading_day(monkeypatch, tmp_path):
    async def rest(settings, service, method, payload):
        return {"candles": [{"time": "2026-11-19T15:00:00Z", "close": q(96)}, {"time": "2026-11-20T07:00:00Z", "close": q(97)},
                            {"time": "2026-11-20T08:00:00Z", "close": q(97.5)}]}

    monkeypatch.setattr(market, "_rest", rest)
    chart = asyncio.run(market.bond_chart(SETTINGS, "RU000A105CM4_TQCB", "day", cache=SourceCache(tmp_path / "cache.db")))
    assert [p["price_pct"] for p in chart["points"]] == [97.0, 97.5]


def test_order_book_drops_empty_levels(monkeypatch):
    async def rest(settings, service, method, payload):
        assert method == "GetOrderBook" and payload["depth"] == 10
        return {"bids": [{"price": q(97), "quantity": "120"}, {"price": q(0), "quantity": "5"}], "asks": [{"price": q(97.15), "quantity": "40"}]}

    monkeypatch.setattr(market, "_rest", rest)
    book = asyncio.run(market.bond_order_book(SETTINGS, "RU000A105CM4_TQCB"))
    assert book["bids"] == [{"price_pct": 97.0, "quantity": 120}] and book["asks"] == [{"price_pct": 97.15, "quantity": 40}]


def test_malformed_id_is_rejected():
    with pytest.raises(ValueError):
        asyncio.run(market.bond_order_book(SETTINGS, "../etc"))

@pytest.mark.asyncio
async def test_chart_cache_joins_reads_and_isolates_credentials_and_periods(monkeypatch, tmp_path):
    calls = []
    cache = SourceCache(tmp_path / "cache.db")

    async def rest(settings, service, method, payload):
        calls.append((settings.t_invest_token, payload["interval"]))
        await asyncio.sleep(0)
        return {"candles": [{"time": "2026-11-20T08:00:00Z", "close": q(97)}]}

    monkeypatch.setattr(market, "_rest", rest)
    async def chart(settings=SETTINGS, period="day"):
        return await market.bond_chart(settings, "OFZ_TQOB", period, cache=cache)

    first, parallel = await asyncio.gather(chart(), chart())
    assert first == parallel == await chart()
    assert len(calls) == 1
    await chart(period="month")
    await chart(SETTINGS.model_copy(update={"t_invest_token": "second-credential"}))
    assert len(calls) == 3


@pytest.mark.asyncio
async def test_chart_failure_and_empty_candles_can_be_retried(monkeypatch, tmp_path):
    cache = SourceCache(tmp_path / "cache.db")
    replies = iter([TimeoutError(), [], [{"time": "2026-11-20T08:00:00Z", "close": q(97)}]])

    async def rest(*args):
        reply = next(replies)
        if isinstance(reply, Exception):
            raise reply
        return {"candles": reply}

    monkeypatch.setattr(market, "_rest", rest)
    async def chart():
        return await market.bond_chart(SETTINGS, "OFZ_TQOB", "day", cache=cache)

    with pytest.raises(TimeoutError):
        await chart()
    assert not (await chart())["points"]
    assert (await chart())["points"]

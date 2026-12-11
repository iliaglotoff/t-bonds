"""Способ покупки облигаций из профиля клиента.

«По рынку» — заявка исполняется сразу по текущей цене. «Лимитная по средней цене недели» — заявка
не дороже средневзвешенной по объёму цены за последние семь дней. Способ выбирает клиент в анкете;
код только считает цену и ставит её в заявку, которую клиент затем подтверждает.
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from decimal import ROUND_DOWN, Decimal
from typing import Any

import httpx

from .basket import Basket
from .concurrency import bounded_map
from .declaration import InvestmentDeclaration
from .invest_read import read

MARKET = "market"
WEEK_VWAP = "week_vwap"
DEFAULT_PRICE_STEP = Decimal("0.01")


def _number(value: Any) -> Decimal | None:
    """Цена свечи: {"units": "99", "nano": 250000000} или число."""
    try:
        if isinstance(value, dict):
            if value.get("value") not in (None, ""):
                return Decimal(str(value["value"]))
            return Decimal(str(value.get("units") or 0)) + Decimal(str(value.get("nano") or 0)) / Decimal(10**9)
        return Decimal(str(value))
    except Exception:  # noqa: BLE001
        return None


def week_vwap(candles: list[dict], now: datetime) -> Decimal | None:
    """Средневзвешенная по объёму цена за последние семь дней, % номинала.

    Цена дня — среднее максимума, минимума и закрытия, вес — объём торгов. Дни без сделок не участвуют.
    None — за неделю не было ни одной сделки: средней цены нет.
    """
    since = now - timedelta(days=7)
    money, volume = Decimal(0), Decimal(0)
    for candle in candles:
        try:
            when = datetime.fromisoformat(str(candle.get("time")).replace("Z", "+00:00"))
        except (TypeError, ValueError):
            continue
        if when.tzinfo is None or not since <= when <= now:
            continue
        prices = [_number(candle.get(key)) for key in ("high", "low", "close")]
        traded = _number(candle.get("volume"))
        if traded is None or traded <= 0 or any(p is None or p <= 0 for p in prices):
            continue
        money += sum(prices, Decimal(0)) / 3 * traded
        volume += traded
    return money / volume if volume > 0 else None


def limit_price(price: Decimal, step: Decimal | None) -> Decimal:
    """Цена лимитной заявки на покупку: вниз до шага цены, чтобы не выйти за рассчитанную."""
    step = step if step and step > 0 else DEFAULT_PRICE_STEP
    return (price / step).to_integral_value(rounding=ROUND_DOWN) * step


async def apply_buy_policy(settings, basket: Basket, declaration: InvestmentDeclaration | None) -> None:
    """Записывает в корзину способ покупки из профиля и, для лимитных заявок, цену каждой бумаги."""
    mode = declaration.buy_price_mode if declaration is not None else MARKET
    basket.price_policy = mode
    if mode != WEEK_VWAP:
        return
    now = datetime.now(timezone.utc)

    async def average(leg) -> Decimal | None:
        try:
            data = await asyncio.wait_for(read(settings, "MarketDataService", "GetCandles", {
                "instrumentId": leg.instrument_id, "interval": "CANDLE_INTERVAL_DAY",
                "candleSourceType": "CANDLE_SOURCE_EXCHANGE",
                "from": (now - timedelta(days=8)).isoformat(), "to": now.isoformat(),
            }), 8)
        except (OSError, RuntimeError, ValueError, PermissionError, asyncio.TimeoutError, httpx.HTTPError):
            return None
        return week_vwap(data.get("candles") or [], now)

    averages = await bounded_map(average, basket.legs, limit=6)
    for leg, vwap in zip(basket.legs, averages):
        # За неделю не было сделок — не дороже цены, которую клиент видит в подборке.
        price = vwap if vwap is not None else Decimal(str(leg.price_pct))
        step = Decimal(str(leg.price_step)) if leg.price_step else None
        leg.limit_price_pct = float(limit_price(price, step))

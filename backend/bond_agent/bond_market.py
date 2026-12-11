"""График цены и стакан облигации для карточки актива. Только чтение T‑Invest."""
from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from typing import Any

from .config import Settings
from .portfolio_view import _q, _rest
from .source_cache import SourceCache, source_key

INSTRUMENT_ID = re.compile(r"^[A-Za-z0-9]+_[A-Za-z0-9]+$")

# Период графика → глубина и шаг свечей (в пределах ограничений GetCandles).
CHART_PERIODS: dict[str, tuple[timedelta, str]] = {
    "day": (timedelta(days=1), "CANDLE_INTERVAL_5_MIN"),
    "week": (timedelta(days=7), "CANDLE_INTERVAL_HOUR"),
    "month": (timedelta(days=31), "CANDLE_INTERVAL_4_HOUR"),
    "6m": (timedelta(days=183), "CANDLE_INTERVAL_DAY"),
    "year": (timedelta(days=365), "CANDLE_INTERVAL_DAY"),
    "all": (timedelta(days=365 * 2), "CANDLE_INTERVAL_WEEK"),
}


def _check(instrument_id: str) -> None:
    if not INSTRUMENT_ID.fullmatch(instrument_id):
        raise ValueError("Неизвестный выпуск")


def _iso(moment: datetime) -> str:
    return moment.isoformat().replace("+00:00", "Z")


async def bond_chart(settings: Settings, instrument_id: str, period: str, *, cache: SourceCache | None = None) -> dict[str, Any]:
    """Reuse public candles briefly. Never share account positions, quotes for orders or an order book here."""
    _check(instrument_id)
    period = period if period in CHART_PERIODS else "6m"
    key = source_key("bond-price-chart-v1", settings.t_invest_mcp_url, settings.t_invest_token, instrument_id, period)
    return await (cache or SourceCache()).get_or_load(
        key, lambda: _load_chart(settings, instrument_id, period), ttl=30, cacheable=lambda chart: bool(chart["points"]),
    )


async def _load_chart(settings: Settings, instrument_id: str, period: str) -> dict[str, Any]:
    span, interval = CHART_PERIODS[period]
    now = datetime.now(timezone.utc)
    start = now - span
    if period == "day":
        start = now - timedelta(days=4)  # выходные: берём последний день, когда были сделки
    data = await _rest(settings, "MarketDataService", "GetCandles", {
        "instrumentId": instrument_id, "from": _iso(start), "to": _iso(now), "interval": interval,
    })
    candles = [c for c in data.get("candles") or [] if isinstance(c, dict) and c.get("time") and isinstance(c.get("close"), dict)]
    if period == "day" and candles:
        last_day = str(candles[-1]["time"])[:10]
        candles = [c for c in candles if str(c["time"])[:10] == last_day]
    points = [{"t": str(c["time"]), "price_pct": float(_q(c["close"]))} for c in candles]
    points = [p for p in points if p["price_pct"] > 0]
    change = None
    if len(points) >= 2 and points[0]["price_pct"]:
        change = round((points[-1]["price_pct"] / points[0]["price_pct"] - 1) * 100, 2)
    return {"instrument_id": instrument_id, "period": period,
            "points": points, "change_pct": change}


async def bond_order_book(settings: Settings, instrument_id: str, depth: int = 10) -> dict[str, Any]:
    """Лучшие заявки на покупку и продажу: цена в % номинала и количество в лотах."""

    _check(instrument_id)
    book = await _rest(settings, "MarketDataService", "GetOrderBook", {"instrumentId": instrument_id, "depth": depth})

    def side(rows: Any) -> list[dict[str, Any]]:
        out = []
        for r in rows or []:
            price = float(_q(r.get("price"))) if isinstance(r, dict) else 0.0
            qty = int(r.get("quantity") or 0) if isinstance(r, dict) else 0
            if price > 0 and qty > 0:
                out.append({"price_pct": price, "quantity": qty})
        return out

    return {"instrument_id": instrument_id, "bids": side(book.get("bids")), "asks": side(book.get("asks"))}

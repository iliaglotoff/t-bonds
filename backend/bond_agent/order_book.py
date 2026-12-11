"""Можно ли купить выпуск прямо сейчас: предложения продавцов в биржевом стакане.

Подбор смотрит в стакан до того, как показать корзину клиенту. Выпуск без продавцов или с ценой
продавцов заметно выше цены подборки в корзину не попадает; остальные оцениваются по цене
продавцов, а количество ограничено тем, что реально выставлено на продажу. Цена в корзине — уровень стакана,
на котором набирается нужное количество: заявка уходит по этой цене и исполняется целиком.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Any

from .config import Settings
from .invest_read import read

BOOK_DEPTH = 20


@dataclass(frozen=True)
class Offer:
    price_pct: Decimal  # лучшая цена продавцов, % номинала
    lots: int           # сколько лотов продают не дороже этой цены плюс допуск
    # Уровни стакана в пределах допуска, от лучшей цены: (цена, лоты). Пусто — один уровень по лучшей цене.
    levels: tuple[tuple[Decimal, int], ...] = field(default=(), compare=False)

    def _ladder(self) -> tuple[tuple[Decimal, int], ...]:
        return self.levels or ((self.price_pct, self.lots),)

    def price_for(self, lots: int) -> Decimal:
        """Цена, не дороже которой в стакане продают столько лотов: по ней заявка исполнится целиком."""

        offered = 0
        for price, size in self._ladder():
            offered += size
            if offered >= lots:
                return price
        return self._ladder()[-1][0]

    def lots_at(self, price_pct: Decimal) -> int:
        """Сколько лотов продают не дороже этой цены."""

        return sum(size for price, size in self._ladder() if price <= price_pct)


def best_offer(book: dict[str, Any], tolerance: Decimal) -> Offer | None:
    """Лучшая цена продавцов и объём рядом с ней. None — продавцов нет."""

    from .trading import _book_price

    asks: list[tuple[Decimal, int]] = []
    for level in book.get("asks") or []:
        price = _book_price(level)
        try:
            lots = int(level.get("quantity") or 0) if isinstance(level, dict) else 0
        except (TypeError, ValueError):
            lots = 0
        if price is not None and price > 0 and lots > 0:
            asks.append((price, lots))
    if not asks:
        return None
    best = min(price for price, _ in asks)
    near = tuple(sorted((price, lots) for price, lots in asks if price <= best + tolerance))
    return Offer(best, sum(lots for _, lots in near), near)


async def buyable(settings: Settings, instrument_id: str, last_price_pct: Decimal) -> Offer | None:
    """Предложение, по которому выпуск можно купить сейчас. None — купить по цене подборки нельзя.

    Цена продавцов выше цены подборки больше чем на допуск заявки — тоже None: при подтверждении
    такая заявка всё равно не ушла бы, клиент видел другую цену.
    """

    from .trading import LIMIT_PRICE_TOLERANCE_PP

    book = await read(settings, "MarketDataService", "GetOrderBook", {"instrumentId": instrument_id, "depth": BOOK_DEPTH})
    offer = best_offer(book, LIMIT_PRICE_TOLERANCE_PP)
    if offer is None or offer.price_pct > last_price_pct + LIMIT_PRICE_TOLERANCE_PP:
        return None
    return offer


def priced_at_offer(row: dict[str, Any], offer: Offer, today: date, price_pct: Decimal | None = None) -> dict[str, Any]:
    """Выпуск по цене продавцов: лучшей или той, что нужна под объём покупки. Если она выше цены подборки,
    доходность уменьшаем на переплату, разложенную на срок до погашения: завышенную доходность клиенту не показываем."""

    market = dict(row["m"])
    last = Decimal(str(market["price"]))
    price = offer.price_pct if price_pct is None else price_pct
    extra = price - last
    if extra > 0 and market.get("yield") is not None:
        try:
            years = max((date.fromisoformat(str(row.get("maturityDate", ""))[:10]) - today).days / 365.25, 0.5)
        except ValueError:
            years = 0.5
        market["yield"] = float(market["yield"]) - float(extra) / years
    market["price"] = float(price)
    return {**row, "m": market}

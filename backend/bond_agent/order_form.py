"""Read-only data for the guided order editor. Never creates or submits orders."""
from __future__ import annotations

import asyncio
import re
from decimal import Decimal, InvalidOperation

from .config import Settings
from .invest_read import read
from .portfolio_view import _q


def instrument(row: dict) -> dict:
    return {"id": f"{row['ticker']}_{row['classCode']}", "name": str(row.get("name") or row["ticker"]),
            "isin": str(row.get("isin") or "")}


async def search(settings: Settings, query: str) -> list[dict]:
    data = await read(settings, "InstrumentsService", "FindInstrument", {
        "query": query, "instrumentKind": "INSTRUMENT_TYPE_BOND", "apiTradeAvailableFlag": True,
    })
    rows = [r for r in data.get("instruments", []) if isinstance(r, dict) and r.get("ticker") and r.get("classCode")
            and r.get("instrumentType", "bond") == "bond" and r.get("apiTradeAvailableFlag", True)]
    rows.sort(key=lambda r: (not str(r["classCode"]).startswith("TQ"), r.get("name", "")))
    seen: set[str] = set()
    result = []
    for row in rows:
        # Prefer the main trading board when the same issue is listed more than once.
        if row["ticker"] not in seen:
            seen.add(row["ticker"])
            result.append(instrument(row))
    return result[:20]


def _positive(value: Decimal) -> float | None:
    return float(value) if value.is_finite() and value > 0 else None


def _lots(data: dict, sell: bool) -> int | None:
    try:
        raw = (data.get("sellLimits") or {}).get("sellMaxLots") if sell else (data.get("buyLimits") or {}).get("buyMaxLots")
        value = Decimal(str(raw))
        return int(value) if value.is_finite() and value >= 0 and value == int(value) else None
    except (InvalidOperation, ValueError, TypeError, OverflowError):
        return None


def price_corridor(book: dict | None) -> tuple[Decimal, Decimal] | None:
    """Границы цены, % номинала, в которых биржа сегодня принимает лимитные заявки (limitDown–limitUp стакана)."""

    if not isinstance(book, dict):
        return None
    down, up = _q(book.get("limitDown")), _q(book.get("limitUp"))
    return (down, up) if 0 < down < up else None


async def form(settings: Settings, instrument_id: str, direction: str, *, include_price_limits: bool = False) -> dict:
    if not re.fullmatch(r"[A-Za-z0-9]+_[A-Za-z0-9]+", instrument_id):
        raise ValueError("Выберите облигацию из результатов поиска")
    ticker, board = instrument_id.rsplit("_", 1)
    data = await read(settings, "InstrumentsService", "BondBy", {
        "idType": "INSTRUMENT_ID_TYPE_TICKER", "id": ticker, "classCode": board,
    })
    bond = data.get("instrument") or {}
    if bond.get("ticker") != ticker or bond.get("classCode") != board or not bond.get("apiTradeAvailableFlag", False):
        raise ValueError("Эта облигация недоступна для заявок через T-Invest")
    if str(bond.get("currency", "")).lower() != "rub":
        raise ValueError("Сейчас форма поддерживает облигации в рублях")
    lot = int(bond.get("lot") or 0)
    if lot < 1:
        raise ValueError("T-Invest не вернул размер лота")
    book, limits = await asyncio.gather(
        read(settings, "MarketDataService", "GetOrderBook", {"instrumentId": instrument_id, "depth": 1}),
        read(settings, "OrdersService", "GetMaxLots", {"accountId": settings.sandbox_account_id, "instrumentId": instrument_id}),
        return_exceptions=True,
    )
    sell = direction == "ORDER_DIRECTION_SELL"
    book = book if isinstance(book, dict) else {}
    rows = book.get("bids" if sell else "asks") or []
    price = _q(rows[0].get("price")) if rows else Decimal(0)
    note = "Цена спроса из стакана" if sell else "Цена предложения из стакана"
    if price <= 0:
        note = "В стакане нет цены. Обновите котировку или укажите свой лимит."
    available = _lots(limits, sell) if isinstance(limits, dict) else None
    if available is None:
        note += " Доступное количество проверим перед подтверждением."
    accrued = _q(bond.get("aciValue")) if isinstance(bond.get("aciValue"), dict) else None
    step = _q(bond.get("minPriceIncrement"))
    result = {"account_id": settings.sandbox_account_id, "environment": "sandbox" if settings.is_sandbox else "production",
            "instrument": instrument(bond), "lot_size": lot, "nominal_rub": _positive(_q(bond.get("nominal"))),
            "accrued_rub": float(accrued) if accrued is not None else None,
            "price_step": str(step) if step > 0 else None, "suggested_price": str(price) if price > 0 else None,
            "available_lots": available, "quoted_at": book.get("orderbookTs") or None, "note": note}
    if include_price_limits:
        corridor = price_corridor(book)
        if corridor:
            result["minimum_points"], result["maximum_points"] = map(str, corridor)
    return result


def market_context(book: dict | None, limits: dict | None, sell: bool) -> dict:
    """Рыночная цена и доступный объём для экрана изменения заявки. Любое поле может быть None: экран его скроет."""

    last = _q((book or {}).get("lastPrice")) if isinstance(book, dict) else Decimal(0)
    if last <= 0 and isinstance(book, dict):
        last = _q(book.get("closePrice"))
    money = _q(((limits or {}).get("buyLimits") or {}).get("buyMoneyAmount")) if isinstance(limits, dict) else Decimal(0)
    return {
        "last_price": format(last.normalize(), "f") if last > 0 else None,
        # Свободные деньги для покупки без учёта этой заявки; у продажи — лоты, которые можно продать.
        "buy_money_rub": float(money) if not sell and money > 0 else None,
        "sell_max_lots": _lots(limits, True) if sell and isinstance(limits, dict) else None,
    }


def change_form(row: dict, info: dict, price_value: Decimal) -> dict:
    """Данные для изменения активной заявки: остаток лотов и её цена за бумагу в тех единицах, в которых её вводят.

    row — заявка из списка активных, info — карточка бумаги, price_value — сумма заявки в рублях.
    Цену считаем из суммы заявки (сумма = цена × количество): у облигации это проценты номинала, у остальных
    бумаг рубли. Так форма показывает то же число, что и карточка заявки. Ничего не отправляет.
    """

    if str(row.get("orderType") or "ORDER_TYPE_LIMIT") != "ORDER_TYPE_LIMIT":
        raise ValueError("Изменить можно только лимитную заявку")
    try:
        requested = int(Decimal(str(row.get("lotsRequested") or 0)))
        executed = int(Decimal(str(row.get("lotsExecuted") or 0)))
        lot = int(Decimal(str(info.get("lot") or 0)))
    except (InvalidOperation, ValueError, TypeError, OverflowError) as exc:
        raise ValueError("T-Invest не вернул количество лотов заявки") from exc
    if lot < 1 or requested < 1 or requested - executed < 1:
        raise ValueError("В заявке не осталось лотов для изменения")
    if not price_value.is_finite() or price_value <= 0:
        raise ValueError("T-Invest не вернул цену заявки")
    bond = str(info.get("instrumentType") or "") == "bond"
    nominal = _q(info.get("nominal")) if bond else Decimal(0)
    if bond and nominal <= 0:
        raise ValueError("T-Invest не вернул номинал облигации")
    price = price_value / (requested * lot)
    if bond:
        price = price / nominal * 100
    step = _q(info.get("minPriceIncrement"))
    if step > 0:   # сумма хранится в копейках: возвращаем цену на сетку шагов
        price = (price / step).quantize(Decimal(1)) * step
    brand = info.get("brand") or {}
    return {
        "order_id": str(row.get("orderId") or ""), "instrument": str(row.get("instrumentName") or info.get("name") or "Заявка"),
        "direction": row.get("direction"), "lots": requested - executed, "lot_size": lot,
        "price": format(price.normalize(), "f"), "price_type": "PRICE_TYPE_POINT" if bond else "PRICE_TYPE_CURRENCY",
        "price_unit": "% номинала" if bond else "₽", "price_step": format(step.normalize(), "f") if step > 0 else None,
        "nominal_rub": _positive(nominal) if bond else None,
        "logo": brand.get("logoName"), "logo_color": brand.get("logoBaseColor"),
    }

"""Логотипы эмитентов для карточек чата: корзина и таблица подбора.

Бренд (имя файла логотипа и фирменный цвет) берётся из карточки облигации T‑Invest.
Это оформление, поэтому любая ошибка или задержка — просто «без логотипа».
"""

from __future__ import annotations

import asyncio
from typing import Any

from .config import Settings
from .portfolio_view import _rest

_cache: dict[str, dict[str, str] | None] = {}
LOOKUP_TIMEOUT = 6.0


async def _brand(settings: Settings, instrument_id: str) -> dict[str, str] | None:
    if instrument_id in _cache:
        return _cache[instrument_id]
    ticker, _, class_code = instrument_id.rpartition("_")
    if not ticker or not class_code:
        return None
    data = await _rest(settings, "InstrumentsService", "BondBy",
                       {"idType": "INSTRUMENT_ID_TYPE_TICKER", "classCode": class_code, "id": ticker})
    brand = (data.get("instrument") or {}).get("brand") or {}
    result = {"logo": str(brand["logoName"]), "color": str(brand.get("logoBaseColor") or "")} if brand.get("logoName") else None
    _cache[instrument_id] = result
    return result


async def brands_for(
    settings: Settings, instrument_ids: list[str | None], *, timeout: float = LOOKUP_TIMEOUT,
) -> list[dict[str, str] | None]:
    """Бренды в том же порядке, что и идентификаторы «ТИКЕР_КЛАСС»; None — логотипа нет."""

    async def one(instrument_id: str | None) -> dict[str, str] | None:
        if not instrument_id:
            return None
        try:
            return await _brand(settings, instrument_id)
        except Exception:  # noqa: BLE001
            return None

    # Не отменяем поиск по таймауту: запоздавший ответ ляжет в кеш, и в следующий раз логотип будет.
    tasks = [asyncio.ensure_future(one(i)) for i in instrument_ids]
    if tasks:
        await asyncio.wait(tasks, timeout=timeout)
    return [t.result() if t.done() and not t.cancelled() else (_cache.get(i) if i else None)
            for t, i in zip(tasks, instrument_ids)]


async def attach_basket_brands(settings: Settings, basket: Any) -> bool:
    """Проставляет logo/logo_color бумагам корзины; True, если что-то изменилось."""

    legs = [leg for leg in basket.legs if not leg.logo]
    if not legs:
        return False
    found = await brands_for(settings, [leg.instrument_id for leg in legs])
    for leg, brand in zip(legs, found):
        if brand:
            leg.logo, leg.logo_color = brand["logo"], brand["color"] or None
    return any(found)

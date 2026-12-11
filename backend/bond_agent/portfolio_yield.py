"""Доходность облигаций на счёте: основа прогноза инвестиционных целей. Только чтение."""
from __future__ import annotations

import asyncio
import time
from decimal import Decimal
from typing import Any

from .bond_research import sane_yield
from .concurrency import market_batches
from .config import Settings
from .mcp_gateway import TInvestMCPGateway
from .portfolio_analytics import TAX
from .portfolio_builder import _decode, _float
from .portfolio_view import _account_read, _bond, _q

CACHE_TTL = 15 * 60
_cache: dict[str, tuple[float, dict[str, Any]]] = {}


async def portfolio_yield(settings: Settings, account_id: str) -> dict[str, Any]:
    """Средневзвешенная по стоимости доходность к погашению. Флоатеры и бумаги без котировки не считаем."""

    portfolio = await _account_read(settings, "GetSandboxPortfolio", {"accountId": account_id})
    positions = [p for p in portfolio.get("positions") or []
                 if p.get("instrumentType") == "bond" and _q(p.get("quantity")) > 0 and p.get("instrumentUid")]
    empty = {"yield_pct": None, "after_tax_pct": None, "covered_pct": 0.0}
    if not positions:
        return empty
    # Котировки живут 15 минут, состав — нет: после покупки или продажи доходность считаем заново.
    held = ",".join(sorted(f"{p['instrumentUid']}={_q(p.get('quantity'))}" for p in positions))
    key = f"{settings.t_invest_mcp_url}:{account_id}:{held}"
    hit = _cache.get(key)
    if hit and time.monotonic() - hit[0] < CACHE_TTL:
        return hit[1]
    cards = await asyncio.gather(*[_bond(settings, str(p["instrumentUid"])) for p in positions])
    values: dict[str, Decimal] = {}
    total = Decimal(0)
    for p, card in zip(positions, cards):
        value = (_q(p.get("currentPrice")) + _q(p.get("currentNkd"))) * _q(p.get("quantity"))
        total += value
        if card.get("ticker") and card.get("classCode") and not card.get("floatingCouponFlag"):
            iid = f"{card['ticker']}_{card['classCode']}"
            values[iid] = values.get(iid, Decimal(0)) + value
    if not values or total <= 0:
        return empty
    yields: dict[str, float] = {}
    async with TInvestMCPGateway(settings.t_invest_mcp_url, settings.t_invest_token, account_id) as gateway:
        for raw in await market_batches(gateway, list(values)):
            for inst in _decode(raw).get("instruments") or []:
                found = {str(v.get("type")): _float((v.get("value") or {}).get("value"))
                         for v in inst.get("values") or [] if isinstance(v, dict)}
                clean = sane_yield(found.get("INSTRUMENT_VALUE_YIELD"))
                if clean is not None:
                    yields[f"{inst.get('ticker')}_{inst.get('classCode')}"] = clean
    covered = sum((v for iid, v in values.items() if iid in yields), Decimal(0))
    if covered <= 0:
        return empty
    average = sum(float(values[iid]) * y for iid, y in yields.items() if iid in values) / float(covered)
    result = {"yield_pct": round(average, 2), "after_tax_pct": round(average * (1 - TAX), 2),
              "covered_pct": round(float(covered / total * 100), 1)}
    _cache[key] = (time.monotonic(), result)
    return result

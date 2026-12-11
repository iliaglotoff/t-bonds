"""Каталог облигаций для раздела «Облигации»: настоящие выпуски T‑Invest с логотипами, ценой и доходностью.

«Выбор» — самые доходные выпуски надёжных компаний (рейтинг от A), по одному на эмитента.
«Все облигации» — ОФЗ и выпуски компаний с подтверждённым рейтингом Банка России.
Каталог и цены собираются ~20 секунд, поэтому результат хранится в памяти и обновляется в фоне.
"""
from __future__ import annotations

import asyncio
import json
import time
from datetime import date, timedelta
from typing import Any

from .bond_research import RATING_ORDER, _rating_grade, _rating_score, sane_yield
from .brands import _brand
from .concurrency import bounded_map, market_batches
from .config import Settings
from .mcp_gateway import TInvestMCPGateway
from .portfolio_builder import _decode, _float, _is_gov, _issuer, _pick_rating
from .sandbox_accounts import money_to_rubles

CACHE_TTL = 30 * 60
STALE_TTL = 6 * 60 * 60
PICKS = 8
RATING_LOOKUPS = 24
PICK_FLOOR = RATING_ORDER["A"]
SPREAD_CAP_PP = 7.0  # выше ОФЗ больше чем на 7 п.п. — признак проблем у эмитента, в каталог не берём
MIN_DAYS = 30
LOGO_BUDGET = 1.5  # Optional decoration must not delay the financial list by N network round trips.

_cache: dict[str, tuple[float, dict[str, Any]]] = {}
_locks: dict[str, asyncio.Lock] = {}


def _key(settings: Settings) -> str:
    return settings.t_invest_mcp_url or "default"


async def bond_catalog(settings: Settings, knowledge: Any) -> dict[str, Any]:
    """Каталог из кеша; если он старше 30 минут — отдаём его и обновляем в фоне."""

    key = _key(settings)
    hit = _cache.get(key)
    age = time.monotonic() - hit[0] if hit else None
    if hit and age is not None and age < CACHE_TTL:
        return hit[1]
    lock = _locks.setdefault(key, asyncio.Lock())
    if hit and age is not None and age < STALE_TTL:
        if not lock.locked():
            asyncio.create_task(_refresh(settings, knowledge, key, lock))
        return hit[1]
    async with lock:
        hit = _cache.get(key)
        if hit and time.monotonic() - hit[0] < CACHE_TTL:
            return hit[1]
        data = await load_catalog(settings, knowledge)
        _cache[key] = (time.monotonic(), data)
        return data


async def _refresh(settings: Settings, knowledge: Any, key: str, lock: asyncio.Lock) -> None:
    async with lock:
        hit = _cache.get(key)
        if hit and time.monotonic() - hit[0] < CACHE_TTL:
            return  # Concurrent warm-ups may have been queued before the first task took the lock.
        try:
            _cache[key] = (time.monotonic(), await load_catalog(settings, knowledge))
        except Exception:  # noqa: BLE001 — остаётся прежний каталог
            pass


def _row_id(row: dict[str, Any]) -> str:
    return f"{row['ticker']}_{row['classCode']}"


async def load_catalog(settings: Settings, knowledge: Any) -> dict[str, Any]:
    today = date.today()
    async with TInvestMCPGateway(settings.t_invest_mcp_url, settings.t_invest_token, settings.sandbox_account_id) as gateway:
        catalog = await gateway.full_bond_catalog({
            "currency": "rub", "instrumentStatus": "INSTRUMENT_STATUS_BASE",
            "maturityDateFrom": (today + timedelta(days=MIN_DAYS)).isoformat(),
            "perpetualFlag": False, "responseView": ["FULL"],
        })
        rows = [r for r in catalog
                if r.get("ticker") and r.get("classCode") and not r.get("forQualInvestorFlag") and not r.get("requiredTests")
                and r.get("apiTradeAvailableFlag", True) and not r.get("floatingCouponFlag")
                and str((r.get("nominal") or {}).get("currency", "rub")).lower() == "rub"]
        market: dict[str, tuple[float, float]] = {}
        for raw in await market_batches(gateway, [_row_id(r) for r in rows]):
            for inst in _decode(raw).get("instruments") or []:
                values = {str(v.get("type")): _float((v.get("value") or {}).get("value"))
                          for v in inst.get("values") or [] if isinstance(v, dict)}
                price, yld = values.get("INSTRUMENT_VALUE_LAST_PRICE"), sane_yield(values.get("INSTRUMENT_VALUE_YIELD"))
                if price and price > 0 and yld is not None:
                    market[f"{inst.get('ticker')}_{inst.get('classCode')}"] = (price, yld)
    priced = [r for r in rows if _row_id(r) in market]
    gov = [r for r in priced if _is_gov(r)]
    gov_yields = sorted(market[_row_id(r)][1] for r in gov)
    base = gov_yields[len(gov_yields) // 2] if gov_yields else 15.0
    corporate = sorted((r for r in priced if not _is_gov(r) and market[_row_id(r)][1] <= base + SPREAD_CAP_PP),
                       key=lambda r: market[_row_id(r)][1], reverse=True)
    issuers = list(dict.fromkeys(_issuer(str(r.get("name", ""))) for r in corporate))[:RATING_LOOKUPS]
    matches: dict[str, list[dict[str, Any]]] = {}

    async def rate(issuer: str) -> None:
        try:
            payload = json.loads(await asyncio.wait_for(knowledge.call("lookup_credit_ratings", {"query": issuer}), 10))
            matches[issuer] = [m for m in payload.get("matches") or [] if isinstance(m, dict)]
        except Exception:  # noqa: BLE001 — без рейтинга компания просто не попадёт в каталог
            matches[issuer] = []

    if knowledge is not None:
        await bounded_map(rate, issuers, limit=4)

    def item(r: dict[str, Any], rating: str | None) -> dict[str, Any]:
        price, yld = market[_row_id(r)]
        nominal = float(money_to_rubles(r.get("nominal"))) or 1000.0
        maturity = str(r.get("maturityDate") or "")[:10] or None
        brand = r.get("brand") or {}
        return {"instrument_id": _row_id(r), "name": str(r.get("name") or r["ticker"]),
                "issuer": "ОФЗ" if _is_gov(r) else _issuer(str(r.get("name", ""))),
                "logo": brand.get("logoName"), "logo_color": brand.get("logoBaseColor"),
                "yield_pct": round(yld, 2), "price_pct": round(price, 2),
                "price_rub": round(price * nominal / 100, 2), "maturity": maturity, "rating": rating, "gov": _is_gov(r)}

    items = [item(r, "AAA") for r in gov]
    for r in corporate:
        issuer = _issuer(str(r.get("name", "")))
        best = _pick_rating(matches.get(issuer) or [], str(r.get("name", "")))
        if best:
            items.append(item(r, _rating_grade(str(best.get("rating", ""))) or None))
    picks, seen = [], set()
    for it in sorted((i for i in items if not i["gov"] and _rating_score(i["rating"] or "") >= PICK_FLOOR),
                     key=lambda i: i["yield_pct"], reverse=True):
        if it["issuer"] not in seen:
            seen.add(it["issuer"])
            picks.append(it)
        if len(picks) == PICKS:
            break
    await _attach_logos(settings, items)
    return {"picks": picks, "bonds": items}


async def _attach_logos(settings: Settings, items: list[dict[str, Any]]) -> None:
    # A brand belongs to the issuer. Reuse it for all its issues instead of fetching
    # hundreds of BondBy cards. Prices, ratings and availability are never inferred.
    groups: dict[str, list[dict[str, Any]]] = {}
    for it in items:
        groups.setdefault(it["issuer"], []).append(it)

    async def logo(group: list[dict[str, Any]]) -> None:
        existing = next((it for it in group if it.get("logo")), None)
        try:
            brand = {"logo": existing["logo"], "color": existing.get("logo_color")} if existing else await _brand(settings, group[0]["instrument_id"])
        except Exception:  # noqa: BLE001 — без логотипа: приложение нарисует букву
            return
        if brand:
            for it in group:
                if not it.get("logo"):
                    it["logo"], it["logo_color"] = brand["logo"], brand["color"] or None

    try:
        await asyncio.wait_for(bounded_map(logo, groups.values(), limit=4), LOGO_BUDGET)
    except TimeoutError:
        pass  # Keep completed logos and show initials for the rest, without hiding any bonds.


def warm(settings: Settings, knowledge: Any) -> None:
    """Заранее собрать каталог, чтобы первый вход в раздел не ждал."""

    key = _key(settings)
    lock = _locks.setdefault(key, asyncio.Lock())
    if key not in _cache and not lock.locked():
        asyncio.create_task(_refresh(settings, knowledge, key, lock))

"""Карточка облигации: параметры выпуска, цена, доходность, купоны, оферта, рейтинг и позиция на счёте.

Только чтение: данные T‑Invest и репозитория рейтингов Банка России. Работает на тестовом и на реальном счёте.
Каждый источник — с таймаутом: если что-то не ответило, карточка приходит без этого поля.
"""
from __future__ import annotations

import asyncio
import json
import re
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from .config import Settings
from .mcp_gateway import TInvestMCPGateway
from .portfolio_view import _account_read, _q, _rest, issuer_name

SOURCE_TIMEOUT = 8.0
RATING_TIMEOUT = 8.0
MAX_COUPONS = 60
INSTRUMENT_ID = re.compile(r"^[A-Za-z0-9]+_[A-Za-z0-9]+$")


def _decode(raw: str) -> dict[str, Any]:
    payload = json.loads(raw)
    if isinstance(payload.get("structuredContent"), dict):
        return payload["structuredContent"]
    for item in payload.get("content") or []:
        if isinstance(item, dict) and item.get("type") == "text":
            try:
                data = json.loads(item.get("text") or "{}")
            except ValueError:
                continue
            if isinstance(data, dict):
                return data
    return payload


def _day(value: Any) -> date | None:
    text = str(value or "")[:10]
    try:
        return date.fromisoformat(text) if text and not text.startswith("1970") else None
    except ValueError:
        return None


def _value(raw: Any) -> float | None:
    """Число из ответа MCP: {"value": "12.3"}, Quotation или строка."""

    if isinstance(raw, dict):
        if raw.get("value") not in (None, ""):
            raw = raw["value"]
        elif "units" in raw or "nano" in raw:
            return float(_q(raw))
    try:
        return float(raw)
    except (TypeError, ValueError):
        return None


async def _timed(coro: Any, timeout: float = SOURCE_TIMEOUT) -> Any:
    try:
        return await asyncio.wait_for(coro, timeout)
    except Exception:  # noqa: BLE001 — один источник не должен ронять карточку
        return None


def ytm(dirty_price: float, flows: list[tuple[date, float]], today: date) -> float | None:
    """Эффективная доходность к погашению, % годовых: ставка, при которой будущие выплаты стоят как цена с НКД."""

    flows = [(d, a) for d, a in flows if d > today and a > 0]
    if dirty_price <= 0 or not flows:
        return None

    def value(rate: float) -> float:
        return sum(a / (1 + rate) ** ((d - today).days / 365) for d, a in flows)

    low, high = -0.5, 3.0
    if not value(high) <= dirty_price <= value(low):
        return None
    for _ in range(100):
        mid = (low + high) / 2
        if value(mid) > dirty_price:
            low = mid
        else:
            high = mid
    return round(mid * 100, 2)


async def bond_card(settings: Settings, instrument_id: str, knowledge: Any = None) -> dict[str, Any]:
    """Карточка выпуска по «ТИКЕР_КЛАСС». ValueError — выпуск не найден."""

    if not INSTRUMENT_ID.fullmatch(instrument_id):
        raise ValueError("Неизвестный выпуск")
    ticker, board = instrument_id.rsplit("_", 1)
    data = await asyncio.wait_for(_rest(settings, "InstrumentsService", "BondBy", {
        "idType": "INSTRUMENT_ID_TYPE_TICKER", "id": ticker, "classCode": board}), SOURCE_TIMEOUT)
    bond = data.get("instrument") or {}
    if bond.get("ticker") != ticker:
        raise ValueError("Выпуск не найден")
    name = str(bond.get("name") or ticker)
    nominal = float(_q(bond.get("nominal"))) or 1000.0
    today = date.today()

    async def market_and_events() -> tuple[dict[str, float | None], list[dict[str, Any]]]:
        async with TInvestMCPGateway(settings.t_invest_mcp_url, settings.t_invest_token, settings.sandbox_account_id) as gateway:
            values_raw, events_raw = await asyncio.gather(
                _timed(gateway.call("invest_get_market_values", {"instrumentId": [instrument_id]})),
                _timed(gateway.call("invest_get_bond_events", {
                    "instrumentId": instrument_id, "from": f"{today.isoformat()}T00:00:00Z",
                    "to": f"{(today + timedelta(days=365 * 15)).isoformat()}T00:00:00Z", "responseView": ["FULL"]})),
            )
        market: dict[str, float | None] = {}
        for inst in (_decode(values_raw).get("instruments") or []) if values_raw else []:
            for item in inst.get("values") or []:
                if isinstance(item, dict):
                    market[str(item.get("type"))] = _value(item.get("value"))
        events = [e for e in (_decode(events_raw).get("events") or [])] if events_raw else []
        return market, [e for e in events if isinstance(e, dict)]

    async def holding() -> dict[str, Any] | None:
        if not settings.sandbox_account_id:
            return None
        portfolio = await _account_read(settings, "GetSandboxPortfolio", {"accountId": settings.sandbox_account_id})
        for p in portfolio.get("positions") or []:
            if p.get("instrumentUid") == bond.get("uid") or p.get("ticker") == ticker:
                return p
        return None

    async def rating() -> dict[str, Any] | None:
        if knowledge is None:
            return None
        from .monitor import held_rating

        payload = json.loads(await knowledge.call("lookup_credit_ratings", {"query": issuer_name(name)}))
        matches = [m for m in payload.get("matches") or [] if isinstance(m, dict)]
        return held_rating(matches, name) if matches else None

    found = await asyncio.gather(_timed(market_and_events(), SOURCE_TIMEOUT * 2), _timed(holding()),
                                 _timed(rating(), RATING_TIMEOUT))
    market, events = found[0] or ({}, [])
    position, rated = found[1], found[2]

    next_coupon: tuple[date, float] | None = None
    coupons: list[dict[str, Any]] = []
    offer: tuple[date, str] | None = None
    seen: set[tuple[str, str]] = set()
    for e in sorted(events, key=lambda e: str(e.get("payDate") or e.get("eventDate") or "")):
        key = (str(e.get("eventType")), str(e.get("eventDate")))
        if key in seen:
            continue
        seen.add(key)
        when = _day(e.get("payDate") or e.get("eventDate"))
        if when is None or when < today:
            continue
        if e.get("eventType") == "EVENT_TYPE_CPN":
            amount = _value(e.get("payOneBond")) or 0.0
            if next_coupon is None:
                next_coupon = (when, amount)
            coupons.append({"date": when.isoformat(), "amount_rub": amount if amount > 0 else None})
        elif e.get("eventType") == "EVENT_TYPE_CALL" and offer is None:
            kind = "Выкуп по требованию владельцев" if str(e.get("operationType")) == "O" else "Досрочное погашение эмитентом"
            offer = (_day(e.get("eventDate")) or when, kind)
    if offer is None and _day(bond.get("callDate")) and _day(bond.get("callDate")) >= today:
        offer = (_day(bond.get("callDate")), "Оферта")

    per_year = int(bond.get("couponQuantityPerYear") or 0)
    price_pct = market.get("INSTRUMENT_VALUE_LAST_PRICE")
    yield_pct = market.get("INSTRUMENT_VALUE_YIELD")
    maturity_day = _day(bond.get("maturityDate"))
    nkd_value = float(_q(bond.get("aciValue"))) if isinstance(bond.get("aciValue"), dict) else 0.0
    if not (yield_pct and 0 < yield_pct <= 100) and price_pct and price_pct > 0 and maturity_day \
            and not bond.get("floatingCouponFlag") and not bond.get("amortizationFlag") \
            and coupons and all(c["amount_rub"] for c in coupons):
        # T‑Invest не всегда публикует доходность (например, по длинным ОФЗ): считаем её сами по купонам и номиналу.
        yield_pct = ytm(price_pct * nominal / 100 + nkd_value,
                        [(date.fromisoformat(c["date"]), c["amount_rub"]) for c in coupons] + [(maturity_day, nominal)], today)
    coupon_rate = (next_coupon[1] * per_year / nominal * 100) if next_coupon and next_coupon[1] > 0 and per_year else None
    brand = bond.get("brand") or {}
    card: dict[str, Any] = {
        "instrument_id": instrument_id, "name": name, "ticker": ticker, "isin": str(bond.get("isin") or ""),
        "issuer": issuer_name(name), "logo": brand.get("logoName"), "logo_color": brand.get("logoBaseColor"),
        "nominal_rub": nominal, "lot": int(bond.get("lot") or 1),
        "price_pct": price_pct if price_pct and price_pct > 0 else None,
        "price_rub": round(price_pct * nominal / 100, 2) if price_pct and price_pct > 0 else None,
        "nkd_rub": float(_q(bond.get("aciValue"))) if isinstance(bond.get("aciValue"), dict) else None,
        "yield_pct": yield_pct if yield_pct and 0 < yield_pct <= 100 else None,
        "coupon_rate_pct": round(coupon_rate, 2) if coupon_rate else None,
        "coupons_per_year": per_year or None,
        "next_coupon_date": next_coupon[0].isoformat() if next_coupon else None,
        "next_coupon_rub": next_coupon[1] if next_coupon and next_coupon[1] > 0 else None,
        "floating": bool(bond.get("floatingCouponFlag")), "amortization": bool(bond.get("amortizationFlag")),
        "maturity": _day(bond.get("maturityDate")).isoformat() if _day(bond.get("maturityDate")) else None,
        "offer_date": offer[0].isoformat() if offer else None, "offer_kind": offer[1] if offer else None,
        "qualified_only": bool(bond.get("forQualInvestorFlag")),
        "trading": bool(bond.get("apiTradeAvailableFlag", True)) and str(bond.get("tradingStatus") or "").endswith("NORMAL_TRADING"),
        "rating": rated.get("rating") if rated else None, "rating_agency": rated.get("agency") if rated else None,
        "rating_date": str(rated.get("date") or "")[:10] or None if rated else None,
        "coupons": coupons[:MAX_COUPONS],
        "held_quantity": None, "held_value_rub": None, "held_pnl_rub": None, "held_pnl_pct": None,
    }
    if position:
        qty = _q(position.get("quantity"))
        price = _q(position.get("currentPrice")); nkd = _q(position.get("currentNkd"))
        avg = _q(position.get("averagePositionPrice"))
        cost = avg * qty
        pnl = (price - avg) * qty
        card.update({
            "held_quantity": int(qty), "held_value_rub": float(((price + nkd) * qty).quantize(Decimal("0.01"))),
            "held_pnl_rub": float(pnl.quantize(Decimal("0.01"))),
            "held_pnl_pct": float((pnl / cost * 100).quantize(Decimal("0.01"))) if cost else 0.0,
        })
    return card

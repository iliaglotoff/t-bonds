"""Bounded read-only market snapshot for the rebalance policy.

Ratings reuse KnowledgeTools' public cache/RAG indexing. Quotes are never cached;
daily volumes have a small environment-scoped cache. Account data is never shared.
"""
from __future__ import annotations

import asyncio
import json
import re
import time
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo
from decimal import Decimal

from .bond_research import RATING_ORDER, _rating_grade, sane_yield
from .concurrency import bounded_map, market_batches
from .declaration import InvestmentDeclaration
from .invest_read import read
from .monitor import Account, LiveSources, _any_date, _date, _reserved_by_basket
from .portfolio_builder import SECTOR_ISSUERS, _decode, _float, _is_gov, _issuer, _money, _series, bond_sector, sector_key
from .rebalance_policy import BondSnapshot, target_eligible

D = Decimal
MAX_ISSUERS = 40
MAX_QUOTES = 32
_volume_cache: dict[tuple[str, str], tuple[float, Decimal]] = {}


class RebalanceDataUnavailable(RuntimeError):
    pass


@dataclass
class RebalanceInputs:
    bonds: list[BondSnapshot] = field(default_factory=list)
    reserved: Decimal = D(0)
    warnings: list[str] = field(default_factory=list)


async def require_no_active_orders(settings, account_id: str) -> None:
    data = await read(settings, "OrdersService", "GetOrders", {"accountId": account_id})
    if not isinstance(data.get("orders"), list):
        raise RebalanceDataUnavailable("Не удалось проверить активные заявки. Повторите проверку перед ребалансировкой.")
    if data["orders"]:
        raise RebalanceDataUnavailable("На счёте есть активные заявки. Дождитесь их исполнения или отмените их, затем пересчитайте ребалансировку.")


MOSCOW = ZoneInfo("Europe/Moscow")


def market_today(now: datetime | None = None) -> date:
    """Сегодняшняя дата рынка — по Москве, а не по часам сервера (UTC).

    Даты рейтингов и погашений — московские. По UTC с полуночи до трёх ночи по Москве «сегодня» отставало
    на день: рейтинг, присвоенный сегодня, считался датой из будущего и отбрасывался.
    """
    return (now or datetime.now(timezone.utc)).astimezone(MOSCOW).date()


def latest_rating(matches: list[dict], name: str, today: date, isin: str = "") -> str:
    # For each agency: newest issue rating, otherwise issuer rating. Between
    # agencies use the lower grade; old historical grades are not current risk.
    words = [w for w in _issuer(name).casefold().replace("ё", "е").split() if len(w) >= 3]
    if not words:
        return ""
    matches = [m for m in matches if isinstance(m, dict) and all(
        w in f"{m.get('subject_name', '')} {m.get('object_name', '')}".casefold().replace("ё", "е") for w in words)]
    agencies = {str(m.get("agency", "")) for m in matches}
    ratings = []
    for agency in agencies:
        rows = [m for m in matches if isinstance(m, dict) and str(m.get("agency", "")) == agency]
        issue = [m for m in rows if ((isin and m.get("isin") == isin)
                 or (_series(name) and _series(str(m.get("object_name", ""))) == _series(name) and not m.get("isin")))]
        issuer_rows = [m for m in rows if not m.get("isin") and not _series(str(m.get("object_name", "")))]
        pool = issue or issuer_rows
        if not pool:
            continue
        chosen = max(pool, key=lambda m: _any_date(m.get("date")) or date.min)
        when = _any_date(chosen.get("date"))
        grade = _rating_grade(str(chosen.get("rating", "")))
        if re.search(r"отозв|withdraw|прекращ|аннулир", str(chosen), re.I):
            return ""
        if when and 0 <= (today - when).days <= 550 and grade in RATING_ORDER:
            ratings.append(grade)
    return min(ratings, key=lambda g: RATING_ORDER[g]) if ratings else ""


def sector_allowed(name: str, exclusions: list[str]) -> bool:
    """Выпуск не из исключённой отрасли: тот же справочник эмитентов, что у сборки портфеля."""

    lower = name.casefold().replace("ё", "е")
    sector = bond_sector(name)
    for term in exclusions:
        folded = term.strip().casefold().replace("ё", "е")
        if not folded:
            continue
        key = sector_key(folded)
        if (key is not None and key == sector) or (key is None and folded in lower):
            return False
    return True


def _timestamp(raw) -> datetime | None:
    try:
        value = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
        return value if value.tzinfo else None
    except (TypeError, ValueError):
        return None


def daily_volume(data: dict, now: datetime) -> Decimal:
    """Completed exchange days only. Missing days count as zero (conservative).

    Five recent weekdays, omitting today. Require >=3 actual observations;
    holidays count as zero too, reducing the maximum order rather than inflating it.
    """
    days = []
    day = now.date() - timedelta(days=1)
    while len(days) < 5:
        if day.weekday() < 5:
            days.append(day)
        day -= timedelta(days=1)
    volumes = {}
    for candle in data.get("candles") or []:
        when = _timestamp(candle.get("time"))
        if not candle.get("isComplete") or when is None or when.date() not in days:
            continue
        try:
            volume = D(str(candle.get("volume")))
        except Exception:
            continue
        if volume.is_finite() and volume >= 0 and volume == int(volume):
            volumes[when.date()] = volume
    return sum(volumes.values(), D(0)) / 5 if len(volumes) >= 3 else D(0)


async def recent_daily_volume(settings, instrument_id: str, now: datetime) -> Decimal:
    key = (settings.t_invest_mcp_url, instrument_id)
    cached = _volume_cache.get(key)
    if cached and time.monotonic() - cached[0] < 900:
        return cached[1]
    data = await read(settings, "MarketDataService", "GetCandles", {
        "instrumentId": instrument_id, "interval": "CANDLE_INTERVAL_DAY", "candleSourceType": "CANDLE_SOURCE_EXCHANGE",
        "from": (now - timedelta(days=12)).isoformat(), "to": now.isoformat(),
    })
    result = daily_volume(data, now)
    if result > 0:
        if len(_volume_cache) >= 2048:  # бегунок доходности спрашивает оборот у бумаг многих вариантов
            _volume_cache.pop(next(iter(_volume_cache)))
        _volume_cache[key] = (time.monotonic(), result)
    return result


async def _quote(settings, bond: BondSnapshot, now: datetime) -> BondSnapshot:
    from dataclasses import replace

    book, turnover = await asyncio.gather(
        read(settings, "MarketDataService", "GetOrderBook", {"instrumentId": bond.instrument_id, "depth": 1}),
        recent_daily_volume(settings, bond.instrument_id, now),
    )
    bids, asks = book.get("bids") or [], book.get("asks") or []
    return replace(bond, bid_pct=_money(bids[0].get("price")) if bids else D(0),
                   ask_pct=_money(asks[0].get("price")) if asks else D(0),
                   bid_lots=max(0, int(bids[0].get("quantity") or 0)) if bids else 0,
                   ask_lots=max(0, int(asks[0].get("quantity") or 0)) if asks else 0,
                   daily_volume_lots=turnover, quoted_at=_timestamp(book.get("orderbookTs")))


async def load_rebalance_inputs(settings, account: Account, profile: InvestmentDeclaration) -> RebalanceInputs:
    sources = LiveSources(settings, account.account_id, profile)
    out = RebalanceInputs()
    try:
        async with asyncio.timeout(90):
            await require_no_active_orders(settings, account.account_id)
            gateway = await sources._gw()
            positions = _decode(await gateway.call("invest_get_positions", {}))
            if not isinstance(positions.get("money"), list):
                raise RebalanceDataUnavailable("Не удалось проверить доступные рубли. Ребалансировка не подготовлена.")
            rubles = sum((_money(v) for v in positions["money"] if v.get("currency", "").lower() == "rub"), D(0))
            blocked = sum((_money(v) for v in positions.get("blocked") or [] if v.get("currency", "").lower() == "rub"), D(0))
            out.reserved = max(D(0), account.cash - max(D(0), rubles - blocked)) + _reserved_by_basket(settings, account.account_id)
            catalog = await gateway.full_bond_catalog({"currency": "rub", "instrumentStatus": "INSTRUMENT_STATUS_BASE",
                                                       "perpetualFlag": False, "responseView": ["FULL"]})
            if not catalog:
                raise RebalanceDataUnavailable("Каталог облигаций пока недоступен. Старые позиции сохранены, новый план не подготовлен.")
            today = market_today()
            held_ids = {h.instrument_id for h in account.holdings}
            rows = {}
            for row in catalog:
                if not row.get("ticker") or not row.get("classCode"):
                    continue
                iid = f"{row['ticker']}_{row['classCode']}"
                maturity = _date(row.get("maturityDate"))
                if iid in held_ids or (maturity and 90 <= (maturity - today).days <= round(profile.horizon_months * 365.25 / 12)):
                    rows[iid] = row
            # Existing holdings can be outside the investable catalogue/horizon.
            for h in account.holdings:
                if h.instrument_id not in rows and h.instrument_id:
                    ticker, board = h.instrument_id.rsplit("_", 1)
                    data = await read(settings, "InstrumentsService", "BondBy", {"idType": "INSTRUMENT_ID_TYPE_TICKER", "id": ticker, "classCode": board})
                    row = data.get("instrument") or {}
                    if f"{row.get('ticker')}_{row.get('classCode')}" == h.instrument_id:
                        rows[h.instrument_id] = row
            yields = {}
            for raw in await market_batches(gateway, list(rows)):
                for item in _decode(raw).get("instruments") or []:
                    values = {v.get("type"): _float((v.get("value") or {}).get("value")) for v in item.get("values") or []}
                    yields[f"{item.get('ticker')}_{item.get('classCode')}"] = sane_yield(values.get("INSTRUMENT_VALUE_YIELD"))
            issuers = list(dict.fromkeys(_issuer(rows[i]["name"]) for i in sorted(held_ids) if i in rows and not _is_gov(rows[i])))
            # Cover the middle of the yield distribution first, rather than
            # exhausting credit lookups on distressed outliers or alphabet order.
            by_issuer: dict[str, list[float]] = {}
            for iid, row in rows.items():
                y = yields.get(iid)
                if not _is_gov(row) and y is not None and sector_allowed(str(row.get("name", "")), profile.excluded_sectors):
                    by_issuer.setdefault(_issuer(row["name"]), []).append(y)
            medians = {issuer: sorted(values)[len(values) // 2] for issuer, values in by_issuer.items()}
            ordered_yields = sorted(medians.values())
            middle = ordered_yields[len(ordered_yields) // 2] if ordered_yields else 0
            remaining = sorted(set(medians) - set(issuers), key=lambda issuer: (abs(medians[issuer] - middle), issuer))
            issuers += remaining[:max(0, MAX_ISSUERS - len(issuers))]
            async def rating(issuer):
                try:
                    payload = json.loads(await asyncio.wait_for(sources.knowledge.call("lookup_credit_ratings", {"query": issuer}), 20))
                    return payload.get("matches") or []
                except Exception:
                    return []
            matches = dict(zip(issuers, await bounded_map(rating, issuers, limit=4)))
            bases = []
            for iid, row in rows.items():
                maturity = _date(row.get("maturityDate"))
                if maturity is None:
                    continue
                gov = _is_gov(row)
                name = str(row.get("name") or "")
                issuer = "офз" if gov else _issuer(name).casefold()
                nominal = _money(row.get("nominal"))
                allowed = (str((row.get("nominal") or {}).get("currency", "")).lower() == "rub"
                           and row.get("apiTradeAvailableFlag") is True and not row.get("requiredTests")
                           and (profile.qualified_investor or not row.get("forQualInvestorFlag"))
                           and sector_allowed(name, profile.excluded_sectors))
                call = _date(row.get("callDate"))
                brand = row.get("brand") or {}
                bases.append(BondSnapshot(instrument_id=iid, name=name, issuer=issuer,
                    rating="AAA" if gov else latest_rating(matches.get(_issuer(name), []), name, today, str(row.get("isin") or "")),
                    maturity=maturity, nominal=nominal, accrued=_money(row.get("aciValue")), lot=int(row.get("lot") or 0),
                    government=gov, currency=str((row.get("nominal") or {}).get("currency", "")).lower(),
                    tradable=row.get("apiTradeAvailableFlag") is True, allowed=allowed,
                    simple_cashflows=not (row.get("floatingCouponFlag") or row.get("amortizationFlag") or row.get("indexedNominalFlag")
                                          or row.get("perpetualFlag") or (call and call < maturity)),
                    yield_pct=yields.get(iid), logo=brand.get("logoName"), logo_color=brand.get("logoBaseColor")))
            from dataclasses import replace
            curve = [b for b in bases if b.government and b.simple_cashflows and b.yield_pct is not None]
            for i, b in enumerate(bases):
                ref = min(curve, key=lambda x: abs((x.maturity - b.maturity).days)) if curve else None
                if ref and abs((ref.maturity - b.maturity).days) <= 365:
                    bases[i] = replace(b, benchmark_yield_pct=ref.yield_pct)
            existing = [b for b in bases if b.instrument_id in held_ids]
            candidates = sorted((b for b in bases if b.instrument_id not in held_ids and target_eligible(b, profile, today)),
                                key=lambda b: (_rating_grade(b.rating) not in {"A-", "A"}, -(b.yield_pct or 0), b.instrument_id))
            # One candidate per issuer first; avoid a large issuer exhausting the quote budget.
            seen, unique = set(), []
            for b in candidates:
                if b.issuer not in seen:
                    unique.append(b)
                    seen.add(b.issuer)
            selected = existing + unique[:max(0, MAX_QUOTES - len(existing))]
            now = datetime.now(timezone.utc)
            async def quote(bond):
                try:
                    return await asyncio.wait_for(_quote(settings, bond, now), 12)
                except Exception:
                    return bond  # Unknown quote stays unknown; planner cannot trade it.
            out.bonds = await bounded_map(quote, selected, limit=4)
            out.warnings.append(f"Проверено {len(issuers)} компаний и {len(selected)} стаканов. Это ограниченная выборка, а не весь рынок.")
            if not curve:
                out.warnings.append("Доходности ОФЗ для сравнения недоступны; премия к государственным бумагам не оценена.")
            if any(not b.rating and not b.government for b in out.bonds):
                out.warnings.append("Для части позиций нет подтверждённого актуального рейтинга; проверка кредитного риска неполная.")
            return out
    except RebalanceDataUnavailable:
        raise
    except Exception as exc:
        raise RebalanceDataUnavailable("Не удалось собрать свежие данные для ребалансировки. Заявки не подготовлены; повторите проверку позже.") from exc
    finally:
        await sources.aclose()

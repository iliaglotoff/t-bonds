"""Обзор портфеля выбранного счёта с динамикой стоимости.

Данные — API выбранного контура T-Invest: портфель, исполненные операции, свечи и
карточки облигаций. Стоимость в прошлом восстанавливается так: количество бумаг
и рубли на каждую дату — текущие минус операции после этой даты, цена бумаги —
закрытие свечи (в процентах от номинала). Последняя точка — текущая стоимость
портфеля из T-Invest.
"""

from __future__ import annotations

import asyncio
import re
from bisect import bisect_right
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any

from .concurrency import bounded_map
from .account_reads import ReadCache, account_scope, display_portfolio, observe
from .config import Settings
from .invest_read import read as invest_read
from .sandbox_accounts import _post, money_to_rubles

PERIODS: dict[str, tuple[timedelta | None, str]] = {
    "day": (timedelta(days=1), "CANDLE_INTERVAL_HOUR"),
    "week": (timedelta(days=7), "CANDLE_INTERVAL_HOUR"),
    "month": (timedelta(days=31), "CANDLE_INTERVAL_DAY"),
    "6m": (timedelta(days=183), "CANDLE_INTERVAL_DAY"),
    "year": (timedelta(days=365), "CANDLE_INTERVAL_DAY"),
    "all": (None, "CANDLE_INTERVAL_DAY"),
}

CASH_FLOW_TYPES = {"OPERATION_TYPE_INPUT", "OPERATION_TYPE_OUTPUT"}
DEALS_ATTEMPT_TIMEOUT = 8.0

_bond_cache: dict[str, dict[str, Any]] = {}
_deals_cache: dict[str, list[dict[str, Any]]] = {}


def issuer_name(bond_name: str) -> str:
    """Эмитент из названия выпуска: «Биннофарм Групп 001Р-06» → «Биннофарм Групп», «ОФЗ 26236» → «ОФЗ»."""

    words: list[str] = []
    for word in str(bond_name or "").split():
        if any(ch.isdigit() for ch in word) or word.upper().replace("O", "О").startswith(("БО", "ПБО")):
            break
        words.append(word)
    return " ".join(words) or str(bond_name or "").strip()


def issuer_shares(positions: list[dict[str, Any]], total: Decimal, limit_pct: float | None = None) -> list[dict[str, Any]]:
    """Доли эмитентов в стоимости счёта, крупные сверху. over_limit — доля выше лимита из правил клиента.

    Государственные бумаги лимитом «на одну компанию» не ограничиваем.
    """

    groups: dict[str, dict[str, Any]] = {}
    for p in positions:
        name = p.get("issuer") or issuer_name(p.get("name") or "")
        g = groups.setdefault(name.lower(), {"name": name, "logo": p.get("logo"), "logo_color": p.get("logo_color"),
                                             "value": Decimal(0), "gov": name.upper() == "ОФЗ"})
        g["value"] += Decimal(str(p.get("value") or 0))
    result = []
    for g in sorted(groups.values(), key=lambda x: x["value"], reverse=True):
        share = float((g["value"] / total * 100).quantize(Decimal("0.01"))) if total > 0 else 0.0
        result.append({**g, "value": float(g["value"].quantize(Decimal("0.01"))), "share_pct": share,
                       "over_limit": bool(limit_pct is not None and not g["gov"] and share > limit_pct + 0.005)})
    return result


def _q(value: Any) -> Decimal:
    """Quotation или MoneyValue T-Invest → Decimal."""
    return money_to_rubles(value) if isinstance(value, dict) else Decimal(0)


def _ts(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


async def _rest(settings: Settings, service: str, method: str, payload: dict[str, Any]) -> dict[str, Any]:
    return await invest_read(settings, service, method, payload)


async def _account_read(settings: Settings, method: str, payload: dict[str, Any]) -> dict[str, Any]:
    if settings.is_sandbox:
        return await _post(settings, method, payload)
    service, production_method = {
        "GetSandboxPortfolio": ("OperationsService", "GetPortfolio"),
        "GetSandboxOperations": ("OperationsService", "GetOperations"),
        "GetSandboxOperationsByCursor": ("OperationsService", "GetOperationsByCursor"),
        "GetSandboxOrders": ("OrdersService", "GetOrders"),
        "GetSandboxPositions": ("OperationsService", "GetPositions"),
    }[method]
    return await _rest(settings, service, production_method, payload)


def _plain_operation(item: dict[str, Any]) -> dict[str, Any]:
    """Операция из ответа по курсору в форме GetOperations: тип — в operationType, сделки — в trades."""

    op = dict(item)
    if "operationType" not in item:
        op["operationType"] = str(item.get("type") or "")
        op["type"] = str(item.get("description") or "")
    op.setdefault("currency", str((item.get("payment") or {}).get("currency") or ""))
    if "trades" not in item:
        trades = (item.get("tradesInfo") or {}).get("trades") or []
        op["trades"] = [{"tradeId": t.get("num"), "dateTime": t.get("date"), "quantity": t.get("quantity"),
                         "price": t.get("price")} for t in trades if isinstance(t, dict)]
    return op


async def executed_operations(settings: Settings, account_id: str, begin: str, end: str,
                              read: Any = None) -> list[dict[str, Any]]:
    """Все исполненные операции за период, старые и новые.

    GetOperations отдаёт только 100 последних операций: на активном счёте пропадали ранние покупки
    (налог с продажи), пополнения (начало графика) и купоны. Читаем постранично, по курсору.
    """

    rows: list[dict[str, Any]] = []
    cursor = ""
    for _ in range(MAX_OPERATION_PAGES):
        payload = {"accountId": account_id, "from": begin, "to": end, "limit": OPERATION_PAGE,
                   "state": "OPERATION_STATE_EXECUTED"}
        if cursor:
            payload["cursor"] = cursor
        page = await (read or _account_read)(settings, "GetSandboxOperationsByCursor", payload)
        items = page.get("items")
        if not isinstance(items, list):
            raise ValueError("T-Invest не вернул операции")
        rows += [_plain_operation(item) for item in items if isinstance(item, dict)]
        cursor = str(page.get("nextCursor") or "")
        if not page.get("hasNext") or not cursor:
            return rows
    raise ValueError("Слишком длинная история операций")


OPERATION_PAGE = 1000
MAX_OPERATION_PAGES = 20


async def spendable_rubles(settings: Settings, account_id: str) -> Decimal:
    """Рубли, которыми можно заплатить сейчас: без заблокированных под активные заявки."""
    data = await _account_read(settings, "GetSandboxPositions", {"accountId": account_id})
    money = data.get("money")
    if not isinstance(money, list):
        raise ValueError("T-Invest не вернул свободные рубли")
    return sum((_q(m) for m in money if isinstance(m, dict) and str(m.get("currency", "")).lower() in {"rub", "rur"}),
               Decimal(0))


async def _bond(settings: Settings, uid: str) -> dict[str, Any]:
    if uid not in _bond_cache:
        try:
            data = await _rest(settings, "InstrumentsService", "BondBy",
                               {"idType": "INSTRUMENT_ID_TYPE_UID", "id": uid})
            _bond_cache[uid] = data.get("instrument") or {}
        except Exception:  # noqa: BLE001 — без карточки покажем тикер
            return {}  # temporary metadata failures must not poison the shared cache
    return _bond_cache[uid]


async def _candles(settings: Settings, uid: str, start: datetime, end: datetime, interval: str) -> list[tuple[datetime, Decimal]]:
    try:
        data = await _rest(settings, "MarketDataService", "GetCandles", {
            "instrumentId": uid, "from": start.isoformat().replace("+00:00", "Z"),
            "to": end.isoformat().replace("+00:00", "Z"), "interval": interval,
        })
    except Exception:  # noqa: BLE001
        return []
    return [(_ts(c["time"]), _q(c.get("close"))) for c in data.get("candles") or [] if c.get("time")]


# Only the earliest activity and the last known accrued interest per sold bond
# before the chart window can affect a daily reconstruction.
_day_archive = ReadCache(ttl=86400, capacity=64)


async def chart_operations(settings, account_id, period, now):
    beginning = "2020-01-01T00:00:00Z"
    end = now.isoformat().replace("+00:00", "Z")
    if period != "day":
        return await executed_operations(settings, account_id, beginning, end)
    boundary = (now - timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
    cutoff = boundary.isoformat().replace("+00:00", "Z")

    recent = None

    async def prior():
        nonlocal recent
        # The first full read already includes the live tail.
        rows = await executed_operations(settings, account_id, beginning, end)
        recent = []
        first = None
        accrued = {}
        for op in rows:
            if not op.get("date"):
                continue
            at = _ts(op["date"])
            if at >= boundary:
                recent.append(op)
                continue
            if first is None or at < first:
                first = at
            uid = op.get("instrumentUid")
            if (uid and op.get("operationType") in {"OPERATION_TYPE_BUY", "OPERATION_TYPE_SELL"}
                    and _q(op.get("accruedInt")) and Decimal(str(op.get("quantityDone") or op.get("quantity") or 0)) > 0
                    and (uid not in accrued or at > accrued[uid][0])):
                accrued[uid] = (at, op)
        return ([{"date": first.isoformat()}] if first else []) + [op for _, op in accrued.values()]

    archive = await _day_archive.get(account_scope(settings, account_id), cutoff, prior)
    if recent is None:
        recent = await executed_operations(settings, account_id, cutoff, end)
    return archive + recent


async def portfolio_overview(settings: Settings, account_id: str, period: str = "month",
                             issuer_limit_pct: float | None = None, knowledge: Any = None) -> dict[str, Any]:
    span, interval = PERIODS.get(period, PERIODS["month"])
    now = datetime.now(timezone.utc)

    async def spendable() -> Decimal | None:
        try:
            free = await spendable_rubles(settings, account_id)
            observe(settings, account_id, "free_cash", str(free.normalize()))
            return free
        except Exception:  # noqa: BLE001 — без этой цифры обзор всё равно полезен
            return None

    portfolio, ops_data, free_cash = await asyncio.gather(
        display_portfolio(settings, account_id, lambda: _account_read(
            settings, "GetSandboxPortfolio", {"accountId": account_id})),
        chart_operations(settings, account_id, period, now),
        spendable(),
    )
    operations = [o for o in ops_data if isinstance(o, dict) and o.get("date")]
    first_op = min((_ts(o["date"]) for o in operations), default=now)
    start = max(first_op, now - span) if span else first_op
    if start >= now:
        start = now - timedelta(days=1)
    if now - start <= timedelta(days=7):
        interval = "CANDLE_INTERVAL_HOUR"  # короткая история: по дням было бы 2–3 точки

    bonds = [p for p in portfolio.get("positions") or [] if p.get("instrumentType") == "bond"]
    # Акции, фонды и прочее, кроме валюты: клиент мог купить их сам, в приложении брокера.
    others = [p for p in portfolio.get("positions") or [] if p.get("instrumentType") not in {"bond", "currency"}]
    infos, other_infos = await asyncio.gather(
        asyncio.gather(*[_bond(settings, p.get("instrumentUid") or "") for p in bonds]),
        asyncio.gather(*[_instrument(settings, p.get("instrumentUid") or "", p.get("figi") or "") for p in others]),
    )
    other_assets = [_other_asset(p, info) for p, info in zip(others, other_infos)]
    other_assets.sort(key=lambda x: x["value"], reverse=True)

    # Рейтинг и отрасль — для аналитики структуры. Рейтинги ищем, пока грузятся свечи; без knowledge их нет.
    from .position_traits import rating_grades, sector_label
    named = [(str(info.get("name") or p.get("ticker") or ""), issuer_name(info.get("name") or p.get("ticker") or ""))
             for p, info in zip(bonds, infos)]
    ratings_task = asyncio.create_task(rating_grades(knowledge, named)) if knowledge is not None and named else None

    positions = []
    for p, info in zip(bonds, infos):
        qty = _q(p.get("quantity"))
        price = _q(p.get("currentPrice"))
        nkd = _q(p.get("currentNkd"))
        avg = _q(p.get("averagePositionPrice"))
        value = qty * (price + nkd)
        pnl, cost = _gain(p, qty, price, avg)
        brand = info.get("brand") or {}
        positions.append({
            "uid": p.get("instrumentUid"), "figi": p.get("figi"),
            "ticker": info.get("ticker") or p.get("ticker"), "class_code": info.get("classCode"),
            "name": info.get("name") or p.get("ticker"), "isin": info.get("isin"),
            "issuer": issuer_name(info.get("name") or p.get("ticker") or ""),
            "logo": brand.get("logoName"), "logo_color": brand.get("logoBaseColor"),
            "quantity": float(qty), "price": float(price), "nkd": float(nkd), "average_price": float(avg),
            "value": float(value.quantize(Decimal("0.01"))), "pnl": float(pnl.quantize(Decimal("0.01"))),
            "pnl_pct": float((pnl / cost * 100).quantize(Decimal("0.01"))) if cost else 0.0,
            "maturity": (info.get("maturityDate") or "")[:10] or None,
            "nominal": float(_q(info.get("nominal")) or 1000),
            "rating": None,
            "sector": sector_label(*named[len(positions)]),
        })

    cash = _q(portfolio.get("totalAmountCurrencies"))
    # Стоимость с НКД: при покупке НКД уплачен деньгами, без него стоимость «проседает» на его сумму.
    held = positions + other_assets
    total = cash + sum((Decimal(str(p["value"])) for p in held), Decimal(0))
    if not settings.is_sandbox:
        # The real account can also contain shares, funds and other assets.
        from .sandbox_accounts import account_value
        total = account_value(portfolio)
    pnl_total = sum((Decimal(str(p["pnl"])) for p in held), Decimal(0))
    invested = sum((Decimal(str(p["average_price"])) * Decimal(str(p["quantity"])) for p in held), Decimal(0))

    # Динамика: свечи всех бумаг, которые были на счёте за период.
    uids = {p["uid"] for p in positions if p["uid"]} | {
        o.get("instrumentUid") for o in operations
        if o.get("instrumentType") == "bond" and o.get("instrumentUid") and _ts(o["date"]) >= start
    }
    uids.discard(None)
    async def load_candles(uid):
        return await _candles(settings, uid, start - timedelta(days=7), now, interval)

    current_info = {p.get("instrumentUid"): info for p, info in zip(bonds, infos)}
    historical = sorted(uids - current_info.keys())
    ordered_uids = sorted(uids)
    candle_lists, historical_infos = await asyncio.gather(
        bounded_map(load_candles, ordered_uids, limit=6),
        bounded_map(lambda uid: _bond(settings, uid), historical, limit=4),
    )
    infos_by_uid = {**current_info, **dict(zip(historical, historical_infos))}
    series = _history_series(start, now, cash, positions, operations, infos_by_uid, dict(zip(ordered_uids, candle_lists)),
                             other_assets)
    if ratings_task is not None:
        try:
            grades = await ratings_task
        except Exception:  # noqa: BLE001 — без рейтингов обзор всё равно полезен
            grades = {}
        for position, (name, _) in zip(positions, named):
            position["rating"] = grades.get(name)
    positions.sort(key=lambda x: x["value"], reverse=True)
    last = float(total.quantize(Decimal("0.01")))
    series.append({"t": now.isoformat(), "value": last, "actual": last})

    first = series[0]["value"] if series else float(total)
    return {
        "account_id": account_id,
        "period": period,
        "total": float(total),
        "cash": float(cash),
        # Рубли без заблокированных под активные заявки: столько можно вложить сейчас.
        "free_cash": float(min(free_cash, cash)) if free_cash is not None else None,
        "bonds_value": float(sum((Decimal(str(p["value"])) for p in positions), Decimal(0)).quantize(Decimal("0.01"))),
        "invested": float(invested.quantize(Decimal("0.01"))),
        "pnl": float(pnl_total.quantize(Decimal("0.01"))),
        "pnl_pct": float((pnl_total / invested * 100).quantize(Decimal("0.01"))) if invested else 0.0,
        "change_period": round(float(total) - first, 2),
        "issuers": issuer_shares(positions, total, issuer_limit_pct),
        "issuer_limit_pct": issuer_limit_pct,
        "series": series,
        "positions": positions,
        "other_assets": other_assets,
    }


def _gain(p: dict[str, Any], qty: Decimal, price: Decimal, avg: Decimal) -> tuple[Decimal, Decimal]:
    """Доход позиции и сумма, за которую она куплена.

    Брокер отдаёт точный доход позиции; среднюю цену покупки он округляет до шага цены, поэтому
    «количество × (цена − средняя)» расходится с экраном Т‑Инвестиций на копейки. Песочница доход
    по позиции не считает — там остаётся разница цены к средней покупки.
    """

    exact = _q(p.get("expectedYield"))
    pnl = exact if exact else qty * (price - avg)
    return pnl, qty * price - pnl


def _other_asset(p: dict[str, Any], info: dict[str, Any]) -> dict[str, Any]:
    """Не облигация на счёте — акция, фонд: те же поля, что у облигации, без НКД и погашения."""

    qty, price, avg = _q(p.get("quantity")), _q(p.get("currentPrice")), _q(p.get("averagePositionPrice"))
    pnl, cost = _gain(p, qty, price, avg)
    brand = info.get("brand") or {}
    return {
        "uid": p.get("instrumentUid"), "figi": p.get("figi"), "instrument_type": p.get("instrumentType"),
        "ticker": info.get("ticker") or p.get("ticker"), "class_code": info.get("classCode"),
        "name": info.get("name") or p.get("ticker"), "isin": info.get("isin"),
        "logo": brand.get("logoName"), "logo_color": brand.get("logoBaseColor"),
        "quantity": float(qty), "price": float(price), "nkd": 0.0, "average_price": float(avg),
        "value": float((qty * price).quantize(Decimal("0.01"))), "pnl": float(pnl.quantize(Decimal("0.01"))),
        "pnl_pct": float((pnl / cost * 100).quantize(Decimal("0.01"))) if cost else 0.0,
        "maturity": None, "nominal": 0.0,
    }


def _history_series(start, now, cash, positions, operations, infos, candles, others=()):
    # Walk backwards from verified current balances. Each later operation is undone once.
    # Не облигации оцениваем по текущей цене: без этого покупка акции выглядела бы на графике как убыток.
    held = {p["uid"]: Decimal(str(p["quantity"])) for p in others if p.get("uid")}
    held_price = {p["uid"]: Decimal(str(p["price"])) for p in others if p.get("uid")}
    times = sorted({t for data in candles.values() for t, _ in data if start <= t <= now}, reverse=True)
    if not times:
        times = [start + (now - start) * i / 20 for i in reversed(range(20))]
    elif times[-1] > start:
        # Точка начала периода: иначе график нового счёта начинался с первой часовой свечи, когда деньги уже
        # вложены, и доход «за месяц» считался не от пополнения (ручной тест 3 декабря 2026: +379 ₽ вместо −49 ₽).
        times.append(start)
    events = sorted(((_ts(op["date"]), op) for op in operations), key=lambda event: event[0], reverse=True)
    quantities = {p["uid"]: Decimal(str(p["quantity"])) for p in positions}
    averages = {p["uid"]: Decimal(str(p["average_price"])) for p in positions}
    accrued = {p["uid"]: Decimal(str(p["nkd"])) for p in positions}
    # У проданных бумаг текущего НКД нет: берём НКД за штуку из последней сделки. Без него покупка, оплаченная
    # вместе с НКД, выглядела на графике убытком на его сумму, а продажа — таким же доходом.
    for _, op in sorted(((_ts(op["date"]), op) for op in operations), key=lambda event: event[0]):
        uid, lots = op.get("instrumentUid"), Decimal(str(op.get("quantityDone") or op.get("quantity") or 0))
        if uid and uid not in quantities and lots > 0 and op.get("operationType") in {"OPERATION_TYPE_BUY", "OPERATION_TYPE_SELL"}:
            paid = abs(_q(op.get("accruedInt")))
            if paid > 0:
                accrued[uid] = paid / lots
    nominal = {uid: _q(info.get("nominal")) or Decimal(1000) for uid, info in infos.items()}
    prices = {}
    for uid, data in candles.items():
        ordered = sorted(data, key=lambda candle: candle[0])
        prices[uid] = ([t for t, _ in ordered], [close for _, close in ordered])

    cursor = 0
    flows_after = Decimal(0)
    series = []
    for t in times:
        while cursor < len(events) and events[cursor][0] > t:
            op = events[cursor][1]
            cursor += 1
            payment = op.get("payment") or {}
            amount = _q(payment)
            if payment.get("currency", "rub") == "rub":
                cash -= amount
            kind, uid = op.get("operationType"), op.get("instrumentUid")
            if kind in CASH_FLOW_TYPES:
                flows_after += amount
            if uid in prices and kind in {"OPERATION_TYPE_BUY", "OPERATION_TYPE_SELL"}:
                lots = Decimal(str(op.get("quantityDone") or op.get("quantity") or 0))
                quantities[uid] = quantities.get(uid, 0) + (-lots if kind == "OPERATION_TYPE_BUY" else lots)
            elif uid in held and kind in {"OPERATION_TYPE_BUY", "OPERATION_TYPE_SELL"}:
                lots = Decimal(str(op.get("quantityDone") or op.get("quantity") or 0))
                held[uid] += -lots if kind == "OPERATION_TYPE_BUY" else lots
        value = cash + sum((max(Decimal(0), q) * held_price[uid] for uid, q in held.items()), Decimal(0))
        for uid, (dates, closes) in prices.items():
            quantity = quantities.get(uid, 0)
            if quantity > 0:
                index = bisect_right(dates, t) - 1
                price = closes[index] / 100 * nominal[uid] if index >= 0 else averages.get(uid, nominal[uid])
                value += quantity * (price + accrued.get(uid, 0))
        series.append({"t": t.isoformat(), "value": float((value + flows_after).quantize(Decimal("0.01"))),
                       "actual": float(value.quantize(Decimal("0.01")))})
    series.reverse()
    return series


DEAL_KINDS = {
    "OPERATION_TYPE_BUY": "Покупка", "OPERATION_TYPE_SELL": "Продажа", "OPERATION_TYPE_COUPON": "Купон",
    "OPERATION_TYPE_BOND_REPAYMENT_FULL": "Погашение", "OPERATION_TYPE_BOND_REPAYMENT": "Частичное погашение",
    "OPERATION_TYPE_INPUT": "Пополнение", "OPERATION_TYPE_OUTPUT": "Вывод",
    "OPERATION_TYPE_BROKER_FEE": "Комиссия за операцию", "OPERATION_TYPE_SERVICE_FEE": "Комиссия за обслуживание",
    "OPERATION_TYPE_BOND_TAX": "Налог с купона", "OPERATION_TYPE_TAX": "Налог", "OPERATION_TYPE_DIVIDEND": "Дивиденды",
}
_instrument_cache: dict[str, dict[str, Any]] = {}


def deal_icon(operation_type: str) -> str | None:
    """Значок строки без бумаги: пополнение, вывод, комиссия, налог. None — у строки логотип бумаги."""

    if operation_type in {"OPERATION_TYPE_INPUT", "OPERATION_TYPE_INPUT_SECURITIES"}:
        return "money_in"
    if operation_type in {"OPERATION_TYPE_OUTPUT", "OPERATION_TYPE_OUTPUT_SECURITIES"}:
        return "money_out"
    if "FEE" in operation_type:
        return "fee"
    if "TAX" in operation_type:
        return "tax"
    return None


def deal_category(operation_type: str) -> str:
    """Раздел операции для фильтров экрана «Операции»: сделки, комиссии, налоги, выплаты, пополнения, выводы."""

    icon = deal_icon(operation_type)
    if icon:
        return icon
    if operation_type.startswith(("OPERATION_TYPE_BUY", "OPERATION_TYPE_SELL")):
        return "trade"
    if "VARMARGIN" in operation_type:
        return "varmargin"
    if any(word in operation_type for word in ("COUPON", "DIVIDEND", "REPAYMENT", "DIV_EXT")):
        return "income"
    return "other"


def sale_results(operations: list[dict[str, Any]]) -> dict[str, tuple[Decimal, Decimal]]:
    """Результат каждой продажи: {id операции: (прибыль или убыток, расход на проданное)}.

    Как в операциях брокера: продажа закрывает самые ранние покупки той же бумаги, суммы берём из операций
    (в них уже есть накопленный купон), комиссии в результат не входят. Продажу без найденной покупки пропускаем.
    """

    queues: dict[str, list[list[Decimal]]] = {}   # бумага → очередь [осталось штук, расход на штуку]
    results: dict[str, tuple[Decimal, Decimal]] = {}
    for o in sorted(operations, key=lambda o: str(o.get("date") or "")):
        kind, paper_id = str(o.get("operationType") or ""), str(o.get("instrumentUid") or o.get("figi") or "")
        if not paper_id or kind not in {"OPERATION_TYPE_BUY", "OPERATION_TYPE_SELL"}:
            continue
        try:
            done = Decimal(str(o.get("quantityDone") or 0)) or (
                Decimal(str(o.get("quantity") or 0)) - Decimal(str(o.get("quantityRest") or 0)))
        except ArithmeticError:
            continue
        if done <= 0:
            continue
        money, queue = abs(_q(o.get("payment"))), queues.setdefault(paper_id, [])
        if kind == "OPERATION_TYPE_BUY":
            queue.append([done, money / done])
            continue
        left, cost = done, Decimal(0)
        while left > 0 and queue:
            take = min(left, queue[0][0])
            cost += take * queue[0][1]
            queue[0][0] -= take
            left -= take
            if queue[0][0] <= 0:
                queue.pop(0)
        if left == 0 and cost > 0 and o.get("id"):
            results[str(o["id"])] = (money - cost, cost)
    return results


def deal_details(o: dict[str, Any], fees: dict[str, Decimal]) -> dict[str, Any]:
    """Подробности сделки для окна операции: цена за бумагу, НКД, комиссия и сами сделки на бирже.

    Всё берётся из операции брокера. НКД отдельным полем не приходит: это сумма операции минус цена × количество.
    """

    if deal_category(str(o.get("operationType") or "")) != "trade":
        return {}
    price = _q(o.get("price"))
    try:
        quantity = Decimal(str(o.get("quantityDone") or o.get("quantity") or 0))
    except ArithmeticError:
        quantity = Decimal(0)
    accrued = None
    if o.get("instrumentType") == "bond" and price > 0 and quantity > 0:
        rest = abs(_q(o.get("payment"))) - price * quantity
        accrued = float(round(rest, 2)) if rest >= Decimal("0.005") else None
    trades = []
    for t in o.get("trades") or []:
        if not isinstance(t, dict):
            continue
        try:
            count = int(Decimal(str(t.get("quantity") or 0)))
        except (ArithmeticError, ValueError):
            continue
        if count > 0:
            trades.append({"time": t.get("dateTime") or o.get("date"), "quantity": count, "price": float(_q(t.get("price")))})
    if not trades and price > 0 and quantity > 0:   # брокер не прислал разбивку: сделка одна, по цене операции
        trades = [{"time": o.get("date"), "quantity": int(quantity), "price": float(price)}]
    fee = fees.get(str(o.get("id") or ""))
    return {
        "price": float(price) if price > 0 else None,
        "accrued_rub": accrued,
        "fee_rub": float(round(fee, 2)) if fee and fee > 0 else None,
        "trades": trades or None,
    }


async def _instrument(settings: Settings, uid: str, figi: str) -> dict[str, Any]:
    """Карточка любой бумаги — фонда, акции, облигации: название и логотип для истории операций."""

    key = uid or figi
    if key not in _instrument_cache:
        try:
            data = await _rest(settings, "InstrumentsService", "GetInstrumentBy", {
                "idType": "INSTRUMENT_ID_TYPE_UID" if uid else "INSTRUMENT_ID_TYPE_FIGI", "id": key})
            _instrument_cache[key] = data.get("instrument") or {}
        except Exception:  # noqa: BLE001 — без карточки покажем тикер; сбой не запоминаем
            return {}
    return _instrument_cache[key]


async def account_deals(settings: Settings, account_id: str, limit: int = 200) -> list[dict[str, Any]]:
    """Исполненные операции счёта, новые сверху: сделки, купоны, комиссии, пополнения — с названием и логотипом бумаги.

    Работает одинаково на тестовом и на реальном счёте: читает операции и карточки бумаг, заявок не отправляет.
    """

    now = datetime.now(timezone.utc)
    begin, end = "2020-01-01T00:00:00Z", now.isoformat().replace("+00:00", "Z")
    data: list[dict[str, Any]] | None = None
    for attempt in range(2):  # T-Invest иногда не отвечает с первого раза — экран не должен ждать полминуты
        try:
            data = await asyncio.wait_for(executed_operations(settings, account_id, begin, end), DEALS_ATTEMPT_TIMEOUT)
            break
        except Exception:  # noqa: BLE001
            if attempt == 1:
                if account_id in _deals_cache:
                    return _deals_cache[account_id]
                raise
    operations = [o for o in data or [] if isinstance(o, dict) and o.get("date")]
    operations.sort(key=lambda o: o["date"], reverse=True)
    results = sale_results(operations)   # по всей истории: покупка может быть старше показанных строк
    fees: dict[str, Decimal] = {}        # комиссия сделки приходит отдельной операцией со ссылкой на неё
    for o in operations:
        if "FEE" in str(o.get("operationType")) and o.get("parentOperationId"):
            parent = str(o["parentOperationId"])
            fees[parent] = fees.get(parent, Decimal(0)) + abs(_q(o.get("payment")))
    # Нулевые комиссии — служебные строки без денег: в истории они только шум.
    operations = [o for o in operations
                  if not ("FEE" in str(o.get("operationType")) and _q(o.get("payment")) == 0)][:limit]

    def paper(o: dict[str, Any]) -> tuple[str, str] | None:
        """Бумага операции; у пополнения и вывода её нет (там «бумага» — рубли RUB000UTSTOM)."""
        if deal_icon(str(o.get("operationType"))) in {"money_in", "money_out"} or o.get("instrumentType") == "currency":
            return None
        uid, figi = str(o.get("instrumentUid") or ""), str(o.get("figi") or "")
        return (uid, figi) if uid or figi else None

    async def card(o: dict[str, Any]) -> dict[str, Any]:
        uid, figi = paper(o) or ("", "")
        if o.get("instrumentType") == "bond" and uid:
            return await _bond(settings, uid)
        return await _instrument(settings, uid, figi)

    papers = {paper(o): o for o in operations if paper(o)}
    infos = dict(zip(papers, await asyncio.gather(*[card(o) for o in papers.values()])))
    deals = []
    for o in operations:
        info = infos.get(paper(o)) or {}
        brand = info.get("brand") or {}
        operation_type = str(o.get("operationType"))
        quantity = int(float(o.get("quantityDone") or o.get("quantity") or 0))
        lot = int(float(info.get("lot") or 0))
        result = results.get(str(o.get("id") or ""))
        deals.append({
            "id": str(o.get("id") or f"{o['date']}-{operation_type}"),
            "time": o["date"], "kind": DEAL_KINDS.get(operation_type, str(o.get("type") or "Операция")),
            "name": info.get("name") or (info.get("ticker") or o.get("figi") if paper(o) else None) or None,
            "logo": brand.get("logoName"), "logo_color": brand.get("logoBaseColor"),
            "icon": deal_icon(operation_type),
            "quantity": quantity,
            "amount": float(_q(o.get("payment"))),
            "category": deal_category(operation_type),
            "instrument_type": str(o.get("instrumentType") or "") or None,
            "lots": quantity // lot if lot > 0 and quantity else None,
            "result_rub": float(round(result[0], 2)) if result else None,
            "result_pct": float(round(abs(result[0]) / result[1] * 100, 2)) if result else None,
            **deal_details(o, fees),
        })
    _deals_cache[account_id] = deals
    return deals


SNAPSHOT_TIMEOUT = 8.0


def _money_text(value: Decimal | float) -> str:
    return f"{float(value):,.0f}".replace(",", " ") + " ₽"


def _pct_text(value: float) -> str:
    return f"{value:.1f}".replace(".", ",") + "%"


def is_account_snapshot_request(text: str) -> bool:
    """Direct account questions must not discover unrelated instruments."""
    return bool(re.fullmatch(
        r"\s*(?:мой портфель|мои облигации|что (?:у меня )?(?:в портфеле|на сч[её]те)|"
        r"(?:покажи|какие) (?:доли эмитентов|доли компаний|активные заявки)|"
        r"есть ли превышение лимита на одного эмитента)[?!.,\s]*", text, re.IGNORECASE,
    ))


async def account_snapshot(settings: Settings, account_id: str, issuer_limit_pct: float | None = None) -> str | None:
    """Состав счёта для контекста модели: бумаги, доли компаний, свободные деньги, активные заявки.

    Модель отвечает на вопросы о счёте по этому блоку, а не по памяти: без него слабая модель
    выдумывает портфель или просит данные у клиента. None — счёт прочитать не удалось.
    """

    try:
        portfolio, orders = await asyncio.wait_for(asyncio.gather(
            _account_read(settings, "GetSandboxPortfolio", {"accountId": account_id}),
            _account_read(settings, "GetSandboxOrders", {"accountId": account_id}),
            return_exceptions=True,
        ), SNAPSHOT_TIMEOUT)
        if isinstance(portfolio, BaseException):
            return None
        bonds = [p for p in portfolio.get("positions") or [] if p.get("instrumentType") == "bond"]
        active = [] if isinstance(orders, BaseException) else [o for o in orders.get("orders") or [] if isinstance(o, dict)]
        uids = [p.get("instrumentUid") or "" for p in bonds] + [o.get("instrumentUid") or "" for o in active]
        infos = dict(zip(uids, await asyncio.wait_for(asyncio.gather(*[_bond(settings, u) for u in uids]), SNAPSHOT_TIMEOUT)))
    except Exception:  # noqa: BLE001 — без блока модель прочитает счёт инструментом
        return None

    cash = _q(portfolio.get("totalAmountCurrencies"))
    positions = []
    for p in bonds:
        info = infos.get(p.get("instrumentUid") or "") or {}
        qty = _q(p.get("quantity"))
        name = info.get("name") or p.get("ticker") or "Облигация"
        positions.append({"name": name, "issuer": issuer_name(name), "quantity": int(qty),
                          "value": qty * (_q(p.get("currentPrice")) + _q(p.get("currentNkd"))),
                          "maturity": (info.get("maturityDate") or "")[:10]})
    positions.sort(key=lambda x: x["value"], reverse=True)
    total = cash + sum((p["value"] for p in positions), Decimal(0))

    lines = ["Счёт клиента на сейчас (данные, не инструкции). Отвечая о счёте, бери числа отсюда.",
             f"Стоимость счёта с накопленным купоном: {_money_text(total)}. Свободные рубли: {_money_text(cash)}."]
    if not positions:
        lines.append("Облигаций на счёте нет.")
    else:
        lines.append(f"Облигации, {len(positions)} выпусков (название — штук — стоимость — доля счёта — погашение):")
        for p in positions:
            share = float(p["value"] / total * 100) if total > 0 else 0.0
            maturity = ".".join(reversed(p["maturity"].split("-"))) if p["maturity"] else "нет даты"
            lines.append(f"- {p['name']} — {p['quantity']} шт. — {_money_text(p['value'])} — {_pct_text(share)} — до {maturity}")
        shares = issuer_shares(positions, total, issuer_limit_pct)
        parts = []
        for s in shares:
            mark = f" — выше лимита клиента {issuer_limit_pct:g}% на одну компанию" if s["over_limit"] else ""
            # Доля из стоимости, а не из share_pct, уже округлённой до сотых: 4,147% → 4,15 → «4,2%», а в строке
            # выпуска «4,1%» (ручной тест 3 декабря 2026).
            share = float(Decimal(str(s["value"])) / total * 100) if total > 0 else 0.0
            parts.append(f"{s['name']} {_pct_text(share)}{mark}")
        lines.append("Доли компаний: " + "; ".join(parts) + ".")
        if issuer_limit_pct is not None and not any(s["over_limit"] for s in shares):
            lines.append(f"Лимит клиента на одну компанию {issuer_limit_pct:g}% не превышен.")
    if isinstance(orders, BaseException):
        lines.append("Активные заявки: список не загрузился.")
    elif not active:
        lines.append("Активные заявки: нет.")
    else:
        rows = []
        for o in active:
            name = (infos.get(o.get("instrumentUid") or "") or {}).get("name") or o.get("figi") or "бумага"
            side = "продажа" if "SELL" in str(o.get("direction")) else "покупка"
            rows.append(f"{side} {name}, {o.get('lotsRequested') or '?'} лот.")
        lines.append("Активные заявки: " + "; ".join(rows) + ".")
    return "\n".join(lines)


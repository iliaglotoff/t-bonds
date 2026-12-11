"""Налоги по счёту: что удержано в этом году, что удержат с купонов и что будет при продаже.

Только чтение T‑Invest. Ставки зависят от года, в котором получен доход:
- до 2026 года включительно купоны и прибыль от продажи — отдельная база: 13% до 2,4 млн ₽ за год и 15% с превышения;
- с 1 января 2027 года (закон принят Госдумой 24.11.2026) они складываются с зарплатой и облагаются по общей
  прогрессивной шкале 13–22%. Брокер по-прежнему удерживает 13%, разницу ФНС доначисляет по итогам года.
Зарплату клиента сервер не знает, поэтому отдаёт шкалу и купоны по годам, а ставку клиент выбирает на телефоне.
Удерживают и с купонов, и с прибыли от продаж: результат продаж и погашений года считаем по операциям
(realized_sales). Налог при продаже сегодня берётся с итога года: результат этих продаж плюс прибыль
от продажи того, что на счёте, минус уже удержанный налог с продаж.
Расчёт оценочный: брокер считает налог по всем счетам клиента и учитывает льготы, которых этот код не знает.
"""
from __future__ import annotations

import asyncio
import contextlib
import json
import time
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Any

from .concurrency import bounded_map
from .config import Settings
from .mcp_gateway import TInvestMCPGateway
from .portfolio_builder import _decode, _money
from .portfolio_view import _account_read, _bond, _q, executed_operations

RATE_PCT = 13.0
HIGH_RATE_PCT = 15.0
THRESHOLD_RUB = 2_400_000.0
# С этого года доход от ценных бумаг складывается с зарплатой и облагается по общей шкале.
PROGRESSIVE_FROM_YEAR = 2027
# Общая шкала НДФЛ: (от, до, ставка). Ставка действует на часть дохода внутри диапазона.
PROGRESSIVE_SCALE: tuple[tuple[float, float | None, float], ...] = (
    (0.0, 2_400_000.0, 13.0), (2_400_000.0, 5_000_000.0, 15.0), (5_000_000.0, 20_000_000.0, 18.0),
    (20_000_000.0, 50_000_000.0, 20.0), (50_000_000.0, None, 22.0),
)
# Сколько удерживает брокер с купона и при продаже и после 2027 года: разницу доначисляет ФНС.
AGENT_RATE_PCT = 13.0
LAW_NOTE = "Госдума приняла закон 24 ноября 2026 года. Новые ставки применяются к доходам с 1 января 2027 года."
# Готовый ответ держим недолго: после сделки налоги должны пересчитаться сразу, а купоны хранятся отдельно.
CACHE_TTL = 10
SCHEDULE_TTL = 6 * 60 * 60
FAILURE_TTL = 60
MAX_SCHEDULES = 2000
EVENTS_TIMEOUT = 12.0
FORECAST_TIMEOUT = 20.0
MAX_OPERATIONS = 50

_cache: dict[str, tuple[float, dict[str, Any]]] = {}
# (контур, бумага, день) → (до какого момента верно, купоны на одну бумагу по годам или None после неудачи)
_schedules: dict[tuple[str, str, date], tuple[float, dict[int, Decimal] | None]] = {}
_loading: dict[tuple[Any, str], asyncio.Task] = {}
_warming: set[asyncio.Task] = set()


def _rub(value: Decimal) -> float:
    return float(value.quantize(Decimal("0.01")))


def _day(value: Any) -> date | None:
    try:
        return date.fromisoformat(str(value)[:10])
    except (TypeError, ValueError):
        return None


def tax_operations(operations: list[dict[str, Any]]) -> tuple[Decimal, Decimal, Decimal, list[dict[str, Any]]]:
    """Из операций года: удержано всего, удержано с купонов, получено купонов и сами налоговые строки.

    У удержания выплата отрицательная, у возврата (корректировки) — положительная: в сумме получается чистый налог.
    """

    withheld = coupon_tax = coupons = Decimal(0)
    rows: list[dict[str, Any]] = []
    for o in operations:
        kind = str(o.get("operationType") or "")
        payment = _q(o.get("payment"))
        if kind == "OPERATION_TYPE_COUPON":
            coupons += payment
        if "TAX" not in kind or payment == 0:
            continue
        withheld -= payment
        if "BOND" in kind or "COUPON" in kind:
            coupon_tax -= payment
        title = str(o.get("type") or "").strip() or ("Возврат налога" if payment > 0 else "Удержание налога")
        rows.append({"date": str(o.get("date") or ""), "title": title, "amount_rub": _rub(-payment)})
    rows.sort(key=lambda r: r["date"], reverse=True)
    return withheld, coupon_tax, coupons, rows[:MAX_OPERATIONS]


def realized_sales(operations: list[dict[str, Any]], year: int) -> tuple[Decimal, bool]:
    """Результат продаж и погашений за год: (прибыль или убыток, все ли покупки нашлись).

    Считаем как брокер: по каждой бумаге продажи закрывают самые ранние покупки. Суммы берём из
    операций — в них уже есть накопленный купон, — комиссия сделки увеличивает расход покупки и
    уменьшает выручку продажи. Проданное без найденной покупки (перевод бумаг от другого брокера)
    в результат не входит, и второй элемент тогда False.
    """

    fees: dict[str, Decimal] = {}
    for o in operations:
        if "FEE" in str(o.get("operationType") or "") and o.get("parentOperationId"):
            parent = str(o["parentOperationId"])
            fees[parent] = fees.get(parent, Decimal(0)) - _q(o.get("payment"))
    lots: dict[str, list[list[Decimal]]] = {}   # бумага → очередь [осталось штук, расход на штуку]
    result = Decimal(0)
    complete = True
    for o in sorted(operations, key=lambda o: str(o.get("date") or "")):
        kind, paper = str(o.get("operationType") or ""), str(o.get("instrumentUid") or o.get("figi") or "")
        if not paper or kind not in {"OPERATION_TYPE_BUY", "OPERATION_TYPE_SELL", "OPERATION_TYPE_BOND_REPAYMENT_FULL"}:
            continue
        try:
            done = Decimal(str(o.get("quantityDone") or 0)) or (
                Decimal(str(o.get("quantity") or 0)) - Decimal(str(o.get("quantityRest") or 0)))
        except ArithmeticError:
            continue
        money, fee = abs(_q(o.get("payment"))), fees.get(str(o.get("id") or ""), Decimal(0))
        queue = lots.setdefault(paper, [])
        if kind == "OPERATION_TYPE_BUY":
            if done > 0:
                queue.append([done, (money + fee) / done])
            continue
        if done <= 0:   # погашение приходит без количества: гасится всё, что осталось
            done = sum((lot[0] for lot in queue), Decimal(0))
        if done <= 0:
            continue
        left, cost = done, Decimal(0)
        while left > 0 and queue:
            take = min(left, queue[0][0])
            cost += take * queue[0][1]
            queue[0][0] -= take
            left -= take
            if queue[0][0] <= 0:
                queue.pop(0)
        matched = done - left
        if left > 0:
            complete = False
        if matched > 0 and str(o.get("date") or "")[:4] == str(year):
            result += (money - fee) * matched / done - cost
    return result, complete


def sale_tax(gain: Decimal) -> Decimal:
    """Налог с прибыли при продаже по базовой ставке; с убытка налога нет. Накопленный купон и комиссии не учтены."""

    return (gain * Decimal(str(RATE_PCT)) / 100) if gain > 0 else Decimal(0)


def coupons_within(events: list[dict[str, Any]], today: date, until: date) -> Decimal:
    """Купоны на одну бумагу до даты until. Необъявленный купон берём равным последнему известному."""

    return sum(coupons_by_year(events, today, until).values(), Decimal(0))


def coupons_by_year(events: list[dict[str, Any]], today: date, until: date) -> dict[int, Decimal]:
    """Купоны на одну бумагу до даты until по году выплаты: от года зависит ставка налога."""

    by_year: dict[int, Decimal] = {}
    last = Decimal(0)
    seen: set[str] = set()
    for e in sorted(events, key=lambda e: str(e.get("payDate") or e.get("eventDate") or "")):
        if e.get("eventType") != "EVENT_TYPE_CPN":
            continue
        pay = _day(e.get("payDate") or e.get("eventDate"))
        key = str(e.get("eventDate") or e.get("payDate"))
        if pay is None or pay <= today or key in seen:
            continue
        seen.add(key)
        amount = _money(e.get("payOneBond"))
        if amount > 0:
            last = amount
        if pay <= until:
            by_year[pay.year] = by_year.get(pay.year, Decimal(0)) + (amount if amount > 0 else last)
    return by_year


def _years(by_year: dict[int, Decimal]) -> list[dict[str, Any]]:
    return [{"year": year, "coupons_rub": _rub(value)} for year, value in sorted(by_year.items())]


def _is_error(raw: Any) -> bool:
    try:
        payload = json.loads(raw)
    except (TypeError, ValueError):
        return True
    return not isinstance(payload, dict) or bool(payload.get("isError"))


def _fresh_schedule(url: str, instrument_id: str, today: date) -> dict[int, Decimal] | None | bool:
    """Купоны бумаги из памяти; None — недавно не удалось получить; False — в памяти нет."""

    hit = _schedules.get((url, instrument_id, today))
    return hit[1] if hit and hit[0] > time.monotonic() else False


async def _fetch_schedules(settings: Settings, account_id: str, ids: list[str], today: date) -> None:
    until = today + timedelta(days=365)
    url = settings.t_invest_mcp_url

    def remember(instrument_id: str, value: dict[int, Decimal] | None) -> None:
        if len(_schedules) >= MAX_SCHEDULES:
            for key in sorted(_schedules, key=lambda k: _schedules[k][0])[:MAX_SCHEDULES // 10 or 1]:
                del _schedules[key]
        _schedules[(url, instrument_id, today)] = (time.monotonic() + (SCHEDULE_TTL if value is not None else FAILURE_TTL), value)

    async with TInvestMCPGateway(url, settings.t_invest_token, account_id) as gateway:
        async def one(instrument_id: str) -> None:
            try:
                raw = await asyncio.wait_for(gateway.call("invest_get_bond_events", {
                    "instrumentId": instrument_id, "from": f"{today.isoformat()}T00:00:00Z",
                    "to": f"{until.isoformat()}T00:00:00Z", "responseView": ["FULL"]}), EVENTS_TIMEOUT)
                # Отказ брокера — не «купонов нет»: на часы его запоминать нельзя.
                if _is_error(raw):
                    raise ValueError("broker error")
                events = [e for e in _decode(raw).get("events") or [] if isinstance(e, dict)]
            except Exception:  # noqa: BLE001 — без событий по бумаге прогноз по ней не считаем
                remember(instrument_id, None)
                return
            remember(instrument_id, coupons_by_year(events, today, until))

        await bounded_map(one, ids, limit=5)


async def coupon_schedules(settings: Settings, account_id: str, ids: list[str], today: date) -> dict[str, dict[int, Decimal]]:
    """Купоны за 12 месяцев на одну бумагу: instrument_id → {год выплаты: рублей}.

    График купонов одинаков для всех клиентов и меняется редко, поэтому хранится в памяти несколько часов.
    Одинаковые запросы не дублируются, а начатая загрузка доводится до конца, даже если её перестали ждать.
    """

    url, loop = settings.t_invest_mcp_url, asyncio.get_running_loop()
    for _ in range(2):
        missing = [i for i in dict.fromkeys(ids) if _fresh_schedule(url, i, today) is False]
        if not missing:
            break
        key = (loop, url)
        task = _loading.get(key)
        mine = task is None or task.done()
        if mine:
            task = asyncio.create_task(_fetch_schedules(settings, account_id, missing, today))
            _loading[key] = task

            def finished(done: asyncio.Task, key=key) -> None:
                if _loading.get(key) is done:
                    del _loading[key]
                if not done.cancelled():
                    done.exception()   # забираем ошибку: её увидит тот, кто ждёт

            task.add_done_callback(finished)
        try:
            await asyncio.shield(task)
        except Exception:  # noqa: BLE001 — чужая неудачная загрузка не мешает попробовать самим
            if mine:
                raise
        if mine:
            break
    found = {i: _fresh_schedule(url, i, today) for i in ids}
    return {i: v for i, v in found.items() if isinstance(v, dict)}


def warm_coupons(settings: Settings, account_id: str, ids: list[str]) -> None:
    """Готовит купоны для вкладки «Налоги», пока клиент смотрит портфель. Ничего не ждёт и не роняет."""

    today = date.today()
    missing = [i for i in ids if _fresh_schedule(settings.t_invest_mcp_url, i, today) is False]
    if not missing:
        return

    async def run() -> None:
        with contextlib.suppress(Exception):
            await coupon_schedules(settings, account_id, missing, today)

    task = asyncio.create_task(run())
    _warming.add(task)
    task.add_done_callback(_warming.discard)


async def _forecast(settings: Settings, account_id: str, items: list[dict[str, Any]],
                    today: date) -> dict[str, dict[int, Decimal]]:
    """Купоны за 12 месяцев по бумагам: instrument_id → {год выплаты: рублей на всю позицию}."""

    ids = [i["instrument_id"] for i in items if i["instrument_id"]]
    schedules = await coupon_schedules(settings, account_id, ids, today)
    return {i["instrument_id"]: {year: value * i["quantity"] for year, value in schedules[i["instrument_id"]].items()}
            for i in items if i["instrument_id"] in schedules}


async def tax_summary(settings: Settings, account_id: str, today: date | None = None) -> dict[str, Any]:
    key = f"{settings.t_invest_mcp_url}:{account_id}"
    hit = _cache.get(key)
    if today is None and hit and time.monotonic() - hit[0] < CACHE_TTL:
        return hit[1]
    current = today or date.today()
    now = datetime.now(timezone.utc)
    operations_data, portfolio = await asyncio.gather(
        # Операции за всё время: продажам этого года нужны покупки прошлых лет.
        executed_operations(settings, account_id, "2020-01-01T00:00:00Z", now.isoformat().replace("+00:00", "Z"),
                            _account_read),
        _account_read(settings, "GetSandboxPortfolio", {"accountId": account_id}),
    )
    history = [o for o in operations_data if isinstance(o, dict)]
    operations = [o for o in history if str(o.get("date") or "")[:4] == str(current.year)]
    withheld, coupon_tax, coupons, rows = tax_operations(operations)
    realized, realized_complete = realized_sales(history, current.year)

    held = [p for p in portfolio.get("positions") or []
            if p.get("instrumentType") == "bond" and _q(p.get("quantity")) > 0 and p.get("instrumentUid")]
    cards = await asyncio.gather(*[_bond(settings, str(p["instrumentUid"])) for p in held])
    items: list[dict[str, Any]] = []
    for p, card in zip(held, cards):
        quantity = _q(p.get("quantity"))
        gain = (_q(p.get("currentPrice")) - _q(p.get("averagePositionPrice"))) * quantity
        brand = card.get("brand") or {}
        iid = f"{card['ticker']}_{card['classCode']}" if card.get("ticker") and card.get("classCode") else ""
        items.append({"name": str(card.get("name") or p.get("ticker") or ""), "instrument_id": iid, "quantity": quantity,
                      "gain": gain, "logo": brand.get("logoName"), "logo_color": brand.get("logoBaseColor")})

    forecast: dict[str, dict[int, Decimal]] | None
    try:
        forecast = await asyncio.wait_for(_forecast(settings, account_id, items, current), FORECAST_TIMEOUT) if items else {}
    except Exception:  # noqa: BLE001 — прогноз купонов необязателен: остальное показываем
        forecast = None

    rate = Decimal(str(RATE_PCT)) / 100
    positions = []
    for item in items:
        split = forecast.get(item["instrument_id"]) if forecast is not None else None
        coupons_year = sum(split.values(), Decimal(0)) if split is not None else None
        positions.append({
            "name": item["name"], "instrument_id": item["instrument_id"] or None,
            "logo": item["logo"], "logo_color": item["logo_color"], "quantity": int(item["quantity"]),
            "gain_rub": _rub(item["gain"]), "gain_tax_rub": _rub(sale_tax(item["gain"])),
            "coupons_rub": _rub(coupons_year) if coupons_year is not None else None,
            "coupon_tax_rub": _rub(coupons_year * rate) if coupons_year is not None else None,
            "coupons_by_year": _years(split) if split is not None else None,
        })
    positions.sort(key=lambda p: p["gain_tax_rub"], reverse=True)
    complete = forecast is not None and all(i["instrument_id"] in forecast for i in items if i["instrument_id"])
    split_total: dict[int, Decimal] = {}
    for split in (forecast or {}).values():
        for year, value in split.items():
            split_total[year] = split_total.get(year, Decimal(0)) + value
    forecast_total = sum(split_total.values(), Decimal(0)) if forecast is not None and complete else None
    total_gain = sum((i["gain"] for i in items), Decimal(0))
    # Брокер считает налог с продаж за год целиком: результат уже сделанных продаж (прибыль или убыток)
    # плюс прибыль от продажи сегодня, минус налог с продаж, который уже удержан.
    sale_tax_paid = max(withheld - coupon_tax, Decimal(0))
    year_result = total_gain + (realized if realized_complete else Decimal(0))
    sale_tax_due = max(sale_tax(year_result) - (sale_tax_paid if realized_complete else Decimal(0)), Decimal(0))
    result = {
        "year": current.year,
        "withheld_rub": _rub(withheld), "coupon_tax_paid_rub": _rub(coupon_tax), "coupons_received_rub": _rub(coupons),
        "forecast_coupons_rub": _rub(forecast_total) if forecast_total is not None else None,
        "forecast_tax_rub": _rub(forecast_total * rate) if forecast_total is not None else None,
        "unrealized_gain_rub": _rub(total_gain),
        # Налог с итога года по продажам, который ещё не удержан: убытки уменьшают прибыль, прибыль
        # уже сделанных продаж в него входит.
        "unrealized_tax_rub": _rub(sale_tax_due),
        "rate_pct": RATE_PCT, "high_rate_pct": HIGH_RATE_PCT, "threshold_rub": THRESHOLD_RUB,
        "positions": positions, "operations": rows,
        # Купоны прогноза по году выплаты и шкала с 2027 года: налог по своей ставке считает приложение.
        "forecast_years": _years(split_total) if forecast_total is not None else None,
        "progressive_from_year": PROGRESSIVE_FROM_YEAR,
        "scale": [{"from_rub": low, "to_rub": high, "rate_pct": rate_pct} for low, high, rate_pct in PROGRESSIVE_SCALE],
        "agent_rate_pct": AGENT_RATE_PCT,
        "law_note": LAW_NOTE,
        # Продажи и погашения этого года: результат и налог, удержанный не с купонов.
        "realized_gain_rub": _rub(realized) if realized_complete else None,
        "sale_tax_paid_rub": _rub(sale_tax_paid),
    }
    if today is None and complete:   # неполный прогноз не запоминаем: загрузка купонов продолжается
        _cache[key] = (time.monotonic(), result)
    return result

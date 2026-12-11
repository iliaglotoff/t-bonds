"""Read the latest broker order by a verified ID and list executed bond trades."""
from __future__ import annotations

import asyncio
import re
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from .purchase import _decode
from .trading import exchange_order_id

MONTHS = "январь февраль март апрель май июнь июль август сентябрь октябрь ноябрь декабрь".split()
STATUSES = {
    "EXECUTION_REPORT_STATUS_FILL": "Исполнена",
    "EXECUTION_REPORT_STATUS_REJECTED": "Отклонена",
    "EXECUTION_REPORT_STATUS_CANCELLED": "Отменена",
    "EXECUTION_REPORT_STATUS_NEW": "Активна",
    "EXECUTION_REPORT_STATUS_PARTIALLYFILL": "Частично исполнена",
}


def history_intents(text: str) -> tuple[bool, bool]:
    operations = bool(re.search(r"(?:исполненн\w*\s+операц|истори\w*\s+(?:операц|сделок))", text, re.I))
    order = bool(re.search(r"(?:статус|состояни\w*)[^.?!]{0,30}(?:последн\w*|свеж\w*)\s+заявк", text, re.I))
    return operations, order


async def answer_history(gateway, store, settings, text, operations, order) -> str:
    mode = "sandbox" if settings.is_sandbox else "production"

    async def trades():
        now = datetime.now(ZoneInfo("Europe/Moscow"))
        begin = now - timedelta(days=30)
        end = now
        for month, name in enumerate(MONTHS, 1):
            if re.search(rf"\bза\s+{name}\b", text, re.I):
                year = now.year - (month > now.month)
                begin = now.replace(year=year, month=month, day=1, hour=0, minute=0, second=0, microsecond=0)
                end = min(now, (begin + timedelta(days=32)).replace(day=1))
                break
        try:
            items = await _operations(settings, begin, end)
        except Exception:
            return "Не удалось получить историю исполненных операций от T‑Invest."
        bonds = [r for r in items if str(r.get("instrumentType", "")).lower() == "bond"
                 and str(r.get("operationType", "")) in {"OPERATION_TYPE_BUY", "OPERATION_TYPE_SELL"}]
        heading = f"Исполненные операции с облигациями с {begin:%d.%m.%Y} по {end:%d.%m.%Y}"
        if not bonds:
            return heading + " — покупок и продаж облигаций не было."
        bonds.sort(key=lambda r: str(r.get("date") or ""), reverse=True)
        names = await _names(settings, bonds[:12])
        return heading + ":\n" + "\n".join(
            f"• {_day(r)} · {'продажа' if str(r.get('operationType', '')).endswith('SELL') else 'покупка'} · {name}"
            for r, name in zip(bonds[:12], names))

    async def latest():
        saved = next((o for o in store.history(limit=50)
                      if o.account_id == settings.sandbox_account_id and o.environment == mode), None)
        identifier = exchange_order_id(saved.result) if saved and saved.status == "submitted" else None
        if not identifier:
            try:
                data = _decode(await gateway.call("invest_get_orders", {}))
                active = data.get("orders")
                if not isinstance(active, list):
                    raise ValueError("Missing orders")
                stamped = [r for r in active if r.get("orderId") and (r.get("orderDate") or r.get("date"))]
                if stamped:
                    row = max(stamped, key=lambda x: str(x.get("orderDate") or x.get("date")))
                    identifier = row["orderId"]
                elif len(active) == 1:
                    identifier = active[0].get("orderId")
            except Exception:
                return "Не удалось проверить активные заявки. Исторический статус не подтверждён."
        if not identifier:
            if saved:
                labels = {"pending": "ждёт подтверждения", "cancelled": "отменён до отправки",
                          "failed": "завершился ошибкой", "submitting": "отправка проверяется",
                          "submitted": "отправлен, статус брокера не подтверждён"}
                return f"Последний черновик в T‑Bonds ({saved.instrument_name}) — {labels[saved.status]}."
            return ("У последней исторической заявки нет подтверждённого идентификатора на выбранном счёте. "
                    "Пустой список активных заявок сам по себе ничего не говорит об исполнении старых заявок.")
        try:
            state = _decode(await gateway.call("invest_get_order_state", {"orderId": identifier, "responseView": ["FULL"]}))
            state = state.get("orderState") or state
            status = STATUSES.get(state.get("executionReportStatus"))
        except Exception:
            status = None
        return f"Статус заявки по данным T‑Invest — {status.lower()}." if status else "T‑Invest не подтвердил состояние этой заявки."

    tasks = ([trades()] if operations else []) + ([latest()] if order else [])
    return "\n\n".join(await asyncio.gather(*tasks))


async def active_orders(gateway, settings=None) -> str:
    """An empty active list says nothing about earlier submissions or fills."""
    try:
        data = None
        if settings is not None:
            # Компактный ответ MCP не содержит идентификатор бумаги — без него вместо названия выходило «облигация».
            from .trading import list_active_orders
            try:
                data = await list_active_orders(settings)
            except Exception:  # noqa: BLE001 — прочитаем через MCP
                data = None
        if not isinstance(data, dict):
            data = _decode(await gateway.call("invest_get_orders", {}))
        rows = data.get("orders")
        if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
            raise ValueError("Invalid active orders payload")
    except Exception:
        return "Не удалось получить список активных заявок от T‑Invest."
    if not rows:
        return "По данным T‑Invest, на выбранном счёте сейчас нет активных заявок."
    lines = []
    names: list[str | None] = [None] * len(rows[:12])
    if settings is not None:
        try:
            names = await _names(settings, rows[:12])
        except Exception:  # noqa: BLE001 — без названий покажем тикеры
            pass
    for row, known in zip(rows[:12], names):
        name = known or row.get("ticker") or row.get("instrumentUid") or row.get("figi") or "Инструмент не указан"
        side = {"ORDER_DIRECTION_BUY": "покупка", "ORDER_DIRECTION_SELL": "продажа"}.get(row.get("direction"), "сторона не указана")
        status = STATUSES.get(row.get("executionReportStatus"), "статус не указан")
        lots = row.get("lotsRequested")
        quantity = f" · лотов: {lots}" if lots is not None else ""
        lines.append(f"• {name} · {side}{quantity} · {status.lower()}")
    tail = ["Остальные заявки доступны в разделе «Заявки»."] if len(rows) > 12 else []
    return "\n".join([f"Активные заявки на выбранном счёте — {len(rows)}.", *lines, *tail])


# Вопрос о полученных купонах — про операции счёта, а не про бумаги, которые лежат сейчас.
COUPON_INCOME = re.compile(
    r"(?:заработал\w*|получил\w*|пришл\w*|поступил\w*|начислил\w*|начислен\w*|выплатил\w*|выплачен\w*)"
    r"[^.?!]{0,30}купон|купон\w*[^.?!]{0,30}(?:заработал|получил|пришл|поступил|начисл|выплатил|выплачен)",
    re.I,
)


def coupon_income_intent(text: str) -> bool:
    return bool(COUPON_INCOME.search(text or ""))


def _payments(n: int) -> str:
    word = "выплата" if n % 10 == 1 and n % 100 != 11 else (
        "выплаты" if n % 10 in (2, 3, 4) and n % 100 not in (12, 13, 14) else "выплат")
    return f"{n} {word}"


def _money_text(value) -> str:
    return f"{value:,.2f}".replace(",", " ").replace(".", ",") + " ₽"


async def _operations(settings, begin: datetime, end: datetime, read=None) -> list[dict]:
    """Исполненные операции счёта напрямую из T‑Invest.

    MCP-инструмент операций не применяет фильтр по типам и отдаёт всю историю — шлюз обрезает такой ответ.
    """

    from .portfolio_view import executed_operations

    utc = lambda d: d.astimezone(ZoneInfo("UTC")).isoformat().replace("+00:00", "Z")
    return await executed_operations(settings, settings.sandbox_account_id, utc(begin), utc(end), read)


async def _names(settings, rows: list[dict]) -> list[str]:
    from .portfolio_view import _bond, _instrument

    async def one(r: dict) -> str:
        if r.get("name"):
            return str(r["name"])
        uid = r.get("instrumentUid")
        card = await _bond(settings, uid) if uid else {}
        if not card.get("name") and (uid or r.get("figi")):
            card = await _instrument(settings, str(uid or ""), str(r.get("figi") or ""))
        return str(card.get("name") or r.get("ticker") or r.get("figi") or "облигация")

    return list(await asyncio.gather(*(one(r) for r in rows)))


def _day(r: dict) -> str:
    day = str(r.get("date") or "")[:10]
    return f"{day[8:10]}.{day[5:7]}.{day[:4]}" if len(day) == 10 else day


async def coupon_income(settings, text: str, read=None) -> str:
    """Купоны и налог с них, которые брокер уже провёл по счёту с начала года (или за прошлый год)."""
    from .portfolio_view import _q

    now = datetime.now(ZoneInfo("Europe/Moscow"))
    year = now.year - 1 if re.search(r"прошл\w*\s+год", text, re.I) else now.year
    begin = datetime(year, 1, 1, tzinfo=now.tzinfo)
    end = min(now, datetime(year + 1, 1, 1, tzinfo=now.tzinfo))
    try:
        items = await _operations(settings, begin, end, read)
    except Exception:
        return "Не удалось получить купонные выплаты от T‑Invest. Повторите запрос чуть позже."
    kind = lambda r: str(r.get("operationType") or "")
    coupons = [r for r in items if kind(r) == "OPERATION_TYPE_COUPON"]
    tax = -sum((_q(r.get("payment")) for r in items if kind(r) == "OPERATION_TYPE_BOND_TAX"), start=_q(None))
    last_day = end - timedelta(days=1) if end.year > year else end
    period = f"с {begin:%d.%m.%Y} по {last_day:%d.%m.%Y}"
    if not coupons:
        return f"{period[0].upper()}{period[1:]} купонных выплат на выбранный счёт не поступало."
    total = sum((_q(r.get("payment")) for r in coupons), start=_q(None))
    lines = [f"{period[0].upper()}{period[1:]} на счёт пришло купонов на {_money_text(total)} "
             f"({_payments(len(coupons))}). Налог с купонов удержан: {_money_text(tax)}. "
             f"После налога — {_money_text(total - tax)}."]
    latest = sorted(coupons, key=lambda r: str(r.get("date") or ""), reverse=True)[:8]
    for r, name in zip(latest, await _names(settings, latest)):
        lines.append(f"• {_day(r)} · {name} · {_money_text(_q(r.get('payment')))}")
    return "\n".join(lines)

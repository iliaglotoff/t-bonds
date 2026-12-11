"""Read historical observations explicitly requested in chat."""
from __future__ import annotations

import asyncio
import re
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from .chat_answers import _find_bonds
from .purchase import _decode
from .security import is_advice_question, is_order_preparation_request

MOSCOW = ZoneInfo("Europe/Moscow")
ISSUE = re.compile(r"(?:ОФЗ|OFZ)\s*\d{5}|\b(?:(?:RU|SU)[A-Z0-9]{10}|[A-Z0-9]{3,25}_[A-Z0-9]{2,12})(?:_[A-Z0-9]+)?\b", re.I)


def requested_reads(text: str) -> set[str]:
    if is_advice_question(text) or is_order_preparation_request(text):
        return set()
    topics = set()
    if re.search(r"свеч[иуае]|дневн\w*\s+свеч", text, re.I):
        topics.add("candles")
    if re.search(r"обезличенн\w*\s+сделк|последн\w*\s+(?:(?:три|две|\d+)\s+)?сделк\w*\s+на бирже", text, re.I):
        topics.add("last_trades")
    if (re.search(r"нкд|накопленн\w*\s+купонн\w*\s+доход", text, re.I)
            and (_dates(text) or not re.search(r"котировк|цен[ауеы]|стоит|стоимост", text, re.I))):
        topics.add("bond_accrued")
    if (re.search(r"расписани\w*\s+торг|торгов\w*\s+(?:календарь|расписание)", text, re.I)
            and re.search(r"сегодня|завтра|послезавтра", text, re.I)):
        topics.add("trading_schedule")
        if re.search(r"новост", text, re.I):
            topics.add("news")
    return topics


def _utc(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _stamp(day: date) -> str:
    return _utc(datetime.combine(day, time(), tzinfo=MOSCOW))


def _schedule_rows(exchanges: list, start: date, end: date) -> list[str]:
    rows = []
    for exchange in exchanges:
        for record in exchange.get("days", []):
            value = str(record.get("date", ""))[:10]
            if not start.isoformat() <= value <= end.isoformat():
                continue
            if record.get("isTradingDay") is False:
                rows.append(f"• {value} — нет торгов")
                continue
            session = next((item.get("interval") or {} for item in record.get("intervals", [])
                            if item.get("type") == "regular_trading_session_main"), {})
            if session.get("startTs") and session.get("endTs"):
                times = [datetime.fromisoformat(session[key]).astimezone(MOSCOW).strftime("%H:%M")
                         for key in ("startTs", "endTs")]
                rows.append(f"• {value} — основная сессия {times[0]}–{times[1]} МСК")
            else:
                rows.append(f"• {value} — торговый день, часы основной сессии не подтверждены")
    return rows


def _value(value) -> str:
    from .portfolio_view import _q
    if isinstance(value, dict) and value.get("value") is None:
        return format(_q(value).normalize(), "f")
    if isinstance(value, dict):
        value = value["value"]
    return str(value) if value is not None else "—"


def _dates(text: str) -> list[date]:
    months = "января февраля марта апреля мая июня июля августа сентября октября ноября декабря".split()
    dates = []
    for day, month, year in re.findall(r"\b(\d{1,2})\s+(" + "|".join(months) + r")\s+(\d{4})\b", text.lower()):
        try:
            dates.append(date(int(year), months.index(month) + 1, int(day)))
        except ValueError:
            continue
    for day, month, year in re.findall(r"\b(\d{1,2})\.(\d{1,2})\.(\d{4})\b", text):
        try:
            dates.append(date(int(year), int(month), int(day)))
        except ValueError:
            continue
    return sorted(set(dates))


async def market_history(gateway, text: str, topics: set[str], *, remember=None) -> str:
    m = ISSUE.search(text)
    needs_issue = bool(topics & {"candles", "last_trades", "bond_accrued"}) or ("news" in topics and bool(m))
    instrument = None
    if needs_issue:
        if not m:
            return "Для запроса укажите тикер, ISIN или номер выпуска ОФЗ."
        raw_query = m[0].upper()
        rows = await _find_bonds(gateway, raw_query.split("_")[0])
        if "_" in raw_query:
            rows = [r for r in rows if f"{r['ticker']}_{r['classCode']}" == raw_query]
        if len(rows) != 1:
            return "Не удалось однозначно определить выпуск по каталогу T‑Invest. Укажите тикер или ISIN."
        ticker = f"{rows[0]['ticker']}_{rows[0]['classCode']}"
        instrument = rows[0].get("uid") or ticker
        if remember:
            remember(ticker)
    now = datetime.now(MOSCOW)
    day = now.date()
    requested = _dates(text)
    n = re.search(r"последн\w*\s+(\d{1,3})\s+д", text, re.I)
    day_count = min(90, max(1, int(n[1]))) if n else 7
    start = day - timedelta(days=day_count - 1)
    period = {"from": _stamp(start), "to": _utc(now)}
    trade_n = re.search(r"последн\w*\s+(\d{1,2}|три|две)\s+(?:обезличенн\w*\s+)?сделк", text, re.I)
    limit = min(20, int(trade_n[1]) if trade_n[1].isdigit() else (2 if trade_n[1] == "две" else 3)) if trade_n else 3

    async def read(tool, args, title, schema, render):
        try:
            data = _decode(await gateway.call("invest_get_" + tool, args))
            rows = data.get(schema)
            if not isinstance(rows, list) or data.get("error"):
                return f"**{title}.** T‑Invest не вернул данные в ожидаемом формате."
            entries = render(rows)
        except Exception:
            return f"**{title}.** Не удалось получить данные T‑Invest."
        return f"**{title}.**\n" + ("\n".join(entries) if entries else "В ответе источника записи за запрошенный период отсутствуют.")

    tasks = []
    iid = {"instrumentId": instrument}
    if "candles" in topics:
        tasks.append(read("candles", iid | period | {"interval": "CANDLE_INTERVAL_DAY"}, "Дневные свечи", "candles",
                          lambda rows: [
                              f"• {str(r.get('time', ''))[:10]} — "
                              f"{'текущая цена' if r.get('isComplete') is False else 'закрытие'} "
                              f"{_value(r.get('close'))}, объём {_value(r.get('volume'))}"
                              for r in rows[-20:]
                          ]))
    if "last_trades" in topics:
        tasks.append(read("last_trades", iid | {"from": _utc(now - timedelta(hours=1)), "to": _utc(now),
                                               "tradeSource": "TRADE_SOURCE_EXCHANGE"},
                          "Последние сделки биржи за час", "trades",
                          lambda rows: [f"• {r.get('time')} — цена {_value(r.get('price'))}, объём {_value(r.get('quantity'))}"
                                        for r in sorted(rows, key=lambda x: str(x.get("time", "")), reverse=True)[:limit]]))
    if "bond_accrued" in topics:
        days = requested or [day]
        if (days[-1] - days[0]).days > 365:
            return "Для истории НКД укажите период до одного года."
        tasks.append(read("bond_accrued", iid | {"from": _stamp(days[0]), "to": _stamp(days[-1] + timedelta(days=1))},
                          "НКД на бумагу", "accruedInterests",
                          lambda rows: [f"• {d:%d.%m.%Y} — " + next(
                              (f"{_value(r.get('value', r.get('amount')))} в валюте выпуска"
                               for r in rows if str(r.get("date", ""))[:10] == d.isoformat()), "значение отсутствует")
                              for d in days]))
    if "trading_schedule" in topics:
        offsets = [i for i, word in enumerate(("сегодня", "завтра", "послезавтра"))
                   if re.search(rf"\b{word}\b", text, re.I)]
        start_day, end_day = day + timedelta(days=min(offsets)), day + timedelta(days=max(offsets))
        span = {"from": start_day.isoformat() + "T00:00:00Z",
                "to": end_day.isoformat() + "T23:59:59Z"}
        tasks.append(read("trading_schedule", {"exchange": "MOEX", **span}, "Биржевое расписание MOEX",
                          "exchanges", lambda rows: _schedule_rows(rows, start_day, end_day)))
    if "news" in topics:
        tasks.append(read("news", iid | {"limit": 1}, "Публикации T‑Invest", "items",
                          lambda rows: [f"• {r.get('publishedAt') or r.get('date') or ''} {r.get('title') or r.get('headline') or 'Без заголовка'}"
                                        + (f" · {r['url']}" if str(r.get("url") or "").startswith("https://") else "")
                                        for r in rows[:1]]))
    return "\n\n".join(await asyncio.gather(*tasks))

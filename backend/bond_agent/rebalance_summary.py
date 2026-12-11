"""Сводка отправленных заявок: короткие фразы, склонения и числа по-русски."""
from __future__ import annotations

import re
from decimal import Decimal


def money(value: float | Decimal) -> str:
    return f"{value:,.2f}".replace(",", " ").replace(".", ",") + " ₽"


def percent(value: float | Decimal, digits: int = 2) -> str:
    return f"{value:.{digits}f}".replace(".", ",") + "%"


def count(n: int, one: str, few: str, many: str) -> str:
    tail = n % 100
    form = many if 11 <= tail <= 14 else one if n % 10 == 1 else few if 2 <= n % 10 <= 4 else many
    return f"{n} {form}"


def sent_line(sells: int, buys: int, total: int) -> str:
    sent = sells + buys
    if not sent:
        return "Заявки не отправлены."
    head = (f"Отправили {count(sent, 'заявку', 'заявки', 'заявок')}" if sent == total
            else f"Отправили {sent} из {total} {'заявки' if total % 10 == 1 and total % 100 != 11 else 'заявок'}")
    if sells and buys:
        return f"{head}, на продажу {sells} и на покупку {buys}."
    return f"{head} на {'продажу' if sells else 'покупку'}."


def portfolio_lines(before_cash: float | None, cash: float | Decimal, issues: int,
                    before_share: float | None, share: float) -> str:
    money_line = (f"Свободные деньги {money(cash)}" if before_cash is None
                  else f"Свободные деньги были {money(before_cash)}, стали {money(cash)}")
    share_line = (f"Доля крупнейшей компании {percent(share)}" if before_share is None
                  else f"Доля крупнейшей компании была {percent(before_share)}, стала {percent(share)}")
    return f"{money_line}. В портфеле {count(issues, 'выпуск', 'выпуска', 'выпусков')}.\n{share_line}."


NOT_GUARANTEED = "Отправка не гарантирует исполнения. Заявки и сделки — во вкладке «Операции»."
NOT_REFRESHED = "Обновить портфель пока не удалось. Исполнение проверьте во вкладке «Операции»."

_NUMBER = r"(-?[\d ]+\.\d+)"
_SAVED = re.compile(
    r"Сводка (?:продажи|ребалансировки): отправлено (\d+) из (\d+) заявок\.\n"
    r"Продажа — (\d+) заявок; покупка — (\d+)\."
    rf"(?:\n\nСвободные деньги: {_NUMBER} → {_NUMBER} ₽\. В портфеле сейчас (\d+) выпусков\.\n"
    rf"Доля крупнейшей компании: {_NUMBER}% → {_NUMBER}%\.\n"
    r"Отправка заявки не гарантирует исполнения; состояние сделок — в разделе «Заявки»\."
    r"|\nОбновить портфель пока не удалось\. Исполнение проверьте в разделе «Заявки»\.)")


_DECIMAL_POINT = re.compile(r"(?<=\d)\.(?=\d+\s?[₽%])")


def readable(text: str) -> str:
    """Текст, сохранённый прежней версией: сводка — нынешними словами, суммы и проценты — с запятой."""

    m = _SAVED.fullmatch(text)
    if m is None:
        return _DECIMAL_POINT.sub(",", text)
    _, total, sells, buys, before, after, issues, before_share, share = m.groups()
    head = sent_line(int(sells), int(buys), int(total))
    if before is None:
        return f"{head}\n\n{NOT_REFRESHED}"
    before_value, after_value, before_pct, pct = (float(v.replace(" ", "")) for v in (before, after, before_share, share))
    return f"{head}\n\n{portfolio_lines(before_value, after_value, int(issues), before_pct, pct)}\n\n{NOT_GUARANTEED}"


def readable_history(state: dict) -> dict:
    """История чата для клиента: тексты карточек сделок в нынешнем виде. Исходное состояние не меняется."""

    messages = []
    for message in state.get("messages", []):
        plan = message.get("rebalance")
        if plan:
            event = plan["event"]
            message = {**message, "rebalance": {**plan, "event": {**event, "text": readable(event["text"])}}}
        messages.append(message)
    return {**state, "messages": messages}

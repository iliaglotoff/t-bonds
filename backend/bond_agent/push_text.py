"""Текст пуша о событии: что случилось с бумагой клиента и что ему сделать.

Заголовок на экране блокировки — одна строка, длинный обрезается. Поэтому в нём только
компания или бумага. Текст — два-три полных предложения: что произошло цифрами и простыми
словами, без «спреда» и «б.п.», и что клиенту стоит проверить или решить в приложении.
Суть берётся из названия события в ленте, цифры — из его фактов.
Сумм в рублях и номера счёта в пуше нет: он виден на экране блокировки. Пуш о предложении
со сделками остаётся без бумаг и сумм. События из очереди пушей информационные, сделок в них нет.
"""
from __future__ import annotations

import json
import re

from .proposal_push import BODY as PROPOSAL_BODY, KIND as PROPOSAL, TITLE as PROPOSAL_TITLE

GENERIC_TITLE = "Новое событие T-Bonds"
GENERIC_BODY = "Откройте ленту событий."
TEST_TITLE = "Тестовое уведомление T-Bonds"
DETAILS = "Откройте, чтобы посмотреть подробности."
TITLE_LIMIT = 60
# Около четырёх строк на экране блокировки: больше iOS не показывает.
BODY_LIMIT = 150
MONTHS = ("января", "февраля", "марта", "апреля", "мая", "июня",
          "июля", "августа", "сентября", "октября", "ноября", "декабря")


def _clean(value: object, limit: int) -> str:
    """Одна строка без переносов; длинный текст обрезается по слову."""
    text = " ".join(str(value or "").split())
    if len(text) <= limit:
        return text
    cut = text[:limit - 1]
    return (cut[:cut.rfind(" ")] if " " in cut else cut).rstrip(" ,.;:—-") + "…"


def _facts(event: dict) -> dict[str, str]:
    result: dict[str, str] = {}
    for item in event.get("facts") or []:
        if isinstance(item, dict) and item.get("label") and item.get("value"):
            result[str(item["label"])] = str(item["value"])
    return result


def _names(event: dict) -> list[str]:
    return [str(i["name"]) for i in event.get("instruments") or [] if isinstance(i, dict) and i.get("name")]


def _sentence(text: str) -> str:
    text = text.strip()
    return text if not text or text.endswith((".", "…", "?", "!")) else text + "."


def _fit(lead: str, detail: str, action: str) -> str:
    """Что случилось, цифра и что сделать. Если всё не помещается, цифра уступает место действию."""
    full = " ".join(_sentence(p) for p in (lead, detail, action) if p)
    if len(full) <= BODY_LIMIT or not detail:
        return _clean(full, BODY_LIMIT)
    return _clean(" ".join(_sentence(p) for p in (lead, action) if p), BODY_LIMIT)


def _day(text: str) -> str:
    """«12.03.2027» в тексте события → «12 марта»."""
    found = re.search(r"(\d{2})\.(\d{2})\.\d{4}", text)
    if not found or not 1 <= int(found.group(2)) <= 12:
        return ""
    return f"{int(found.group(1))} {MONTHS[int(found.group(2)) - 1]}"


def _points(value: str) -> str:
    """«640 б.п.» → «6,4»: в процентных пунктах, как клиент видит доходность."""
    digits = re.sub(r"[^\d]", "", value.split("б.п.")[0])
    if not digits:
        return ""
    return f"{int(digits) / 100:.2f}".rstrip("0").rstrip(".").replace(".", ",")


def _own(event: dict) -> str:
    """Чем событие касается клиента: его бумага по имени."""
    names = _names(event)
    if len(names) == 1:
        return f"Проверьте свою бумагу {names[0]}"
    return "Проверьте свои бумаги этой компании" if names else "Откройте, чтобы увидеть основания"


def _weekly(event: dict, facts: dict[str, str], gist: str) -> str:
    horizon = facts.get("Горизонт риска")
    points = _points(facts.get("Спред к ОФЗ", ""))
    return _fit("Появился риск снижения рейтинга" + (f" в ближайшие {horizon}" if horizon else ""),
                f"Доходность облигаций на {points} п.п. выше ОФЗ" if points else "", _own(event))


def _radar(event: dict, facts: dict[str, str], gist: str) -> str:
    before, arrow, after = facts.get("Доходность за 4 недели", "").partition("→")
    lead = (f"За 4 недели доходность облигаций выросла с {before.strip()} до {after.strip()}"
            if arrow and before.strip() and after.strip() else "Рынок стал считать компанию более рискованной")
    return _fit(lead, "Рынок стал считать компанию более рискованной" if arrow else "", _own(event))


def _rating(event: dict, facts: dict[str, str], gist: str) -> str:
    floor = facts.get("Минимум в профиле")
    return _fit(f"{gist} ниже минимума {floor} из вашего профиля" if floor else f"{gist} ниже минимума из вашего профиля",
                "", "Решите, держать бумагу или продать")


def _yield(event: dict, facts: dict[str, str], gist: str) -> str:
    return _fit(f"{gist} ниже, чем у ОФЗ с тем же сроком", "", "Посмотрите, стоит ли держать бумагу")


def _offer(event: dict, facts: dict[str, str], gist: str) -> str:
    day = _day(gist)
    if "эмитент вправе" in str(event.get("text") or ""):
        return _fit(f"{day} компания вправе досрочно погасить выпуск" if day else "Компания вправе досрочно погасить выпуск",
                    "Деньги вернутся на счёт", "Подумайте, куда их вложить")
    return _fit(f"Оферта {day}" if day else "Скоро оферта",
                "Бумагу можно сдать по номиналу, после оферты купон могут изменить", "Решите заранее, сдавать ли")


def _maturity(event: dict, facts: dict[str, str], gist: str) -> str:
    day = _day(gist)
    return _fit(f"Погашение {day}" if day else "Скоро погашение", "Деньги придут на счёт",
                "Подумайте заранее, куда их вложить")


def _limit(event: dict, facts: dict[str, str], gist: str) -> str:
    share = gist[:1].lower() + gist[1:]
    if "Лимит в профиле" in facts:
        return _fit(f"Компания занимает {share} при лимите {facts['Лимит в профиле']} в вашем профиле", "",
                    "Посмотрите, сколько стоит продать")
    if "Порог уведомления" in facts:
        return _fit(f"Компания занимает {share}, это выше порога {facts['Порог уведомления']}", "",
                    "Проверьте, не слишком ли много")
    return _fit(f"Компания занимает {share}, это выше лимита", "", "Посмотрите, сколько стоит продать")


BODIES = {
    "issuer_weekly_risk": _weekly, "credit_radar": _radar, "rating": _rating, "yield": _yield,
    "offer": _offer, "maturity": _maturity, "issuer_limit": _limit,
}


def _news(event: dict) -> tuple[str, str]:
    """Новость: в заголовке бумага клиента, которой она касается, в тексте — заголовок статьи и что открыть."""
    facts = _facts(event)
    source = str(event.get("source_title") or facts.get("Источник") or "")
    names = _names(event)
    action = ("Откройте новость и посмотрите реакцию рынка" if "За пять сессий" in facts
              else "Откройте новость в приложении")
    room = BODY_LIMIT - len(action) - 3
    headline = _clean(event.get("title"), room).rstrip(".")
    # Источник называем один раз: в тексте, если заголовок пуша занят бумагой клиента.
    credit = f"Источник {source}" if names and source and source.lower() not in headline.lower() else ""
    body = _fit(headline, credit, action) if headline else _sentence(action)
    return (", ".join(names[:2]) if names else source or GENERIC_TITLE), body


def _fixed(kind: str, event: dict) -> tuple[str, str] | None:
    """События без компании в названии или с суммой в нём: заголовок свой, сумм в пуше нет."""
    title = str(event.get("title") or "")
    text = str(event.get("text") or "")
    if kind == "cash":
        return "Деньги лежат без дохода", _fit("На счёте накопились свободные деньги, их хватает на облигации", "",
                                               "Посмотрите, что подходит под ваш профиль")
    if kind == "gov_share":
        share = title.partition(" — ")[2] or "меньше нужного"
        floor = re.search(r"не меньше ([\d,]+)%", text)
        lead = (f"Сейчас {share}, в вашем профиле не меньше {floor.group(1)}%" if floor
                else f"Сейчас {share}, это меньше, чем в вашем профиле")
        return "Доля ОФЗ ниже профиля", _fit(lead, "", "Посмотрите, сколько докупить")
    if kind == "data_availability":
        return title or GENERIC_TITLE, _fit("Брокер не отдал свежие данные по счёту", "",
                                            "Откройте приложение и проверьте подключение")
    if kind == "deadline":
        day = _day(title)
        if title.startswith("Напоминание"):
            return (f"Напоминание на {day}" if day else title), _clean(text or DETAILS, BODY_LIMIT)
        if "не хватает" in text:
            body = _fit("К этой дате на счёте не хватает денег", "", "Решите, какие бумаги продать")
        else:
            body = "К этой дате денег на счёте хватает."
        return (f"Срок поручения {day}" if day else "Срок поручения"), body
    return None


def alert(kind: str, payload: str | None) -> tuple[str, str]:
    """Заголовок и текст пуша по виду события и его сохранённому содержимому."""
    if kind == "monitor_test":
        return TEST_TITLE, GENERIC_BODY
    if kind == PROPOSAL:
        return PROPOSAL_TITLE, PROPOSAL_BODY
    try:
        event = json.loads(payload or "")
    except ValueError:
        return GENERIC_TITLE, GENERIC_BODY
    if not isinstance(event, dict):
        return GENERIC_TITLE, GENERIC_BODY
    if kind == "issuer_news":
        title, body = _news(event)
        return _clean(title, TITLE_LIMIT), body
    fixed = _fixed(kind, event)
    if fixed:
        return _clean(fixed[0], TITLE_LIMIT), fixed[1]
    title = _clean(event.get("title"), 110)
    if not title or "₽" in title:
        return GENERIC_TITLE, GENERIC_BODY
    # «Селигдар — риск снижения рейтинга»: слева компания, справа суть. Суть уходит в текст.
    name, dash, gist = title.partition(" — ")
    if not (dash and name and gist):
        return _clean(title, TITLE_LIMIT), DETAILS
    gist = gist[:1].upper() + gist[1:]
    builder = BODIES.get(kind)
    body = builder(event, _facts(event), gist) if builder else _fit(gist, "", DETAILS)
    return _clean(name, TITLE_LIMIT), (DETAILS if not body or "₽" in body else body)

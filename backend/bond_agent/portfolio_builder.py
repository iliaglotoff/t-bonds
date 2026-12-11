"""Детерминированная сборка портфеля облигаций под условия клиента.

Модель только извлекает условия из фразы клиента (отрасль, рейтинг, цель).
Всё остальное делает код: каталог T-Invest, рыночные цены и доходности,
официальные рейтинги из репозитория Банка России, раскладка свободных рублей
по выпускам и количество бумаг. Результат — корзина заявок, которая уходит
на биржу только после подтверждения клиента.
"""

from __future__ import annotations

import asyncio
import json
import math
import re
import time
import uuid
from calendar import monthrange
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, ROUND_DOWN
from typing import Any, Callable

import httpx

from .basket import Basket, BasketLeg
from .concurrency import market_batches, bounded_map
from .config import Settings
from .declaration import InvestmentDeclaration
from .bond_research import (RATING_ORDER, MAX_SANE_YIELD, _rating_grade, _rating_score, sane_yield, a_band_priority,
                            band_premium_pp, band_priority, profile_band, spread_cap_pp)
from .knowledge_tools import KnowledgeTools
from .mcp_gateway import TInvestMCPGateway
from .portfolio_allocation import PurchaseLot, allocate_profile_lots, government_target
from . import yield_target
from .sandbox_accounts import money_to_rubles

EventSink = Callable[[dict[str, Any]], None]

# В T-Invest API у облигаций нет поля отрасли, поэтому эмитентов отрасли
# узнаём по названию выпуска. Модель может дополнить список своими словами.
SECTOR_ISSUERS: dict[str, tuple[str, tuple[str, ...]]] = {
    "pharma": ("Фармацевтика", (
        "фарм", "промомед", "генериум", "биокад", "протек", "катрен", "ригла", "эркафарм",
        "36,6", "озон фарм", "фармстандарт", "герофарм", "петровакс", "materia medica",
    )),
    "healthcare": ("Медицина", (
        "медскан", "медси", "мать и дитя", "инвитро", "европейский медицинский", "клиника",
        "медицин", "здоров",
    )),
    "oil_gas": ("Нефть и газ", ("газпром", "роснефть", "лукойл", "новатэк", "татнефт", "нефт", "газ")),
    "banks": ("Банки", ("банк", "сбер", "втб", "альфа", "совкомбанк", "мкб", "росбанк")),
    "development": ("Девелопмент", (
        "самолет", "пик ", "эталон", "брусника", "инград", "глоракс", "апри", "девелоп", "строй",
    )),
    "metals": ("Металлургия", ("металл", "нлмк", "северсталь", "ммк", "норникель", "полюс", "алроса", "сталь")),
    "telecom": ("Телеком и IT", ("мтс", "ростелеком", "мегафон", "селектел", "софтлайн", "ит ", "телеком")),
    "retail": ("Ритейл", ("x5", "магнит", "лента", "м.видео", "озон", "вайлдберриз", "детский мир")),
    "leasing": ("Лизинг", ("лизинг",)),
    "energy": ("Энергетика", ("энерго", "русгидро", "россети", "интер рао", "мосэнерго")),
    "agro": ("АПК", ("агро", "черкизово", "русагро", "эконива", "молочн", "птицефабрик")),
    "chemicals": ("Химия", ("фосагро", "акрон", "сибур", "азот", "удобрен", "химпром", "полипласт")),
    "transport": ("Транспорт", ("ржд", "аэрофлот", "трансконтейнер", "новотранс", "делопортс", "пгк ", "автодор")),
}

# Отрасль по эмитенту: компании из каталога T-Invest, чьё название не выдаёт отрасль
# (А101 — застройщик, ГТЛК — лизинг). Проверяется раньше слов из SECTOR_ISSUERS.
ISSUER_SECTORS: dict[str, tuple[str, ...]] = {
    "banks": ("альфа-банк", "авто финанс банк", "банк втб", "банк гпб", "банк псб", "промсвязьбанк", "сбербанк",
              "совкомбанк ", "россельхозбанк", "росэксимбанк", "первоуральскбанк"),
    "leasing": ("гтлк", "европлан", "транспортная лк", "аренза", "лк адванстрак", "лк роделен", "лкпрогр",
                "универсальная лизинговая", "совкомбанк лизинг", "втб лизинг", "псб лизинг", "контрол лизинг"),
    "development": ("а101", "апри", "брусника", "гк самолет", "глоракс", "группа лср", "пик-корпорация",
                    "страна девелопмент", "сэтл групп", "эталон-финанс", "легенда", "джи-групп"),
    "metals": ("алроса", "гмк норникель", "евразхолдинг", "металлоинвест", "полюс", "северсталь", "селигдар", "тмк",
               "уральская сталь", "уралкуз", "уральская кузница", "кокс"),
    "chemicals": ("акрон", "фосагро", "сибур", "казаньоргсинтез", "нижнекамскнефтехим", "татнефтехим", "гк азот",
                  "русбонд удобрения", "полипласт", "миррико", "пэт пласт", "сибсульфур", "химмед", "сибнефтехимтрейд"),
    "oil_gas": ("газпром нефть", "газпром капитал", "пао нк роснефть", "роснефть", "славнефть", "оил ресурс",
                "нафтатранс", "аэрофьюэлз"),
    "agro": ("агро-фрегат", "агротек", "агрофирма рубеж", "агроклуб", "группа черкизово", "группа продовольствие",
             "михайловский молочный", "пушкинское пз", "село зелёное", "село зеленое", "сибирский кхп", "эконива",
             "урожай"),
    "transport": ("аэрофлот", "делопортс", "пгк", "ржд", "трансконтейнер", "хк новотранс", "восточная стивидорная",
                  "отэко", "фпк", "сдэк", "почта россии", "автодор", "альфа дон транс", "сибавтотранс",
                  "новосибирскавтодор", "каршеринг руссия", "вуш"),
    "telecom": ("мтс", "мегафон", "вымпелком", "ростелеком", "эр-телеком", "плаза-телеком", "селектел", "софтлайн",
                "группа позитив", "ред софт", "р-вижн", "мэйл.ру", "яндекс", "облачные технологии", "фабрика по",
                "айдеко", "унител"),
    "retail": ("магнит", "о'кей", "лента", "м.видео", "всеинструменты", "аптечная сеть", "хэндерсон", "самокат",
               "рольф", "рестор", "росинтер"),
    "energy": ("мособлэнерго", "россети", "русгидро", "фск", "тгк-14", "эн+ гидро", "лоэск", "атомэнергопром"),
    "pharma": ("биннофарм", "биовитрум", "артген", "гельтек-медика", "эфферон"),
    "healthcare": ("медси", "медскан"),
}

# Названия отраслей из анкеты и чата → ключ SECTOR_ISSUERS.
SECTOR_ALIASES: dict[str, str] = {
    "банки": "banks", "банк": "banks", "лизинг": "leasing", "девелопмент": "development", "застройщики": "development",
    "строительство": "development", "металлургия": "metals", "добыча": "metals", "химия": "chemicals",
    "нефтегаз": "oil_gas", "нефть и газ": "oil_gas", "нефть": "oil_gas", "апк": "agro", "агро": "agro",
    "сельское хозяйство": "agro", "транспорт": "transport", "логистика": "transport", "связь": "telecom",
    "телеком": "telecom", "it": "telecom", "ит": "telecom", "телеком и it": "telecom", "ритейл": "retail",
    "торговля": "retail", "энергетика": "energy", "фармацевтика": "pharma", "медицина": "healthcare",
}


def _fold(text: str) -> str:
    return text.casefold().replace("ё", "е")


def sector_key(term: str) -> str | None:
    """Ключ отрасли по её названию из анкеты, чата или ключу; None — отрасль неизвестна."""

    t = _fold(term).strip()
    if not t:
        return None
    if t in SECTOR_ISSUERS:
        return t
    if t in SECTOR_ALIASES:
        return SECTOR_ALIASES[t]
    for key, (label, _words) in SECTOR_ISSUERS.items():
        if t == _fold(label) or t[:5] in _fold(label):
            return key
    return None


def bond_sector(name: str) -> str | None:
    """Отрасль выпуска по эмитенту, затем по словам в названии; None — отрасль не определена."""

    lower = f" {_fold(name)} "
    stripped = lower.strip()
    for key, prefixes in ISSUER_SECTORS.items():
        if any(stripped.startswith(_fold(p)) for p in prefixes):
            return key
    for key in ("leasing", "banks", "chemicals", "development", "oil_gas", "metals", "agro", "transport", "telecom",
                "retail", "energy", "pharma", "healthcare"):
        if any(_fold(w) in lower for w in SECTOR_ISSUERS[key][1]):
            return key
    return None

CASH_RESERVE = Decimal("0.015")  # запас на комиссию и движение цены
MIN_DAYS_TO_MATURITY = 180
MAX_RATING_LOOKUPS = 16

BUILD_PORTFOLIO_TOOL: dict[str, Any] = {
    "type": "function",
    "function": {
        "name": "build_sandbox_portfolio",
        "description": (
            "Собрать портфель облигаций на свободные рубли выбранного счёта. "
            "Передай только условия клиента: отрасль, рейтинг, цель, долю баланса. "
            "Цены, доходности, рейтинги и количество бумаг посчитает код."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "sector": {
                    "type": "string",
                    "enum": [*SECTOR_ISSUERS.keys(), "any"],
                    "description": "Отрасль эмитентов; any — без ограничения отрасли.",
                },
                "issuer_keywords": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Дополнительные названия эмитентов этой отрасли в нижнем регистре.",
                },
                "rating_min": {
                    "type": "string",
                    "description": "Нижняя граница рейтинга по национальной шкале: AAA, AA+, ..., BBB-, BB+ и т.д. «Трипл би» — BBB-.",
                },
                "rating_max": {
                    "type": "string",
                    "description": "Верхняя граница рейтинга. Для «трипл би» — BBB+. Пусто — без верхней границы.",
                },
                "objective": {
                    "type": "string",
                    "enum": ["max_yield", "reliability", "balanced"],
                },
                "budget_share": {
                    "type": "number",
                    "description": "Доля свободных рублей, от 0.05 до 1. «На весь баланс» — 1.",
                },
                "max_issues": {"type": "integer", "description": "Сколько выпусков в портфеле, 2–8."},
                "override_issuer_limit": {
                    "type": "boolean",
                    "description": "true только если клиент прямо разрешил превысить лимит на одного эмитента из своих правил.",
                },
                "max_years": {"type": "number", "description": "Максимальный срок до погашения в годах. Только если клиент прямо назвал срок, иначе не передавай."},
            },
            "required": ["sector", "objective"],
        },
    },
}

PORTFOLIO_INTENT = re.compile(
    r"(сформир|собер|собрать|состав(?:ь|ьте|ить)|сделай|построй|подбер|подобрать|набер|купи)\w*[^.?!]{0,40}портфел"
    r"|портфел\w*[^.?!]{0,40}(сформир|собер|собрать|состав(?:ь|ьте|ить)|построй)"
    r"|на (весь|всю|все) (баланс|сумм|деньг|счёт|счет)"
    r"|^\s*(да|давай|ок|хорошо|согласен)[,!. ]+(собер|собир|формир|сформир)"
    r"|(build|make|create|assemble)\b[^.?!]{0,40}portfolio",
    re.IGNORECASE,
)


def is_portfolio_request(text: str) -> bool:
    return bool(PORTFOLIO_INTENT.search(text or ""))


def fallback_criteria(text: str) -> dict[str, Any]:
    """Разбор условий без модели — на случай, если модель не ответила."""

    lower = text.lower()
    sector = "any"
    for key, (_, words) in SECTOR_ISSUERS.items():
        if any(word.strip() in lower for word in words if len(word.strip()) >= 4):
            sector = key
            break
    if sector == "any" and "pharma" in lower:
        sector = "pharma"
    criteria: dict[str, Any] = {"sector": sector, "objective": "max_yield" if ("доход" in lower or "yield" in lower) else "balanced"}
    if re.search(r"трипл\s*б|ббб|\bbbb\b|triple\s*b", lower):
        criteria |= {"rating_min": "BBB-", "rating_max": "BBB+"}
    else:
        match = re.search(r"(?:от|не ниже)\s*([abcа-в]{1,3}[+-]?)", lower)
        if match:
            criteria["rating_min"] = match.group(1).upper().replace("А", "A").replace("В", "B")
    if re.search(r"(весь|всю|все) (баланс|сумм|деньг)", lower):
        criteria["budget_share"] = 1.0
    if re.search(r"без лимит|лимит\w* не|разреша\w* (концентр|весь)|не соблюда", lower):
        criteria["override_issuer_limit"] = True
    return criteria


def _norm_grade(value: str | None) -> str:
    if not value:
        return ""
    value = value.strip().upper().replace("А", "A").replace("В", "B").replace("С", "C")
    return _rating_grade(value)


def _band_text(rmin: str, rmax: str) -> str:
    if rmin and rmax and rmin.rstrip("+-") == rmax.rstrip("+-"):
        return f"рейтинг {rmin.rstrip('+-')}"
    if rmin and rmax:
        return f"рейтинг {rmin}…{rmax}"
    if rmin:
        return f"рейтинг от {rmin}"
    if rmax:
        return f"рейтинг до {rmax}"
    return "любой рейтинг"


def _series(name: str) -> str:
    match = re.search(r"(\d{3})\s*[PРpр]\s*-?\s*(\d{1,2})", name)
    return f"{match.group(1)}P-{int(match.group(2)):02d}" if match else ""


def _issuer(name: str) -> str:
    # В названиях T‑Invest «БО» бывает с латинской «O»: без этого два выпуска одной компании
    # считались разными эмитентами и обходили лимит на компанию.
    # Серии бывают особого вида: «П02-БО-01», «GOLD01», «ЗО28-1-Р», «Б-1-359», «Б2Р30», «ГО2022» —
    # и слитно с названием: «Аэрофьюэлз002Р-06», «АЛИУМ01Р1». Иначе выпуски одной компании — разные эмитенты.
    head = re.split(r"\s+(?:\d{3}\s*[PРpр]|[БB][ОO]|ПБО|\d|(?:GOLD|SILV)\d|П\d{2}-|ЗО\d|Б-\d|Б\d[РP]|ГО\d)",
                    name.strip(), maxsplit=1)[0].strip()
    head = re.sub(r"(?<=[A-Za-zА-Яа-яЁё]{2})-?\d{1,3}\s*[PРpр]\s*-?\s*\d+\S*$", "", head)
    return re.sub(r"(?<=[A-Za-zА-Яа-яЁё])-0\d$", "", head).strip()  # «ВЕРАТЕК-01», но не «ТГК-14»


NO_SELLERS = ("Сейчас подходящие облигации купить нельзя: в биржевом стакане нет продавцов по ценам подборки. "
              "Корзина не подготовлена — повторите подбор позже.")
MARKET_HOURS_NOTE = "Биржевые торги облигациями идут по будням с 10:00 до 18:40 МСК; ОФЗ можно купить и вечером у брокера."


async def closed_for_trading(gateway: TInvestMCPGateway, ids: list[str], *, checked: set[str] | None = None) -> set[str]:
    """Выпуски, по которым прямо сейчас нельзя выставить рыночную заявку (вне торговых часов, торги приостановлены).

    Если T‑Invest не ответил, ничего не отсекаем: заявку проверит сама биржа.
    """

    closed: set[str] = set()
    for start in range(0, len(ids), 40):
        try:
            data = _decode(await gateway.call("invest_get_trading_statuses", {"instrumentId": ids[start:start + 40]}))
        except Exception:  # noqa: BLE001
            continue
        for row in data.get("tradingStatuses") or []:
            if checked is not None and isinstance(row, dict) and isinstance(row.get("marketOrderAvailableFlag"), bool):
                checked.add(f"{row.get('ticker')}_{row.get('classCode')}")
            if isinstance(row, dict) and row.get("marketOrderAvailableFlag") is False:
                closed.add(f"{row.get('ticker')}_{row.get('classCode')}")
    return closed


def _decode(raw: str) -> dict[str, Any]:
    try:
        payload = json.loads(raw)
    except (TypeError, json.JSONDecodeError):
        return {}
    if isinstance(payload, dict) and isinstance(payload.get("structuredContent"), dict):
        return payload["structuredContent"]
    for item in payload.get("content", []) if isinstance(payload, dict) else []:
        if isinstance(item, dict) and item.get("type") == "text":
            try:
                data = json.loads(item.get("text", ""))
            except json.JSONDecodeError:
                continue
            if isinstance(data, dict):
                return data
    return payload if isinstance(payload, dict) else {}


def _money(value: Any) -> Decimal:
    """Деньги из MCP: {"value": "36.58"} или {"units": "36", "nano": 580000000}."""

    if not isinstance(value, dict):
        return Decimal("0")
    if value.get("value") not in (None, ""):
        try:
            return Decimal(str(value["value"]))
        except Exception:  # noqa: BLE001
            return Decimal("0")
    return money_to_rubles(value)


def _float(value: Any) -> float | None:
    try:
        number = float(str(value).replace(",", "."))
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _emit(sink: EventSink | None, eid: str, tool: str, label: str, status: str, detail: str,
          preview: str | None = None) -> None:
    if sink:
        sink({"id": eid, "tool": tool, "label": label, "status": status, "detail": detail,
              "preview": preview, "url": None})


def required_mcp_list(raw: str, field: str) -> list:
    """Distinguish a verified empty list from a broker error or incomplete read."""
    from .trading import _decode_mcp_result, mcp_data

    payload = mcp_data(_decode_mcp_result(raw, "Чтение данных счёта"))
    rows = payload.get(field)
    if not isinstance(rows, list):
        raise ValueError("T-Invest вернул неполные данные счёта.")
    return rows


async def free_rubles(gateway: TInvestMCPGateway) -> Decimal:
    raw = await gateway.call("invest_get_positions", {})
    for money in required_mcp_list(raw, "money"):
        if isinstance(money, dict) and str(money.get("currency", "")).lower() in {"rub", "rur"}:
            return _money(money)
    return Decimal("0")


def _pick_rating(matches: list[dict[str, Any]], bond_name: str) -> dict[str, Any] | None:
    """Рейтинг выпуска, если он есть, иначе эмитента. Из нескольких агентств берём худший."""

    rated = [m for m in matches if isinstance(m, dict) and _rating_score(str(m.get("rating", ""))) > -100]
    if not rated:
        return None
    series = _series(bond_name)
    by_series = [m for m in rated if series and series in _series(str(m.get("object_name", "")))]
    issuer_level = [m for m in rated if not _series(str(m.get("object_name", "")))]
    pool = by_series or issuer_level or rated
    return min(pool, key=lambda m: _rating_score(str(m.get("rating", ""))))


CORE_RATING_LOOKUPS = 28  # ядру нужно больше проверенных компаний, чем подбору «самых доходных»
GOV_ISSUES = 4            # столько выпусков ОФЗ в ядре: разные сроки погашения
GOV_CORE = 2              # столько выпусков ОФЗ берём в ядро всегда
CORE_RATING_LOOKUPS_MAX = 112  # потолок проверок рейтинга для ядра: четыре пачки по CORE_RATING_LOOKUPS
MAX_CORE_ISSUES = 22      # без ОФЗ и с лимитом 5% на компанию: двадцать компаний и две про запас


def _is_gov(row: dict[str, Any]) -> bool:
    return str(row.get("name", "")).lower().startswith("офз") or str(row.get("ticker", "")).upper().startswith("SU")


MAX_ISSUES = 12  # столько выпусков хватает на правило «не больше 10% на компанию» с запасом
# Столько компаний по порядку покупки пробует бегунок доходности: столько же потом идёт на проверку стакана.
TRIAL_COMPANIES = max(32, MAX_CORE_ISSUES * 2)

# Рейтинги компаний — публичные данные, общие для всех клиентов. Источник и так хранит ответ 15 минут,
# но каждое чтение из него стоит обращения к диску: сто с лишним компаний агрессивного профиля давали
# 7 секунд на каждое движение бегунка срока. Память процесса отвечает сразу; пустой ответ живёт недолго,
# ошибка не запоминается вовсе.
RATING_MEMO_TTL = 600.0
RATING_MEMO_EMPTY_TTL = 120.0
_rating_memo: dict[str, tuple[float, list[dict[str, Any]]]] = {}


# Выбор клиента в конструкторе портфеля: на столько процентных пунктов сдвигается целевая доля ОФЗ.
# Сдвиг остаётся в границах доли ОФЗ из профиля.
YIELD_PRIORITY_GOV_SHIFT = {"reliable": Decimal(20), "yield": Decimal(-20)}


def setup_criteria(declaration: InvestmentDeclaration, cash: Decimal, amount_rub: float | None = None,
                   term_months: int | None = None, yield_priority: str | None = None,
                   target_yield_pct: float | None = None) -> dict[str, Any]:
    """Условия сборки из правил клиента — для портфеля после настройки, без участия модели.

    term_months, target_yield_pct и yield_priority — выбор клиента в конструкторе на экране сборки.
    Срок только сужает горизонт профиля. Целевая доходность и приоритет меняют долю ОФЗ и порядок
    компаний, не выходя за рамку профиля; если заданы оба, действует целевая доходность.
    """

    amount = Decimal(str(amount_rub or declaration.amount_rub))
    share = float(min(Decimal(1), amount / cash)) if cash > 0 else 1.0
    criteria: dict[str, Any] = {"sector": "any", "objective": "balanced", "budget_share": share, "core": True,
                                "max_issues": max(int(declaration.min_issues), 4)}
    if term_months and term_months < declaration.horizon_months:
        criteria["term_months"] = int(term_months)
        criteria["max_years"] = term_months / 12
    if target_yield_pct is not None:
        criteria["target_yield_pct"] = float(target_yield_pct)
    elif yield_priority in YIELD_PRIORITY_GOV_SHIFT:
        criteria["yield_priority"] = yield_priority
    return criteria


def _term_text(years: float) -> str:
    """«1 года», «2 лет», «18 месяцев» — срок в родительном падеже после «до»."""

    months = round(years * 12)
    if months % 12:
        return _plural(months, ("месяца", "месяцев", "месяцев"))
    return _plural(months // 12, ("года", "лет", "лет"))


async def build_portfolio(
    *,
    gateway: TInvestMCPGateway,
    knowledge: KnowledgeTools,
    account_id: str,
    criteria: dict[str, Any],
    event_sink: EventSink | None,
    declaration: InvestmentDeclaration | None = None,
    allow_closed: bool = False,
    held_by_issuer: dict[str, Decimal] | None = None,
    account_total: Decimal | None = None,
    held_issues: set[str] | None = None,
    purchase_settings: Settings | None = None,
    cover_gov_shortfall: bool = False,
    book_settings: Settings | None = None,
    yield_range: dict[str, float] | None = None,
    free_cash: Decimal | None = None,
    closed_legs: set[str] | None = None,
) -> tuple[str, Basket | None, dict[str, Any] | None, str | None]:
    """Текст ответа, корзина заявок (или None), таблица для чата и подсказка следующего шага.

    Правила клиента из декларации применяются, если клиент прямо не сказал иначе:
    минимальный рейтинг, горизонт, исключённые отрасли, лимит на эмитента,
    доступ к выпускам для квалифицированных инвесторов.

    held_by_issuer и account_total — докупка к уже собранному портфелю: лимит на компанию считается
    от стоимости всего счёта и с учётом бумаг, которые на нём уже есть (ключ — эмитент в нижнем
    регистре, как его даёт _issuer). Без них лимит считается от суммы покупки, как раньше.

    held_issues — выпуски, которые уже есть на счёте (ISIN или название). Минимум выпусков из профиля
    относится ко всему портфелю, поэтому при докупке они в него входят: предупреждение и сумма
    пополнения считаются только по тому, чего не хватает с учётом счёта.

    yield_range — словарь, в который сборка по подтверждённому профилю кладёт диапазон доходности для
    бегунка конструктора (min, max, profile) и сразу возвращается: корзина при этом не готовится.
    Туда же идёт то, что ограничивает максимум: сколько подходящих компаний (companies), сколько из них
    не проходит по лимиту на одну компанию (blocked) и сам лимит в рублях (cap_rub).
    """

    sector = str(criteria.get("sector") or "any")
    sector_label, words = SECTOR_ISSUERS.get(sector, ("Все отрасли", ()))
    words = tuple(dict.fromkeys([*words, *[str(w).lower() for w in criteria.get("issuer_keywords") or [] if str(w).strip()]]))
    rating_min = _norm_grade(criteria.get("rating_min"))
    rating_max = _norm_grade(criteria.get("rating_max"))
    objective = str(criteria.get("objective") or "max_yield")
    share = Decimal(str(min(1.0, max(0.0, float(criteria.get("budget_share") if criteria.get("budget_share") is not None else 1.0)))))
    max_issues = int(min(MAX_ISSUES, max(2, int(criteria.get("max_issues") or 4))))
    max_years = _float(criteria.get("max_years"))
    override_limit = bool(criteria.get("override_issuer_limit"))
    # core — портфель после настройки: ядро из ОФЗ и надёжных компаний, без погони за самой высокой доходностью.
    strict_profile = purchase_settings is not None and declaration is not None
    core = strict_profile or bool(criteria.get("core"))
    profile_allocation = bool(core and declaration and declaration.confirmed and not cover_gov_shortfall)
    kind = criteria.get("kind")
    # Приоритет из конструктора действует только при сборке по подтверждённому профилю.
    priority = str(criteria.get("yield_priority") or "") if profile_allocation else ""
    if strict_profile:
        override_limit = False
        if not declaration.confirmed:
            return ("Подтвердите инвестиционный профиль перед сборкой покупки.", None, None, None)
    rules: list[str] = []
    excluded_keys: set[str] = set()
    excluded_terms: list[str] = []
    # Доля ОФЗ из профиля: нижняя и верхняя граница от фактической суммы корзины.
    gov_min = 0.0
    gov_max = 100.0
    qualified = False
    issuer_cap_pct = 100.0
    min_issues = 1
    if declaration is None and not rating_min and not rating_max:
        rating_min = "A-"  # без правил и без названного рейтинга не берём бумаги ниже инвестиционного качества
    if declaration is not None:
        floor = _norm_grade(declaration.min_rating)
        if strict_profile and floor not in RATING_ORDER:
            return ("Уточните минимальный рейтинг в инвестиционном профиле. Корзина не подготовлена.", None, None, None)
        if floor and (not rating_min or (strict_profile and RATING_ORDER.get(rating_min, -100) < RATING_ORDER.get(floor, -100))):
            rating_min = floor
            rules.append(f"рейтинг от {floor}")
        elif rating_min and floor and RATING_ORDER.get(rating_min, -100) < RATING_ORDER.get(floor, -100):
            rules.append(f"вы просите рейтинг ниже порога из вашего профиля ({floor})")
        if declaration.horizon_months and (not max_years or (strict_profile and max_years > declaration.horizon_months / 12)):
            max_years = declaration.horizon_months / 12
            rules.append(f"горизонт {declaration.horizon_months} мес.")
        for excluded in declaration.excluded_sectors:
            key = sector_key(excluded)
            if key is None:
                # Неизвестная отрасль: исключаем хотя бы выпуски, в названии которых она есть.
                excluded_terms.append(_fold(excluded).strip())
                rules.append(f"без «{excluded}»")
            elif strict_profile or key != sector:
                excluded_keys.add(key)
                rules.append(f"без отрасли «{SECTOR_ISSUERS[key][0]}»")
        gov_max = float(declaration.max_gov_share_pct)
        gov_min = min(float(declaration.min_gov_share_pct), gov_max)
        if gov_max <= 0:
            rules.append("без ОФЗ")
        elif gov_max < 100:
            rules.append(f"ОФЗ до {gov_max:g}%")
        if gov_min > 0:
            rules.append(f"ОФЗ от {gov_min:g}%")
        qualified = bool(declaration.qualified_investor)
        if not override_limit:
            issuer_cap_pct = float(declaration.max_issuer_share_pct)
            rules.append(f"не больше {issuer_cap_pct:g}% на эмитента")
        min_issues = int(declaration.min_issues)
        max_issues = max(max_issues, min(MAX_ISSUES, min_issues))
    allocation_target: Decimal | None = None
    if profile_allocation:
        if kind == "corporate" and gov_min > 0:
            return (f"Вы попросили обойтись без ОФЗ, а подтверждённый профиль требует от {gov_min:g}% ОФЗ. "
                    "Измените долю ОФЗ в профиле или соберите портфель с ОФЗ.", None, None, None)
        if kind == "ofz" and gov_max < 100:
            return (f"В профиле разрешено до {gov_max:g}% ОФЗ. Для корзины только из ОФЗ измените это ограничение.",
                    None, None, None)
        if kind == "corporate":
            gov_max = 0.0
        allocation_target = Decimal(100) if kind == "ofz" else government_target(
            declaration.profile_type, _norm_grade(declaration.min_rating), Decimal(str(gov_min)), Decimal(str(gov_max))
        )
        if kind != "ofz" and priority in YIELD_PRIORITY_GOV_SHIFT:
            allocation_target = min(Decimal(str(gov_max)), max(Decimal(str(gov_min)), Decimal(0),
                                                               allocation_target + YIELD_PRIORITY_GOV_SHIFT[priority]))
    # Бегунок доходности: доля ОФЗ и порядок компаний подбираются под цель клиента уже по найденным бумагам.
    target_yield = _float(criteria.get("target_yield_pct"))
    flexible = bool(profile_allocation and kind is None and allocation_target is not None and allocation_target < 100
                    and (target_yield is not None or yield_range is not None))
    if flexible and target_yield is not None:
        priority = ""
    profile_share = float(allocation_target) if allocation_target is not None else 0.0
    understood = [sector_label, _band_text(rating_min, rating_max),
                  {"max_yield": "максимальная доходность", "reliability": "надёжность", "balanced": "баланс"}.get(objective, objective),
                  f"{int(share * 100)}% свободных денег", f"до {max_issues} выпусков"]
    if max_years:
        understood.append(f"погашение до {_term_text(max_years)}")
    if rules:
        understood.append("профиль: " + ", ".join(dict.fromkeys(rules)))
    _emit(event_sink, f"pf-criteria-{uuid.uuid4().hex}", "build_sandbox_portfolio", "Условия клиента", "done",
          " · ".join(understood))

    # 1. Свободные рубли
    eid = f"pf-cash-{uuid.uuid4().hex}"
    _emit(event_sink, eid, "invest_get_positions", "Свободные деньги на счёте", "running", "Счёт")
    cash = free_cash if free_cash is not None else await free_rubles(gateway)
    _emit(event_sink, eid, "invest_get_positions", "Свободные деньги на счёте", "done", f"{cash:,.2f} ₽".replace(",", " "))
    budget = (cash * share * (1 - CASH_RESERVE)).quantize(Decimal("0.01"))
    if criteria.get("budget_rub") is not None:
        requested = Decimal(str(criteria["budget_rub"]))
        if not requested.is_finite() or not 0 < requested <= Decimal("1000000000"):
            return ("Укажите положительную сумму покупки до 1 000 000 000 ₽.", None, None, None)
        if requested > cash * Decimal("1.01"):
            # Сумма больше свободных денег: не собираем молча на меньшую, а говорим, сколько есть.
            rules = " Правила профиля не отключаю." if criteria.get("rules_note") else ""
            if cash < 1000:
                return (f"На счёте свободно {_rub(cash)} — на {_rub(requested)} не хватит. Пополните счёт и повторите.{rules}",
                        None, None, None)
            step = f"Собери портфель на {_rub(cash)}"
            return (f"На счёте свободно {_rub(cash)} — на {_rub(requested)} не хватит. "
                    f"Могу собрать портфель на свободные деньги: нажмите «{step}».{rules}", None, None, step)
        budget = min(requested, cash * (1 - CASH_RESERVE)).quantize(Decimal("0.01"), rounding=ROUND_DOWN)
    if budget <= 0 and flexible and yield_range is not None:
        budget = Decimal("100000")  # диапазон бегунка от суммы не зависит: считаем его и для пустого счёта
    if budget <= 0:
        return ("На счёте нет свободных рублей для покупки. Пополните счёт и повторите.", None, None, None)
    issuer_cap = (budget * Decimal(str(issuer_cap_pct)) / 100).quantize(Decimal("0.01"))
    topup = held_by_issuer is not None and account_total is not None and account_total > 0 and issuer_cap_pct < 100

    def cap_for(issuer: str) -> Decimal:
        # Лимит «на одну компанию» не относится к государственным бумагам.
        if core and issuer == "ОФЗ":
            return budget
        if topup:
            room = account_total * Decimal(str(issuer_cap_pct)) / 100 - held_by_issuer.get(issuer.lower(), Decimal(0))
            room = min(budget, max(Decimal(0), room))
            return room.quantize(Decimal("0.01"), rounding=ROUND_DOWN) if strict_profile else room.quantize(Decimal("0.01"))
        return issuer_cap

    def unit_price(r: dict[str, Any]) -> Decimal:
        nominal = _money(r.get("nominal")) or Decimal("1000")
        return ((Decimal(str(r["m"]["price"])) / 100) * nominal + _money(r.get("aciValue"))) * int(r.get("lot") or 1)

    # Стакан: в корзину идут только выпуски, которые можно купить прямо сейчас, по цене продавцов.
    # check — биржа открыта хотя бы по части выпусков; когда закрыта вся, это предварительная подборка.
    book: dict[str, Any] = {"check": False, "closed": set(), "dropped": 0, "offers": {}, "caps": {}}
    BOOK_FAILED = object()

    def row_id(row: dict[str, Any]) -> str:
        return f"{row['ticker']}_{row['classCode']}"

    status_checked: set[str] = set()

    async def open_books(rows: list[dict[str, Any]]) -> None:
        ids = [f"{row['ticker']}_{row['classCode']}" for row in rows]
        book["closed"] = await closed_for_trading(gateway, ids, checked=status_checked)
        book["check"] = bool(ids) and len(book["closed"]) < len(ids)

    async def check_offer(settings: Settings, row: dict[str, Any]):
        if not book["check"]:
            return None
        instrument_id = f"{row['ticker']}_{row['classCode']}"
        if instrument_id in book["closed"]:
            return BOOK_FAILED
        from . import order_book
        try:
            return await asyncio.wait_for(order_book.buyable(settings, instrument_id, Decimal(str(row["m"]["price"]))), 8) or BOOK_FAILED
        except (OSError, RuntimeError, ValueError, PermissionError, asyncio.TimeoutError, httpx.HTTPError):
            return BOOK_FAILED

    def at_offer(row: dict[str, Any], offer: Any) -> dict[str, Any] | None:
        """Выпуск по цене продавцов; None — купить его сейчас нельзя."""
        if not book["check"]:
            return row
        if offer is None or offer is BOOK_FAILED:
            book["dropped"] += 1
            return None
        from .order_book import priced_at_offer
        book["offers"][row_id(row)] = (row, offer)
        return {**priced_at_offer(row, offer, date.today()), "max_lots": offer.lots}

    def at_depth(row: dict[str, Any], prices: dict[str, Decimal]) -> dict[str, Any]:
        """Выпуск по цене, под которую в стакане есть нужный объём; лотов — не больше выставленных по ней."""
        known = book["offers"].get(row_id(row))
        if known is None:
            return row
        from .order_book import priced_at_offer
        source, offer = known
        price = prices.get(row_id(row), offer.price_pct)
        lots = min(offer.lots_at(price), book["caps"].get(row_id(row), offer.lots))
        return {**row, "m": priced_at_offer(source, offer, date.today(), price)["m"], "max_lots": lots}

    # 2. Каталог T-Invest целиком и отбор по отрасли и параметрам выпуска
    today = date.today()
    args: dict[str, Any] = {
        "currency": "rub", "instrumentStatus": "INSTRUMENT_STATUS_BASE",
        "maturityDateFrom": (today + timedelta(days=MIN_DAYS_TO_MATURITY)).isoformat(),
        "perpetualFlag": False, "responseView": ["FULL"],
    }
    if max_years:
        maturity_limit = today + timedelta(days=round(max_years * 365.25))
        if strict_profile:
            # Срок из конструктора считается календарными месяцами, как и горизонт профиля, и не длиннее его.
            term = int(criteria.get("term_months") or 0)
            months = min(declaration.horizon_months, term) if term > 0 else declaration.horizon_months
            year, month = divmod(today.year * 12 + today.month - 1 + months, 12)
            calendar_limit = date(year, month + 1, min(today.day, monthrange(year, month + 1)[1]))
            maturity_limit = calendar_limit if max_years == months / 12 else min(calendar_limit, maturity_limit)
        args["maturityDateTo"] = maturity_limit.isoformat()
    eid = f"pf-catalog-{uuid.uuid4().hex}"
    _emit(event_sink, eid, "invest_list_bonds", "Каталог облигаций T-Invest", "running", sector_label)
    catalog = await gateway.full_bond_catalog(args)
    candidates = []
    for row in catalog:
        name = str(row.get("name", ""))
        lower = f" {name.lower()} "
        if strict_profile:
            maturity = str(row.get("maturityDate") or "")[:10]
            try:
                dated_maturity = date.fromisoformat(maturity).isoformat()
            except ValueError:
                continue
            if not args["maturityDateFrom"] <= dated_maturity <= args["maturityDateTo"]:
                continue
            if not row.get("ticker") or not row.get("classCode") or _money(row.get("nominal")) <= 0:
                continue
        if (kind == "ofz" or allocation_target == 100) and not _is_gov(row):
            continue
        if kind == "corporate" and _is_gov(row) and not profile_allocation:
            continue
        if words and not any(w in lower for w in words) and not (sector != "any" and bond_sector(name) == sector):
            continue
        if excluded_keys and bond_sector(name) in excluded_keys:
            continue
        if excluded_terms and any(t in _fold(lower) for t in excluded_terms):
            continue
        # Портфель по профилю — только бумаги с понятным денежным потоком, как у ребалансировки: без плавающего
        # купона, амортизации, привязки номинала (к золоту, инфляции) и бессрочных. Их доходность несравнима.
        if core and any(row.get(flag) for flag in ("floatingCouponFlag", "amortizationFlag", "indexedNominalFlag", "perpetualFlag")):
            continue
        # Без ОФЗ по профилю. В ядре ОФЗ ещё нужны как ориентир доходности и отсекаются позже.
        if gov_max <= 0 and _is_gov(row) and not core:
            continue
        if (row.get("forQualInvestorFlag") and not qualified) or not row.get("apiTradeAvailableFlag", True):
            continue
        # Тест ЦБ нужен только неквалифицированному инвестору, а пройден ли он, мы не знаем.
        if row.get("requiredTests") and not qualified:
            continue
        if str((row.get("nominal") or {}).get("currency", "rub")).lower() != "rub":
            continue
        candidates.append(row)
    _emit(event_sink, eid, "invest_list_bonds", "Каталог облигаций T-Invest", "done",
          f"Всего {len(catalog)}, в отрасли «{sector_label}» для {'квалифицированного' if qualified else 'неквалифицированного'} инвестора: {len(candidates)}")
    if not candidates and strict_profile and criteria.get("term_months"):
        # Срок из конструктора короче горизонта профиля: причина в нём, а не в отрасли.
        return (f"На срок до {_term_text(max_years)} подходящих облигаций сейчас нет. Выберите срок длиннее.",
                None, None, None)
    if not candidates:
        return (f"В каталоге T-Invest нет торгуемых облигаций отрасли «{sector_label}», доступных "
                "неквалифицированному инвестору. Попробуйте другую отрасль или уберите ограничение по отрасли.", None, None, None)

    # 3. Цена и доходность
    ids = [f"{r['ticker']}_{r['classCode']}" for r in candidates]
    eid = f"pf-market-{uuid.uuid4().hex}"
    _emit(event_sink, eid, "invest_get_market_values", "Цена и доходность T-Invest", "running", f"Выпусков: {len(ids)}")
    market: dict[str, dict[str, float | None]] = {}
    for result in await market_batches(gateway, ids):
        data = _decode(result)
        for inst in data.get("instruments") or []:
            values = {str(v.get("type")): _float((v.get("value") or {}).get("value")) for v in inst.get("values") or [] if isinstance(v, dict)}
            market[f"{inst.get('ticker')}_{inst.get('classCode')}"] = {
                "price": values.get("INSTRUMENT_VALUE_LAST_PRICE"), "yield": sane_yield(values.get("INSTRUMENT_VALUE_YIELD")),
            }
    priced = [r for r in candidates if (market.get(f"{r['ticker']}_{r['classCode']}") or {}).get("price")
              and (market.get(f"{r['ticker']}_{r['classCode']}") or {}).get("yield") is not None]
    if strict_profile:
        priced = [r for r in priced if market[f"{r['ticker']}_{r['classCode']}"]["price"] > 0]
    _emit(event_sink, eid, "invest_get_market_values", "Цена и доходность T-Invest", "done",
          f"С ценой и доходностью до {MAX_SANE_YIELD:.0f}%: {len(priced)}")
    if not priced:
        return ("T-Invest не вернул цену и доходность по выпускам этой отрасли. Повторите позже.", None, None, None)

    # 4. Официальные рейтинги: по эмитентам, начиная с самых доходных выпусков
    priced.sort(key=lambda r: market[f"{r['ticker']}_{r['classCode']}"]["yield"] or 0, reverse=True)
    issuer_matches: dict[str, list[dict[str, Any]]] = {}
    gov = [r for r in priced if _is_gov(r)] if core else []
    if core:
        # Доходность намного выше ОФЗ при заявленном рейтинге — признак проблем у эмитента. Для ядра берём
        # только выпуски в разумной надбавке к ОФЗ (spread_cap_pp): сначала по порогу профиля, после
        # проверки рейтингов — по рейтингу самой бумаги.
        gov_yields = sorted(market[f"{r['ticker']}_{r['classCode']}"]["yield"] or 0 for r in gov)
        base = gov_yields[len(gov_yields) // 2] if gov_yields else None
        spread = spread_cap_pp(rating_min or "A-")
        if base is not None:
            priced = [r for r in priced if _is_gov(r) or (market[f"{r['ticker']}_{r['classCode']}"]["yield"] or 0) <= base + spread]
        if gov_max <= 0 or (allocation_target == 0 and not flexible):
            gov = []  # Котировки ОФЗ остаются ориентиром доходности для корпоративных выпусков.
    corporate = [r for r in priced if not (core and _is_gov(r))]
    lookups = CORE_RATING_LOOKUPS if core else MAX_RATING_LOOKUPS
    # «АЛЬФА-БАНК» и «Альфа-Банк», «МегаФон» и «Мегафон» — один эмитент: имя берём по первому выпуску.
    canonical: dict[str, str] = {}

    def issuer_of(row: dict[str, Any]) -> str:
        name = _issuer(str(row.get("name", "")))
        return canonical.setdefault(_fold(name), name)

    # A rating cannot make a whole lot fit the issuer limit. Use the same dirty
    # price and remaining issuer room as the downstream allocation.
    price_blocked = 0
    if strict_profile and profile_allocation and topup and corporate:
        issuers_before = {issuer_of(row) for row in corporate}
        corporate = [row for row in corporate
                     if unit_price({**row, "m": market[row_id(row)]}) <= cap_for(issuer_of(row))]
        price_blocked = len(issuers_before - {issuer_of(row) for row in corporate})
        if not corporate and (not gov or gov_max < 100):
            return ("Ни одна подходящая компания не проходит по лимиту на одну компанию: "
                    "даже один лот дороже доступного остатка лимита. "
                    "Увеличьте лимит в профиле или пополните счёт.", None, None, None)

    all_issuers = list(dict.fromkeys(issuer_of(row) for row in corporate))
    # Сколько компаний нужно ядру: занять долю портфеля вне ОФЗ, не превышая лимит на компанию,
    # и вместе с ОФЗ набрать минимум выпусков из профиля.
    gov_share = float(allocation_target) if allocation_target is not None else gov_max
    corp_share = max(0.0, 100.0 - gov_share) if core else 0.0
    need_corp = math.ceil(corp_share / issuer_cap_pct - 1e-9) if core and issuer_cap_pct < 100 else 0
    base_issues = max_issues

    def issues_for(share: float) -> tuple[int, int]:
        """Сколько выпусков в ядре при данной доле ОФЗ и сколько из них компаний."""
        need = math.ceil(max(0.0, 100.0 - share) / issuer_cap_pct - 1e-9) if issuer_cap_pct < 100 else 0
        slots = 0 if not gov or share <= 0 else GOV_CORE
        # Дополнительные эмитенты помогают распределить остаток после округления до лотов.
        spare = 2 if share < 100 and need else 0
        total = max(base_issues, min(MAX_CORE_ISSUES, need + slots + spare))
        return total, max(need, total - slots)

    if core:
        max_issues, need_corp = issues_for(gov_share)
    if flexible:
        # Размер портфеля — как у сборки ровно по профилю; компаний ищем столько, сколько нужно при наименьшей доле ОФЗ.
        max_issues = issues_for(profile_share)[0]
        need_corp = max(issues_for(gov_min)[1], issues_for(profile_share)[1])
    lo_score = RATING_ORDER.get(rating_min, -100) if rating_min else -100
    hi_score = RATING_ORDER.get(rating_max, 100) if rating_max else 100
    target_band = profile_band(rating_min) if core and rating_min else None

    issuer_yields: dict[str, list[float]] = {}
    for row in corporate:
        issuer_yields.setdefault(issuer_of(row), []).append(market[f"{row['ticker']}_{row['classCode']}"]["yield"] or 0)

    def usable(issuer: str) -> bool:
        """Компания пойдёт в ядро: рейтинг в границах профиля и есть выпуск с подходящей надбавкой к ОФЗ."""
        best = _pick_rating(issuer_matches.get(issuer) or [], "")
        grade = _rating_grade(str((best or {}).get("rating", "")))
        if not best or not lo_score <= RATING_ORDER.get(grade, -100) <= hi_score:
            return False
        if base is None:
            return target_band is None or grade in target_band
        cap = base + spread_cap_pp(grade)
        floor = base + band_premium_pp(rating_min) if target_band is not None else -1.0
        return (target_band is None or grade in target_band) and any(floor <= y <= cap for y in issuer_yields.get(issuer, []))

    async def check_issuer(issuer):
        eid = f"pf-rating-{uuid.uuid4().hex}"
        _emit(event_sink, eid, "lookup_credit_ratings", "Официальный кредитный рейтинг", "running", issuer)
        matches: list[dict[str, Any]] = []
        remembered = _rating_memo.get(issuer)
        if remembered and remembered[0] > time.monotonic():
            matches = remembered[1]
        else:
            for attempt in range(3):
                try:
                    payload = json.loads(await knowledge.call("lookup_credit_ratings", {"query": issuer}))
                    matches = [m for m in payload.get("matches") or [] if isinstance(m, dict)]
                    if len(_rating_memo) > 5000:
                        _rating_memo.clear()
                    _rating_memo[issuer] = (time.monotonic() + (RATING_MEMO_TTL if matches else RATING_MEMO_EMPTY_TTL), matches)
                    break
                except Exception:  # noqa: BLE001 — репозиторий ЦБ иногда отвечает ошибкой, пробуем ещё раз
                    # Без паузы повтор попадает в ту же перегрузку, и эмитент молча выпадает из подбора.
                    if attempt < 2:
                        await asyncio.sleep(0.4 * (attempt + 1))
        issuer_matches[issuer] = matches
        best = _pick_rating(matches, "")
        _emit(event_sink, eid, "lookup_credit_ratings", "Официальный кредитный рейтинг", "done",
              f"{issuer} · {best.get('agency', '')} {best.get('rating', '')}" if best else f"{issuer} · рейтинг не найден")

    # Рейтинги проверяем пачками, начиная с самых доходных эмитентов. Ядру нужно столько компаний
    # с подходящим рейтингом, сколько требует профиль: бумаги ниже порога профиля не должны занимать
    # все проверки, иначе на длинном горизонте в портфеле почти одни ОФЗ.
    checked = 0
    limit = CORE_RATING_LOOKUPS_MAX if core else lookups
    while checked < min(len(all_issuers), limit):
        batch = all_issuers[checked:min(checked + lookups, limit)]
        checked += len(batch)
        await bounded_map(check_issuer, batch)
        if not core or sum(1 for i in all_issuers[:checked] if usable(i)) >= need_corp + 2:
            break

    enriched = []
    for row in gov:  # государственные бумаги: рейтинг эмитента — высший по национальной шкале, сверка не нужна
        enriched.append({**row, "issuer": "ОФЗ", "rating": {"rating": "AAA", "agency": "Минфин России", "date": ""},
                         "m": market[f"{row['ticker']}_{row['classCode']}"]})
    for row in corporate:
        issuer = issuer_of(row)
        if issuer not in issuer_matches:
            continue
        rating = _pick_rating(issuer_matches[issuer], str(row.get("name", "")))
        if rating is None:
            continue
        enriched.append({**row, "issuer": issuer, "rating": rating, "m": market[f"{row['ticker']}_{row['classCode']}"]})

    lo = RATING_ORDER.get(rating_min, -100) if rating_min else -100
    hi = RATING_ORDER.get(rating_max, 100) if rating_max else 100
    eligible = [r for r in enriched if lo <= _rating_score(str(r["rating"].get("rating", ""))) <= hi]
    if core and base is not None:
        # До проверки рейтингов отсекали по порогу профиля, теперь — по рейтингу самой бумаги, как ребалансировка:
        # бумага с высоким рейтингом и доходностью как у BBB — признак проблем, а не находка.
        eligible = [r for r in eligible if r["issuer"] == "ОФЗ"
                    or (r["m"]["yield"] or 0) <= base + spread_cap_pp(str(r["rating"].get("rating", "")))]
    band = _band_text(rating_min, rating_max)

    if not eligible:
        if strict_profile:
            return (f"По вашему профилю не найдено подходящих выпусков: {band}, "
                    f"погашение до {_term_text(max_years)} с учётом исключений. "
                    + ("Выберите срок длиннее." if criteria.get("term_months") else "Корзина для покупки не подготовлена."),
                    None, None, None)
        found = sorted({_rating_grade(str(r["rating"].get("rating", ""))) for r in enriched},
                       key=lambda g: RATING_ORDER.get(g, -100))
        if not found:
            return (f"Нашёл {_plural(len(priced), ('выпуск', 'выпуска', 'выпусков'))} отрасли «{sector_label}», но ни у одного эмитента нет "
                    "подтверждённого рейтинга в репозитории Банка России. Без рейтинга бумаги в портфель не беру.", None, None, None)
        nearest = min(found, key=lambda g: min(abs(RATING_ORDER.get(g, 0) - lo) if rating_min else 99,
                                               abs(RATING_ORDER.get(g, 0) - hi) if rating_max else 99))
        issuers = sorted({r["issuer"] for r in enriched if _rating_grade(str(r["rating"].get("rating", ""))) == nearest})
        return ("\n".join([
            f"В отрасли «{sector_label}» нет торгуемых облигаций с условием «{band}», доступных неквалифицированному инвестору.",
            "",
            f"Проверил {_plural(len(priced), ('выпуск', 'выпуска', 'выпусков'))} по рейтингам Банка России. У эмитентов отрасли сейчас такие рейтинги: {', '.join(found)}.",
            f"Ближайший к вашему условию — {nearest}: {', '.join(issuers)}.",
            "",
            f"Критерий сам не ослабляю. Если подходит, нажмите «Собери из {nearest}» — соберу портфель на свободные {_rub(cash)}.",
        ]), None, None, f"Собери из {nearest}")

    def make_leg(row: dict[str, Any]) -> dict[str, Any]:
        return {"row": row, "unit": unit_price(row), "qty": 0, "price_pct": Decimal(str(row["m"]["price"])),
                "lot": int(row.get("lot") or 1)}

    def distribute(eligible: list[dict[str, Any]]):
        """Раскладывает бюджет по выпускам. Строка — причина, по которой корзина не получилась."""
        gov_spent = Decimal(0)
        if allocation_target is not None:
            legs = [leg for row in eligible if (leg := make_leg(row))["unit"] > 0]
            lots = [
                PurchaseLot(leg["row"]["issuer"], leg["unit"], leg["row"].get("max_lots", int(budget // leg["unit"])),
                            leg["row"]["issuer"] == "ОФЗ")
                for leg in legs
            ]
            caps = {lot.issuer: cap_for(lot.issuer) for lot in lots}
            quantities = allocate_profile_lots(
                lots, budget, caps, min_issues=min_issues, max_issues=max_issues,
                target=allocation_target, floor=Decimal(str(gov_min)), ceiling=Decimal(str(gov_max)),
            )
            for leg, quantity in zip(legs, quantities):
                leg["qty"] = quantity
            total_spent = sum((lot.price * qty for lot, qty in zip(lots, quantities)), Decimal(0))
            gov_spent = sum((lot.price * qty for lot, qty in zip(lots, quantities) if lot.government), Decimal(0))
            if not Decimal(str(gov_min)) * total_spent <= 100 * gov_spent <= Decimal(str(gov_max)) * total_spent:
                return ("С доступными целыми лотами не получается выдержать долю ОФЗ по профилю. "
                        "Корзина для покупки не подготовлена.")
            investable = total_spent
            issuers_in = {lot.issuer for lot, qty in zip(lots, quantities) if qty}
        else:
            # Preserve the general search and the focused purchase that closes an OFZ shortfall.
            chosen: list[dict[str, Any]] = []
            per_issuer: dict[str, int] = {}
            if core and gov_max > 0 and (max_issues >= 6 or gov_min > 0):
                chosen = [r for r in eligible if r["issuer"] == "ОФЗ"][:GOV_CORE]
                per_issuer = {"ОФЗ": len(chosen)} if chosen else {}
            for round_no in (1, 2):
                for row in eligible:
                    if len(chosen) >= max_issues:
                        break
                    limit = GOV_ISSUES if core and row["issuer"] == "ОФЗ" else round_no
                    if row in chosen or per_issuer.get(row["issuer"], 0) >= limit:
                        continue
                    chosen.append(row)
                    per_issuer[row["issuer"]] = per_issuer.get(row["issuer"], 0) + 1

            legs = [make_leg(row) for row in chosen]
            issuers_in = {leg["row"]["issuer"] for leg in legs}
            spent: dict[str, Decimal] = {}

            def buy(leg: dict[str, Any], money: Decimal, ceiling: Decimal) -> Decimal:
                issuer = leg["row"]["issuer"]
                room = min(money, ceiling - spent.get(issuer, Decimal(0)))
                lots = int(room // leg["unit"]) if room > 0 else 0
                if leg["row"].get("max_lots") is not None:
                    lots = min(lots, max(0, int(leg["row"]["max_lots"]) - leg["qty"]))
                leg["qty"] += lots
                cost = leg["unit"] * lots
                spent[issuer] = spent.get(issuer, Decimal(0)) + cost
                return cost

            def by_yield(items):
                return sorted(items, key=lambda leg: leg["row"]["m"]["yield"] or 0, reverse=True)

            if core:
                gov_legs = [leg for leg in legs if leg["row"]["issuer"] == "ОФЗ"]
                corp_legs = [leg for leg in legs if leg["row"]["issuer"] != "ОФЗ"]
                gov_floor = budget * Decimal(str(gov_min)) / 100 if gov_legs else Decimal(0)
                gov_ceiling = budget * Decimal(str(gov_max)) / 100
                corp_pool = budget - gov_floor
                corp_spent = Decimal(0)
                if corp_legs:
                    per = min(issuer_cap, corp_pool / len(corp_legs))
                    corp_spent = sum((buy(leg, per, cap_for(leg["row"]["issuer"])) for leg in corp_legs), Decimal(0))
                gov_money = min(gov_ceiling, budget - corp_spent)
                gov_spent = Decimal(0)
                if gov_legs and gov_money > 0:
                    gov_spent = sum((buy(leg, gov_money / len(gov_legs), gov_ceiling)
                                    for leg in gov_legs), Decimal(0))
                    for leg in by_yield(gov_legs):
                        gov_spent += buy(leg, gov_money - gov_spent, gov_ceiling)
                left = budget - corp_spent - gov_spent
                for leg in by_yield(corp_legs):
                    left -= buy(leg, left, cap_for(leg["row"]["issuer"]))
                investable = budget if left < max((leg["unit"] for leg in legs), default=Decimal(0)) else budget - left
            else:
                investable = min(budget, sum((cap_for(issuer) for issuer in issuers_in), Decimal(0)))
                share_budget = investable / len(legs)
                for leg in legs:
                    buy(leg, share_budget, cap_for(leg["row"]["issuer"]))
                left = investable - sum(leg["unit"] * leg["qty"] for leg in legs)
                for leg in by_yield(legs):
                    left -= buy(leg, left, cap_for(leg["row"]["issuer"]))
        return legs, investable, issuers_in, gov_spent

    def placed(outcome: Any) -> bool:
        return not isinstance(outcome, str) and any(leg["qty"] > 0 for leg in outcome[0])

    # 5. Выбор выпусков: доходность или надёжность, не больше двух выпусков одного эмитента
    def score(r: dict[str, Any]) -> tuple:
        y = r["m"]["yield"] or 0
        rs = _rating_score(str(r["rating"].get("rating", "")))
        return (y,) if objective == "max_yield" else (rs, y) if objective == "reliability" else (rs + y / 5,)

    minimum_lot = min(unit_price(r) for r in eligible)
    if budget < minimum_lot and yield_range is None:
        return (f"Бюджет покупки — {_rub(budget)}. Среди подходящих выпусков самый дешёвый лот "
                f"стоит {_rub(minimum_lot)} с НКД, без комиссии. На указанный бюджет его не купить. "
                "Увеличьте сумму покупки или измените условия подбора — заявки не подготовлены.",
                None, None, None)

    if yield_range is not None:
        # Для шторки «что ограничивает максимум»: сколько подходящих компаний не проходит по лимиту на одну
        # компанию — их лот дороже лимита или компания уже занимает свою долю счёта.
        companies_all = {r["issuer"] for r in eligible if r["issuer"] != "ОФЗ"}
        companies_fit = {r["issuer"] for r in eligible if r["issuer"] != "ОФЗ" and cap_for(r["issuer"]) >= unit_price(r)}
        yield_range.update(companies=len(companies_all) + price_blocked,
                           blocked=len(companies_all - companies_fit) + price_blocked)
        if price_blocked and not companies_all:
            yield_range["price_blocked"] = price_blocked
        if issuer_cap_pct < 100:
            yield_range["cap_rub"] = float(account_total * Decimal(str(issuer_cap_pct)) / 100 if topup else issuer_cap)
    if topup:
        # Докупка: компании, которые уже занимают свою долю счёта, не предлагаем вовсе.
        eligible = [r for r in eligible if cap_for(r["issuer"]) >= unit_price(r)]
        if not eligible:
            return ("Подходящие компании уже занимают свою долю счёта по вашему профилю — докупать нечего.",
                    None, None, None)
    eligible.sort(key=score, reverse=True)
    if core:
        # Automatic profile-based selection shares the rebalance target band.
        # Explicit rating filters and stricter declarations have already been
        # applied; this preference never makes a disallowed issue eligible.
        def premium(r: dict[str, Any]) -> float | None:
            return (r["m"]["yield"] or 0) - base if base is not None and r["issuer"] != "ОФЗ" else None
        def ordered(rows: list[dict[str, Any]], how: str | float) -> list[dict[str, Any]]:
            # Конструктор: «reliable» ставит вперёд высокий рейтинг, «yield» — доходность, число — компании
            # с доходностью ближе к нему (бегунок доходности); без выбора действует коридор рейтинга профиля.
            if not isinstance(how, str):
                companies = sorted((r for r in rows if r["issuer"] != "ОФЗ"),
                                   key=lambda r: yield_target.near_key(float(r["m"]["yield"] or 0), r["issuer"], how, base))
                return [*companies, *sorted((r for r in rows if r["issuer"] == "ОФЗ"), key=lambda r: -(r["m"]["yield"] or 0))]

            def preference(r: dict[str, Any]) -> float:
                rating = str(r["rating"].get("rating", ""))
                if how == "reliable":
                    return _rating_score(rating)
                return 0 if how == "yield" else band_priority(rating, rating_min or "A-", premium(r))
            return sorted(rows, key=lambda r: (r["issuer"] != "ОФЗ", preference(r), r["m"]["yield"] or 0), reverse=True)

        turnover: dict[str, int] = {}

        async def turnover_lots(row: dict[str, Any]) -> int:
            """Сколько лотов бумаги профиль разрешает купить по её дневному обороту; 0 — оборота нет."""
            from .rebalance_sources import recent_daily_volume
            try:
                volume = await asyncio.wait_for(
                    recent_daily_volume(purchase_settings, f"{row['ticker']}_{row['classCode']}", datetime.now(timezone.utc)), 8)
            except (OSError, RuntimeError, ValueError, httpx.HTTPError):
                return 0
            share_of_volume = Decimal(str(declaration.liquidity_limit_pct_of_daily_turnover)) / 100
            return int(volume * share_of_volume) if volume.is_finite() and volume > 0 else 0

        def queued(queue: list[dict[str, Any]]) -> list[tuple[dict[str, Any], int]]:
            # Бумаги очереди с местом в проверке оборота и стакана: сначала первый выпуск каждой компании,
            # затем остальные; у ОФЗ — первые GOV_ISSUES + 4. Сборка проверяет только начало этой очереди,
            # поэтому и проба бегунка дальше него не заглядывает.
            first: dict[str, dict[str, Any]] = {}
            rest = []
            for row in queue:
                if row["issuer"] == "ОФЗ":
                    continue
                if row["issuer"] in first:
                    rest.append(row)
                else:
                    first[row["issuer"]] = row
            place = {id(row): index for index, row in enumerate([*first.values(), *rest])}
            gov_seen = 0
            ranked = []
            for row in queue:
                if row["issuer"] == "ОФЗ":
                    ranked.append((row, 0 if gov_seen < GOV_ISSUES + 4 else TRIAL_COMPANIES))
                    gov_seen += 1
                elif place[id(row)] < TRIAL_COMPANIES:
                    ranked.append((row, place[id(row)]))
            return ranked

        async def tried(rows: list[dict[str, Any]], plans: list[yield_target.Plan]) -> list[yield_target.Result]:
            """Каждый план бегунка — настоящей раскладкой по лотам на сумму клиента.

            Как и сборка, проба не берёт бумагу без дневного оборота и не берёт больше, чем оборот позволяет.
            Оборот спрашиваем только у бумаг, которые раскладка купила, и раскладываем заново, пока в покупке
            не останутся одни проверенные: так брокер получает десятки запросов, а не сотни.
            """
            nonlocal allocation_target, max_issues
            keep = (allocation_target, max_issues)
            queues: dict[float | None, list[tuple[dict[str, Any], int]]] = {}
            results = []
            try:
                for plan in plans:
                    if plan.pivot not in queues:
                        queues[plan.pivot] = queued(ordered(rows, "profile" if plan.pivot is None else plan.pivot))
                    allocation_target, max_issues = Decimal(str(plan.share)), issues_for(plan.share)[0]
                    reach = max(32, max_issues * 2)
                    queue = [row for row, place in queues[plan.pivot] if place < reach]
                    outcome: Any = None
                    settled = False
                    for _ in range(5):
                        usable_rows = []
                        for row in queue:
                            lots = turnover.get(row_id(row))
                            if lots is None:
                                usable_rows.append(row)
                            elif lots > 0:
                                usable_rows.append({**row, "max_lots": min(lots, row.get("max_lots", lots))})
                        outcome = distribute(usable_rows)
                        if not placed(outcome):
                            break
                        unknown = ({row_id(leg["row"]): leg["row"] for leg in outcome[0]
                                    if leg["qty"] > 0 and row_id(leg["row"]) not in turnover} if strict_profile else {})
                        if not unknown:
                            settled = True
                            break
                        turnover.update(zip(unknown, await bounded_map(turnover_lots, list(unknown.values()), limit=8)))
                    if not settled:
                        continue
                    bought = [leg for leg in outcome[0] if leg["qty"] > 0]
                    spent = sum((leg["unit"] * leg["qty"] for leg in bought), Decimal(0))
                    earned = sum((Decimal(str(leg["row"]["m"]["yield"])) * leg["unit"] * leg["qty"] for leg in bought), Decimal(0))
                    results.append(yield_target.Result(plan, float(earned / spent), float(spent / budget), len(bought)))
            finally:
                allocation_target, max_issues = keep
            return results

        async def explored(rows: list[dict[str, Any]]) -> list[yield_target.Result]:
            company_yields = [float(r["m"]["yield"] or 0) for r in rows if r["issuer"] != "ОФЗ"]
            return await tried(rows, yield_target.candidates(company_yields, gov_room, profile_share, base))

        async def chosen_plan(rows: list[dict[str, Any]]) -> yield_target.Plan | None:
            """План, который после раскладки по лотам ближе всего к цели клиента."""
            results = await explored(rows)
            best = yield_target.pick(results, target_yield, profile_share, min_issues)
            if best is None:
                return None
            results += await tried(rows, yield_target.refine(best.plan, gov_room))
            return yield_target.pick(results, target_yield, profile_share, min_issues).plan

        gov_room = yield_target.gov_bounds(gov_min, gov_max, profile_share)
        how: str | float = priority or "profile"
        if flexible and yield_range is not None:
            found = yield_target.reach(await explored(eligible), profile_share, min_issues)
            if found is not None:
                yield_range.update(min=found[0], max=found[1], profile=found[2])
        elif flexible:
            # До стакана — лучший план по ценам последних сделок: он решает, какие бумаги пойдут на проверку
            # оборота и продавцов.
            plan = await chosen_plan(eligible)
            if plan is not None:
                how, allocation_target = ("profile" if plan.pivot is None else plan.pivot), Decimal(str(plan.share))
                max_issues = issues_for(plan.share)[0]
        eligible = ordered(eligible, how)
    if yield_range is not None:
        return ("", None, None, None)  # нужен был только диапазон бегунка: корзину не готовим
    # Все подходящие выпуски с ценой лота: по ним считаем, сколько денег не хватает до минимума выпусков.
    priced_lots = [(r["issuer"], unit_price(r), r["issuer"] == "ОФЗ") for r in eligible]
    if strict_profile:
        from .rebalance_sources import recent_daily_volume

        now = datetime.now(timezone.utc)
        limits = Decimal(str(declaration.liquidity_limit_pct_of_daily_turnover)) / 100
        affordable = [r for r in eligible if unit_price(r) <= cap_for(r["issuer"])]
        ofz = [r for r in affordable if r["issuer"] == "ОФЗ"]
        companies_to_check = [r for r in affordable if r["issuer"] != "ОФЗ"]
        first_by_company = {}
        other_issues = []
        for row in companies_to_check:
            issuer = row["issuer"]
            if issuer in first_by_company:
                other_issues.append(row)
            else:
                first_by_company[issuer] = row
        companies_to_check = [*first_by_company.values(), *other_issues]

        async def check_volume(row):
            instrument_id = f"{row['ticker']}_{row['classCode']}"
            try:
                turnover = await asyncio.wait_for(recent_daily_volume(purchase_settings, instrument_id, now), 8)
            except (OSError, RuntimeError, ValueError, httpx.HTTPError):
                return 0
            return int(turnover * limits) if turnover.is_finite() and turnover > 0 else 0

        async def check_row(row):
            lots = await check_volume(row)
            return lots, (await check_offer(purchase_settings, row) if lots > 0 else None)

        gov_check_count = max(max_issues, GOV_ISSUES + 4) if allocation_target == 100 else GOV_ISSUES + 4
        checked_rows = [*ofz[:gov_check_count], *companies_to_check[:max(32, max_issues * 2)]]
        eid = f"pf-liquidity-{uuid.uuid4().hex}"
        _emit(event_sink, eid, "portfolio_liquidity", "Проверяю оборот и стакан", "running", "")
        await open_books(checked_rows)
        results = await bounded_map(check_row, checked_rows, limit=8)
        eligible = []
        for row, (lots, offer) in zip(checked_rows, results):
            priced = at_offer(row, offer) if lots > 0 else None
            if priced is not None:
                book["caps"][row_id(row)] = lots
                eligible.append({**priced, "max_lots": min(lots, priced.get("max_lots", lots))})
        _emit(event_sink, eid, "portfolio_liquidity", "Проверяю оборот и стакан", "done", f"Подходит: {len(eligible)}")
        # Меньше выпусков, чем в профиле, — не отказ: корзина собирается из того, что есть, с предупреждением.
        if not eligible and book["dropped"]:
            return (NO_SELLERS, None, None, None)
        if not eligible:
            return ("В пределах бюджета и лимита оборота не нашлось ни одного подходящего выпуска. "
                    "Корзина для покупки не подготовлена.", None, None, None)

    if not strict_profile and book_settings is not None:
        # Свободный подбор и докупка: стакан проверяем у выпусков, из которых будет собрана корзина.
        head = eligible[:max(32, max_issues * 3)]
        await open_books(head)
        if book["check"]:
            offers = await bounded_map(lambda row: check_offer(book_settings, row), head, limit=8)
            eligible = [priced for row, offer in zip(head, offers) if (priced := at_offer(row, offer)) is not None]
            if not eligible:
                return (NO_SELLERS, None, None, None)

    if flexible and target_yield is not None:
        # Бегунок доходности. После стакана часть бумаг выбыла, а цены стали ценами продавцов:
        # план выбираем заново по тому, что действительно можно купить.
        plan = await chosen_plan(eligible)
        if plan is not None:
            eligible = ordered(eligible, "profile" if plan.pivot is None else plan.pivot)
            allocation_target, max_issues = Decimal(str(plan.share)), issues_for(plan.share)[0]
    outcome = distribute(eligible)
    if placed(outcome) and book["offers"]:
        # Цена в корзине — уровень стакана, на котором набирается всё купленное количество: заявка уйдёт
        # по подтверждённой цене и исполнится целиком. Первая раскладка показывает, сколько лотов нужно;
        # вторая считает те же правила профиля уже по этим ценам. Не сошлась — берём только лучший уровень,
        # а если и так корзины нет, оставляем первую: тогда часть объёма ждёт продавцов до конца дня.
        first = outcome
        deeper: dict[str, Decimal] = {}
        for leg in first[0]:
            known = book["offers"].get(row_id(leg["row"]))
            if known and leg["qty"] > 0 and (need := known[1].price_for(leg["qty"])) > leg["price_pct"]:
                deeper[row_id(leg["row"])] = need
        if deeper:
            for prices in (deeper, {}):
                outcome = distribute([at_depth(row, prices) for row in eligible])
                if placed(outcome):
                    break
            else:
                outcome = first
    if isinstance(outcome, str):
        return (outcome, None, None, None)
    legs, investable, issuers_in, gov_spent = outcome
    legs = [leg for leg in legs if leg["qty"] > 0]
    if strict_profile and not legs and gov_min > 0:
        return (f"Не удалось набрать долю ОФЗ от {gov_min:g}% целыми лотами и сохранить остальные условия профиля. "
                "Корзина для покупки не подготовлена.", None, None, None)
    if not legs:
        return (f"На бюджет {_rub(budget)} не удалось распределить целые лоты с учётом ограничений профиля. "
                "Заявки не подготовлены; можно изменить сумму или условия подбора.", None, None, None)
    selected_ids = {row_id(leg["row"]) for leg in legs}
    closed = selected_ids & book["closed"]
    unchecked = selected_ids - status_checked
    if unchecked:
        closed.update(await closed_for_trading(gateway, sorted(unchecked)))
    if closed_legs is not None:
        closed_legs.update(closed)
    # allow_closed: портфель после настройки показываем и вне торговых часов — купить его можно позже.
    if closed and len(closed) == len(legs) and not allow_closed:
        return ("Сейчас по этим выпускам нет торгов — биржа работает по будням с 10:00 до 18:40 МСК. "
                "Повторите сборку в торговые часы.", None, None, None)
    capped = investable < budget * Decimal("0.98")

    total = sum(leg["unit"] * leg["qty"] for leg in legs)
    avg_yield = sum(Decimal(str(leg["row"]["m"]["yield"])) * leg["unit"] * leg["qty"] for leg in legs) / total
    warnings: list[str] = []
    if core and base is None:
        warnings.append("Доходности ОФЗ для сравнения недоступны; премия к государственным бумагам не проверена.")
    companies = len({leg["row"]["issuer"] for leg in legs if leg["row"]["issuer"] != "ОФЗ"})
    # Остаток меньше одной облигации из портфеля — обычное округление до целых лотов, а не повод для предупреждения.
    spare_lot = budget - total >= min(leg["unit"] for leg in legs)
    if capped and core and not spare_lot:
        pass
    elif capped and profile_allocation:
        warnings.append(f"По условиям профиля к покупке подготовлено {_rub(total)}. "
                        f"На счёте останется {_rub(cash - total)}.")
    elif capped and core and gov_max < 100:
        gov_rule = "ОФЗ по профилю не покупаем" if gov_max <= 0 else f"ОФЗ по профилю не больше {gov_max:g}%"
        warnings.append(f"{gov_rule}, на компанию не больше {issuer_cap_pct:g}%, а подходящих компаний {companies}. "
                        f"Вложено {_rub(total)}, остальное останется на счёте.")
    elif capped:
        warnings.append(f"По вашему профилю на одного эмитента не больше {issuer_cap_pct:g}% денег, а подходящих эмитентов "
                        f"{len(issuers_in)}. Поэтому вложено {_rub(total)}, остальное осталось на счёте.")
    if core and gov_min > 0 and not any(leg["row"]["issuer"] == "ОФЗ" for leg in legs):
        warnings.append(f"Под срок профиля нет подходящих ОФЗ, поэтому доли ОФЗ от {gov_min:g}% в портфеле нет.")
    top_up = None
    # Докупка: выпуски, которые уже лежат на счёте и не входят в эту корзину, тоже идут в минимум профиля.
    bought = {str(leg["row"].get("isin") or "") for leg in legs} | {str(leg["row"]["name"]) for leg in legs}
    held_other = len(set(held_issues or ()) - bought)
    missing_issues = min_issues - held_other
    if len(legs) < missing_issues:
        from .portfolio_allocation import top_up_for_issues
        top_up = top_up_for_issues(
            priced_lots, min_issues=missing_issues, cash=cash, reserve=CASH_RESERVE, more_issuers=checked < len(all_issuers),
            issuer_share=Decimal(str(issuer_cap_pct)) if issuer_cap_pct < 100 else None)
        advice = (f" При необходимости пополните счёт на {_rub(top_up)} и соберите портфель заново."
                  if top_up else "")
        on_account = f", на счёте уже {held_other}" if held_other else ""
        if book["dropped"]:
            # Не хватает не денег, а продавцов: пополнение не поможет, сумму не называем.
            top_up = None
            warnings.append(f"В профиле минимум {min_issues} выпусков{on_account}, а купить прямо сейчас можно {len(legs)}: "
                            "по остальным подходящим облигациям в стакане нет продавцов. Повторите подбор позже.")
        else:
            warnings.append(f"В профиле минимум {min_issues} выпусков{on_account}, а на {_rub(budget)} с вашими ограничениями получилось "
                            f"{len(legs)}.{advice}")
    if any("ниже порога" in r for r in rules):
        warnings.append(next(r for r in rules if "ниже порога" in r).capitalize() + ".")
    if len({leg["row"]["issuer"] for leg in legs}) == 1 and not capped:
        warnings.append(f"Все выпуски одного эмитента ({legs[0]['row']['issuer']}): в отрасли с таким рейтингом других нет. Это концентрация риска.")

    title = f"{sector_label} · {band} · " + {"max_yield": "максимальная доходность", "reliability": "надёжность",
                                              "balanced": "баланс доходности и надёжности"}.get(objective, objective)
    basket = Basket(
        account_id=account_id, title=title, budget_rub=float(budget), cash_rub=float(cash),
        total_rub=float(total.quantize(Decimal("0.01"))), cash_left_rub=float((cash - total).quantize(Decimal("0.01"))),
        avg_yield_pct=float(avg_yield.quantize(Decimal("0.01"))),
        # Портфель по профилю показывает предупреждения на экране; в чате они уже есть в тексте ответа.
        warnings=warnings if core else [],
        top_up_rub=float(top_up) if core and top_up else None,
        profile_revision=declaration.updated_at if declaration else None, strict_profile=strict_profile,
        legs=[
            BasketLeg(
                instrument_id=f"{leg['row']['ticker']}_{leg['row']['classCode']}", name=str(leg["row"]["name"]),
                isin=str(leg["row"].get("isin", "")),
                rating=f"{leg['row']['rating'].get('rating', '')} · {_agency(str(leg['row']['rating'].get('agency', '')))}",
                rating_date=str(leg["row"]["rating"].get("date", "")),
                yield_pct=round(float(leg["row"]["m"]["yield"]), 2), price_pct=float(leg["price_pct"]),
                price_step=float(_money(leg["row"].get("minPriceIncrement"))) or None,
                maturity=str(leg["row"].get("maturityDate", "")), call_date=str(leg["row"].get("callDate") or "") or None,
                quantity=leg["qty"] * leg["lot"], lots=leg["qty"],
                amount_rub=float((leg["unit"] * leg["qty"]).quantize(Decimal("0.01"))),
            )
            for leg in legs
        ],
    )
    table = {
        "title": f"Портфель: {title}",
        "columns": ["Выпуск", "Рейтинг", "Доходность, %", "Цена, %", "Погашение", "Штук", "Сумма, ₽"],
        # Числа и даты как в карточке: «14,01», «18 074,89», «22.06.2028» (ручной тест 3 декабря 2026: были точки).
        "rows": [[l.name, l.rating, f"{l.yield_pct:.2f}".replace(".", ","), f"{l.price_pct:.2f}".replace(".", ","),
                  _dmy(l.maturity), str(l.quantity), f"{l.amount_rub:,.2f}".replace(",", " ").replace(".", ",")]
                 for l in basket.legs],
        "instrument_ids": [l.instrument_id for l in basket.legs],
    }
    if closed:
        warnings.append("По части выпусков сейчас нет торгов. Это предварительная подборка; цены ориентировочные. Подтверждайте покупку в торговые часы.")
    mix_summary = []
    if profile_allocation:
        if gov_spent > 0:
            percent = f"{gov_spent / total * 100:.1f}".replace(".", ",")
            mix_summary.append(f"ОФЗ — {percent}% корзины ({_rub(gov_spent)}), корпоративные — {_rub(total - gov_spent)}.")
        else:
            mix_summary.append("Получилась корзина только из корпоративных облигаций.")
    text = " ".join([
        f"Собрал портфель: {sector_label.lower()}, {band} — "
        f"{_plural(len(basket.legs), ('выпуск', 'выпуска', 'выпусков'))} на {_rub(Decimal(str(basket.total_rub)))} "
        f"из свободных {_rub(cash)}, средняя доходность {basket.avg_yield_pct:.1f}%.".replace(".", ",", 1),
        *mix_summary,
        *warnings,
        "Нажмите «Подтвердить покупку».",
    ])
    suggestion = "Собери на весь баланс без лимита на эмитента" if capped and not profile_allocation else None

    return text, basket, table, suggestion


def _dmy(value: str) -> str:
    """«2028-06-22» → «22.06.2028»; другое — как есть."""
    parts = value[:10].split("-")
    return ".".join(reversed(parts)) if len(parts) == 3 and all(p.isdigit() for p in parts) else value


def _agency(name: str) -> str:
    for short in ("АКРА", "Эксперт РА", "НКР", "НРА"):
        if short.lower() in name.lower():
            return short
    return name


def _rub(value: Decimal) -> str:
    return f"{value:,.0f}".replace(",", " ") + " ₽"


def _plural(n: int, forms: tuple[str, str, str]) -> str:
    tail = n % 100
    form = forms[2] if 11 <= tail <= 14 else forms[0] if n % 10 == 1 else forms[1] if 2 <= n % 10 <= 4 else forms[2]
    return f"{n} {form}"

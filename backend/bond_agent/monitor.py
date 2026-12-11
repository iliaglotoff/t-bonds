"""Мониторинг портфеля: сверка счёта клиента с его инвестиционным профилем.

Код читает счёт, сравнивает его с профилем и складывает находки в ленту агента: одни события
информационные (оферта, погашение), другие — с набором сделок, который клиент подтверждает
кнопкой. Модель здесь не участвует: суммы, доли и количества считает код по данным T‑Invest,
рейтингам из репозитория Банка России и профилю клиента. Заявки отсюда не уходят — их
отправляет только эндпоинт подтверждения события.

Проверки — чистые функции над снимком счёта, данные для них приносит Sources (в тестах свой).
Проверка, которой не хватило данных, пропускается: остальные работают, лента по ней не меняется.
"""

from __future__ import annotations

import re

import asyncio
import inspect
import json
import logging
import time
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import ROUND_CEILING, ROUND_FLOOR, Decimal
from typing import Any, Awaitable, Callable
from weakref import WeakValueDictionary

from .basket import BasketStore
from .bond_research import RATING_ORDER, _rating_grade, _rating_score, sane_yield
from .brands import attach_basket_brands
from .concurrency import bounded_map
from .config import Settings
from .declaration import DeclarationStore, InvestmentDeclaration
from .errors import safe_error_message
from .mcp_gateway import TInvestMCPGateway
from .monitor_store import EventAction, EventInstrument, Finding, MonitorEvent, MonitorStore, fact, utc_now
from .portfolio_builder import (
    GOV_ISSUES, _agency, _decode, _float, _issuer, _plural, _series, build_portfolio, setup_criteria,
)
from .portfolio_view import _account_read, _bond, _bond_cache, _gain, _money_text, _pct_text, _post, _q, issuer_name, issuer_shares

logger = logging.getLogger(__name__)

CALL_TIMEOUT = 8.0          # один запрос к T‑Invest: он бывает медленным, вторая попытка обычно проходит
GATEWAY_TIMEOUT = 15.0      # подключение к MCP T‑Invest
CATALOG_TIMEOUT = 25.0      # каталог облигаций — ответ на несколько мегабайт
RATING_TIMEOUT = 20.0       # поиск в репозитории рейтингов Банка России
RADAR_TIMEOUT = 70.0        # итоги торгов Московской биржи за два дня
BUILD_TIMEOUT = 90.0        # сборка предложения покупки: каталог, цены и рейтинги кандидатов
RUN_TIMEOUT = 150.0         # вся сверка одного счёта в фоне
RATING_CACHE_TTL = 6 * 3600
OFZ_CACHE_TTL = 15 * 60

SOON_DAYS = 30              # оферты и погашения — на столько дней вперёд
DEADLINE_DAYS = 14          # о сроке из поручения напоминаем за столько дней
ONE_BOND_RUB = Decimal(1100)      # столько стоит одна облигация с запасом: меньше — покупать нечего
CASH_SHARE_PCT = Decimal(1)       # свободные деньги заметны, когда их больше 1% счёта
REBUILD_TOLERANCE = Decimal("0.10")  # сумма изменилась меньше чем на 10% — прежнее предложение покупки годится

# Правило доходности. Сравниваем доходность к погашению корпоративного выпуска с ОФЗ‑ПД, которая
# гасится ближе всего к нему (не дальше года по сроку). Если компания даёт меньше государства
# больше чем на 0,5 п.п., держать её незачем: риск выше, а доход ниже. Запас 0,5 п.п. отсекает шум
# котировок. Не сравниваем: ОФЗ (это сама база), флоатеры и выпуски без надёжной доходности
# T‑Invest, выпуски с офертой или амортизацией (их доходность считается не к дате погашения)
# и выпуски, до погашения которых меньше 90 дней (на коротком сроке доходность скачет от копеек цены).
YIELD_MARGIN_PP = 0.5
YIELD_MIN_DAYS = 90
YIELD_MAX_TERM_GAP_DAYS = 365

_LATIN_GRADE = str.maketrans({"А": "A", "В": "B", "С": "C"})
PROFILE_KINDS = ("issuer_limit", "rating", "yield", "gov_share", "cash")

_rating_cache: dict[str, tuple[float, list[dict[str, Any]]]] = {}
_ofz_cache: dict[str, tuple[float, list["OfzPoint"]]] = {}
_run_locks: WeakValueDictionary[str, asyncio.Lock] = WeakValueDictionary()


class MonitorUnavailable(RuntimeError):
    """Счёт прочитать не удалось — сверять нечего, лента остаётся прежней."""


# ---------- снимок счёта ----------

@dataclass
class Holding:
    uid: str
    name: str                       # "" — карточку выпуска получить не удалось
    instrument_id: str              # «ТИКЕР_КЛАСС» для заявки и рыночных данных; "" — неизвестен
    quantity: int                   # штук
    unit: Decimal                   # цена одной бумаги с накопленным купоном
    lot: int = 1
    nominal: Decimal | None = None
    maturity: date | None = None
    call_date: date | None = None   # оферта или досрочное погашение из карточки выпуска
    floating: bool = False
    amortizing: bool = False
    nominal_currency: str = "rub"
    accrued: Decimal = Decimal(0)   # НКД одной бумаги сейчас: покупатель доплачивает его продавцу
    logo: str | None = None
    logo_color: str | None = None

    isin: str = ""
    # Доход позиции и сумма покупки — тем же расчётом, что на экране портфеля; None — брокер не дал цену.
    gain: Decimal | None = None
    cost: Decimal | None = None

    @property
    def value(self) -> Decimal:
        return self.unit * self.quantity

    @property
    def known(self) -> bool:
        return bool(self.name)

    @property
    def issuer(self) -> str:
        return issuer_name(self.name)

    @property
    def gov(self) -> bool:
        return self.issuer.upper() == "ОФЗ"

    @property
    def lots(self) -> int:
        return self.quantity // max(self.lot, 1)

    def instrument(self) -> EventInstrument:
        return EventInstrument(name=self.name, logo=self.logo, logo_color=self.logo_color)

    def sell(self, lots: int) -> EventAction:
        pieces = lots * self.lot
        return EventAction(side="sell", name=self.name, instrument_id=self.instrument_id, quantity=pieces,
                           lots=lots, amount_rub=float((self.unit * pieces).quantize(Decimal("0.01"))),
                           logo=self.logo, logo_color=self.logo_color)


@dataclass
class Account:
    account_id: str
    cash: Decimal
    holdings: list[Holding] = field(default_factory=list)

    @property
    def total(self) -> Decimal:
        """Стоимость счёта с накопленным купоном — та же, что на экране портфеля."""
        return self.cash + sum((h.value for h in self.holdings), Decimal(0))

    @property
    def complete(self) -> bool:
        """По всем бумагам есть карточка выпуска: проверки видят счёт целиком."""
        return all(h.known for h in self.holdings)

    def shares(self, limit_pct: float | None = None) -> list[dict[str, Any]]:
        """Доли эмитентов — тем же расчётом, что и экран портфеля."""
        return issuer_shares([{"issuer": h.issuer, "value": h.value} for h in self.holdings if h.known],
                             self.total, limit_pct)

    def held_by_issuer(self) -> dict[str, Decimal]:
        """Стоимость бумаг по эмитентам — в ключах сборщика портфеля, для лимита при докупке."""
        held: dict[str, Decimal] = {}
        for h in self.holdings:
            if h.known:
                key = _issuer(h.name).lower()
                held[key] = held.get(key, Decimal(0)) + h.value
        return held

    def held_issues(self) -> set[str]:
        """Выпуски на счёте — ISIN, а без него название: при докупке они входят в минимум выпусков профиля."""
        return {h.isin or h.name for h in self.holdings if h.known and h.quantity > 0}


@dataclass(frozen=True)
class OfzPoint:
    name: str
    maturity: date
    yield_pct: float


def _date(value: Any) -> date | None:
    try:
        return date.fromisoformat(str(value)[:10])
    except (TypeError, ValueError):
        return None


def _any_date(value: Any) -> date | None:
    """Дата из «2026-05-12…» или «12.05.2026»."""
    text = str(value or "").strip()
    parsed = _date(text)
    if parsed is None and len(text) >= 10 and text[2] == "." and text[5] == ".":
        try:
            parsed = date(int(text[6:10]), int(text[3:5]), int(text[0:2]))
        except ValueError:
            parsed = None
    return parsed


def _quantity(value: Any) -> int:
    """Количество бумаг: T‑Invest отдаёт его как {units, nano}, реже числом."""
    if isinstance(value, dict):
        return int(_q(value))
    try:
        return int(Decimal(str(value or 0)))
    except ArithmeticError:
        return 0


async def _attempts(make: Callable[[], Awaitable[Any]], timeout: float = CALL_TIMEOUT, attempts: int = 2) -> Any:
    """Запрос с таймаутом и одной повторной попыткой — как чтение сделок в portfolio_view."""
    for attempt in range(attempts):
        try:
            return await asyncio.wait_for(make(), timeout)
        except Exception:  # noqa: BLE001
            if attempt == attempts - 1:
                raise


async def _card(settings: Settings, uid: str) -> dict[str, Any]:
    if not uid:
        return {}
    try:
        info = await _bond(settings, uid)
    except Exception:  # noqa: BLE001
        info = {}
    if not info:
        _bond_cache.pop(uid, None)  # пустая карточка — сбой запроса, а не факт: в следующий раз спросим снова
    return info


async def read_account(settings: Settings, account_id: str) -> Account:
    """Снимок счёта: свободные рубли и облигации с карточками выпусков."""

    reader = _post if settings.is_sandbox else _account_read
    portfolio = await reader(settings, "GetSandboxPortfolio", {"accountId": account_id})
    rows = [p for p in portfolio.get("positions") or [] if isinstance(p, dict) and p.get("instrumentType") == "bond"]
    cards = await asyncio.gather(*[_card(settings, str(p.get("instrumentUid") or "")) for p in rows])
    holdings: list[Holding] = []
    for p, card in zip(rows, cards):
        quantity = _quantity(p.get("quantity"))
        if quantity <= 0:
            continue
        ticker, class_code = str(card.get("ticker") or ""), str(card.get("classCode") or "")
        brand = card.get("brand") or {}
        nominal = _q(card.get("nominal"))
        gain, cost = _gain(p, Decimal(quantity), _q(p.get("currentPrice")), _q(p.get("averagePositionPrice")))
        holdings.append(Holding(
            gain=gain, cost=cost,
            uid=str(p.get("instrumentUid") or p.get("figi") or ""),
            name=str(card.get("name") or ""), isin=str(card.get("isin") or ""),
            instrument_id=f"{ticker}_{class_code}" if ticker and class_code else "",
            quantity=quantity, unit=_q(p.get("currentPrice")) + _q(p.get("currentNkd")), accrued=_q(p.get("currentNkd")),
            lot=max(int(card.get("lot") or 1), 1), nominal=nominal if nominal > 0 else None,
            nominal_currency=str((card.get("nominal") or {}).get("currency") or "rub").lower(),
            maturity=_date(card.get("maturityDate")), call_date=_date(card.get("callDate")),
            floating=bool(card.get("floatingCouponFlag")), amortizing=bool(card.get("amortizationFlag")),
            logo=brand.get("logoName") or None, logo_color=brand.get("logoBaseColor") or None,
        ))
    holdings.sort(key=lambda h: h.value, reverse=True)
    return Account(account_id=account_id, cash=_q(portfolio.get("totalAmountCurrencies")), holdings=holdings)


# ---------- текст ----------

def _day(value: date) -> str:
    return value.strftime("%d.%m.%Y")


def _num(value: float) -> str:
    return f"{value:g}".replace(".", ",")


def _pieces(holding: Holding) -> str:
    return f"{holding.quantity} шт."


def _sell_all(holding: Holding) -> tuple[list[EventAction], str]:
    """Продажа всей позиции и фраза о ней; без идентификатора бумаги предложить сделку нельзя."""
    if not holding.instrument_id or holding.lots < 1:
        return [], ""
    action = holding.sell(holding.lots)
    return [action], f" Предлагаю продать {action.quantity} шт. на {_money_text(action.amount_rub)}."


# ---------- проверки ----------

def check_issuer_limit(account: Account, limit_pct: float, *, proposals: bool = True) -> list[Finding]:
    """1. Доля компании выше лимита из профиля: продать столько бумаг её крупнейших выпусков, чтобы вернуться под лимит."""

    total = account.total
    findings: list[Finding] = []
    if total <= 0:
        return findings
    limit_value = total * Decimal(str(limit_pct)) / 100
    for group in account.shares(limit_pct):
        if not group["over_limit"]:
            continue
        issues = sorted((h for h in account.holdings if h.known and h.issuer.lower() == group["name"].lower()),
                        key=lambda h: h.value, reverse=True)
        value = sum((h.value for h in issues), Decimal(0))
        excess = value - limit_value
        actions: list[EventAction] = []
        sold_issues: list[Holding] = []
        for h in issues if proposals else ():
            lot_value = h.unit * h.lot
            if excess <= 0 or lot_value <= 0 or not h.instrument_id:
                continue
            lots = min(int((excess / lot_value).to_integral_value(rounding=ROUND_CEILING)), h.lots)
            if lots < 1:
                continue
            actions.append(h.sell(lots))
            sold_issues.append(h)
            excess -= lot_value * lots
        text = (f"Доля компании выше лимита {_num(limit_pct)}% из вашего профиля." if proposals else
                f"Доля компании выше порога уведомления {_num(limit_pct)}%.")
        if actions and excess <= 0:
            sold = sum((Decimal(str(a.amount_rub)) for a in actions), Decimal(0))
            what = " и ".join(f"{a.quantity} шт. {a.name}" for a in actions)
            text += (f" Предлагаю продать {what} на {_money_text(sold)} — "
                     f"доля снизится до {_pct_text(float((value - sold) / total * 100))}.")
        else:
            actions = []  # вернуться под лимит целыми бумагами не выходит — сообщаем только факт
        facts = [fact("Доля компании", _pct_text(group["share_pct"])),
                 fact("Лимит в профиле" if proposals else "Порог уведомления", f"{_num(limit_pct)}%")]
        if actions:
            facts.append(fact("После продажи", _pct_text(float((value - sold) / total * 100))))
        findings.append(Finding(
            kind="issuer_limit", subject=group["name"].lower(),
            title=f"{group['name']} — {_pct_text(group['share_pct'])} счёта", text=text,
            instruments=[h.instrument() for h in (sold_issues if actions else issues)], actions=actions, facts=facts,
        ))
    return findings


def cached_issuer_ratings(issuer: str) -> list[dict[str, Any]] | None:
    """Записи рейтингов эмитента из памяти процесса; None — ещё не искали или запись устарела."""

    cached = _rating_cache.get(issuer.lower())
    return cached[1] if cached and time.monotonic() - cached[0] < RATING_CACHE_TTL else None


async def issuer_ratings(knowledge: Any, issuer: str) -> list[dict[str, Any]] | None:
    """Записи рейтингов эмитента из репозитория Банка России; None — репозиторий не ответил."""

    cached = cached_issuer_ratings(issuer)
    if cached is not None:
        return cached
    for _ in range(2):
        try:
            payload = json.loads(await asyncio.wait_for(
                knowledge.call("lookup_credit_ratings", {"query": issuer}), RATING_TIMEOUT))
        except Exception:  # noqa: BLE001 — репозиторий иногда отвечает ошибкой, пробуем ещё раз
            continue
        matches = [m for m in payload.get("matches") or [] if isinstance(m, dict)]
        if matches or not payload.get("errors"):
            _rating_cache[issuer.lower()] = (time.monotonic(), matches)
            return matches
    return None


def held_rating(matches: list[dict[str, Any]], bond_name: str) -> dict[str, Any] | None:
    """Рейтинг бумаги для решения о продаже — осторожнее, чем при покупке.

    Берём записи репозитория Банка России, где названа эта компания: рейтинг выпуска, если он есть,
    иначе эмитента. У каждого агентства — последняя запись, из агентств — лучший рейтинг: продажу
    предлагаем, только когда ниже порога оказались все. None — рейтинг не найден.
    """

    words = [w for w in _issuer(bond_name).lower().replace("ё", "е").split() if len(w) >= 3]
    if not words:
        return None

    def names(m: dict[str, Any]) -> str:
        return f"{m.get('object_name', '')} {m.get('subject_name', '')}".lower().replace("ё", "е")

    rated = [m for m in matches if isinstance(m, dict) and _rating_score(str(m.get("rating", ""))) > -100
             and words[0] in names(m)]
    if not rated:
        return None
    series = _series(bond_name)
    by_series = [m for m in rated if series and series in _series(str(m.get("object_name", "")))]
    issuer_level = [m for m in rated if not _series(str(m.get("object_name", "")))]
    latest: dict[str, dict[str, Any]] = {}
    for m in by_series or issuer_level or rated:
        agency = str(m.get("agency", ""))
        seen = latest.get(agency)
        if seen is None:
            latest[agency] = m
            continue
        new_date, old_date = _any_date(m.get("date")), _any_date(seen.get("date"))
        if new_date and old_date and new_date != old_date:
            newer = new_date > old_date
        else:  # даты не разобрать — оставляем более высокий рейтинг
            newer = _rating_score(str(m.get("rating", ""))) > _rating_score(str(seen.get("rating", "")))
        if newer:
            latest[agency] = m
    return max(latest.values(), key=lambda m: _rating_score(str(m.get("rating", ""))))


def check_ratings(account: Account, ratings: dict[str, dict[str, Any]], min_rating: str,
                  *, proposals: bool = True) -> list[Finding]:
    """2. Рейтинг бумаги ниже минимального из профиля: продать позицию. Только если рейтинг найден."""

    # Порог берём только как точную ступень шкалы: по неразборчивому значению продажу не предлагаем.
    floor = str(min_rating or "").strip().upper().translate(_LATIN_GRADE)
    if floor not in RATING_ORDER:
        return []
    findings: list[Finding] = []
    for h in account.holdings:
        rating = ratings.get(h.uid)
        if not h.known or h.gov or not rating:
            continue
        grade = _rating_grade(str(rating.get("rating", "")))
        if grade not in RATING_ORDER or RATING_ORDER[grade] >= RATING_ORDER[floor]:
            continue
        agency = _agency(str(rating.get("agency", "")))
        rated = _day(_any_date(rating.get("date"))) if _any_date(rating.get("date")) else ""
        source = ", ".join(part for part in (agency, rated) if part)
        facts = [fact("Рейтинг", grade)]
        if agency:
            facts.append(fact("Агентство", agency))
        if rated:
            facts.append(fact("Дата решения", rated))
        facts.append(fact("Минимум в профиле", floor))
        actions, proposal = _sell_all(h) if proposals else ([], "")
        findings.append(Finding(
            kind="rating", subject=h.uid, title=f"{h.name} — рейтинг {grade}",
            text=f"Кредитный рейтинг — {grade}" + (f" ({source})" if source else "")
                 + f": ниже минимального {floor} из вашего профиля." + proposal,
            instruments=[h.instrument()], actions=actions, facts=facts,
        ))
    return findings


def yield_candidates(account: Account, today: date) -> list[Holding]:
    """Бумаги, доходность которых можно честно сравнить с ОФЗ (см. правило у YIELD_MARGIN_PP)."""
    return [h for h in account.holdings
            if h.known and h.instrument_id and not h.gov and not h.floating and not h.amortizing
            and h.maturity is not None and (h.maturity - today).days >= YIELD_MIN_DAYS
            and not (h.call_date and today <= h.call_date < h.maturity)]


def check_yields(account: Account, yields: dict[str, float], curve: list[OfzPoint], today: date) -> list[Finding]:
    """3. Доходность к погашению заметно ниже, чем у ОФЗ с близким сроком: продать позицию."""

    findings: list[Finding] = []
    for h in yield_candidates(account, today):
        own = yields.get(h.uid)
        if own is None or not curve:
            continue
        ref = min(curve, key=lambda p: abs((p.maturity - h.maturity).days))
        if abs((ref.maturity - h.maturity).days) > YIELD_MAX_TERM_GAP_DAYS or own >= ref.yield_pct - YIELD_MARGIN_PP:
            continue
        actions, proposal = _sell_all(h)
        findings.append(Finding(
            kind="yield", subject=h.uid, title=f"{h.name} — доходность {_pct_text(own)}",
            text=f"Доходность к погашению — {_pct_text(own)}: ниже, чем у {ref.name} с близким сроком "
                 f"(погашение {_day(ref.maturity)}, {_pct_text(ref.yield_pct)})." + proposal,
            instruments=[h.instrument()], actions=actions,
        ))
    return findings


def check_offers(account: Account, offers: dict[str, tuple[date, bool]], today: date,
                 *, days: int = SOON_DAYS) -> list[Finding]:
    """4. Оферта в ближайшие 30 дней. offers: бумага → (дата, это право эмитента на досрочное погашение)."""

    findings: list[Finding] = []
    for h in account.holdings:
        offer = offers.get(h.uid)
        if not h.known or offer is None or not 0 <= (offer[0] - today).days <= days:
            continue
        when, issuer_call = offer
        if h.maturity is not None and when >= h.maturity:
            continue  # это уже погашение — о нём отдельное событие
        text = (f"{_day(when)} эмитент вправе досрочно погасить выпуск: {_pieces(h)} вернутся на счёт деньгами по номиналу."
                if issuer_call else
                f"{_day(when)} вы можете предъявить {_pieces(h)} к выкупу по номиналу. После оферты купон могут изменить.")
        findings.append(Finding(kind="offer", subject=f"{h.uid}:{when.isoformat()}",
                                title=f"{h.name} — оферта {_day(when)}", text=text, instruments=[h.instrument()]))
    return findings


def check_maturity(account: Account, today: date, *, days: int = SOON_DAYS) -> list[Finding]:
    """5. Погашение в ближайшие 30 дней."""

    findings: list[Finding] = []
    for h in account.holdings:
        if not h.known or h.maturity is None or not 0 <= (h.maturity - today).days <= days:
            continue
        back = (f"за {_pieces(h)} на счёт придёт {_money_text(h.nominal * h.quantity)} по номиналу."
                if h.nominal else f"{_pieces(h)} вернутся на счёт деньгами по номиналу.")
        findings.append(Finding(kind="maturity", subject=h.uid, title=f"{h.name} — погашение {_day(h.maturity)}",
                                text=f"{_day(h.maturity)} выпуск погашается: {back}", instruments=[h.instrument()]))
    return findings


def check_deadlines(account: Account, declaration: InvestmentDeclaration | None, today: date) -> list[Finding]:
    """8. Поручение «к сроку нужна сумма»: за две недели напоминаем и говорим, хватает ли свободных денег."""

    findings: list[Finding] = []
    for item in (declaration.instructions if declaration is not None else []):
        if item.kind != "deadline" or item.due_date is None or item.amount_rub is None:
            continue
        left = (item.due_date - today).days
        if not 0 <= left <= DEADLINE_DAYS:
            continue
        when = "Сегодня" if left == 0 else "Завтра" if left == 1 else f"Через {left} дн."
        reminder = re.match(r"\d{2}\.\d{2}\.\d{4}:\s*(.+)", item.text)
        if reminder:
            # Напоминание клиента («пополнить счёт»): не про нехватку денег, поэтому продавать ничего не предлагаем.
            findings.append(Finding(kind="deadline", subject=item.id, title=f"Напоминание на {_day(item.due_date)}",
                                    text=f"{when}: {reminder.group(1)}."))
            continue
        amount = Decimal(str(item.amount_rub))
        missing = amount - account.cash
        tail = (f"не хватает {_money_text(missing)}. Напишите в чате, какие облигации продать." if missing > 0
                else "этого хватает.")
        findings.append(Finding(kind="deadline", subject=item.id, title=f"К {_day(item.due_date)} нужно {_money_text(amount)}",
                                text=f"{when} срок вашего поручения. На счёте свободно {_money_text(account.cash)} — {tail}"))
    return findings


def gov_shortfall(account: Account, min_gov_pct: float) -> tuple[float, Decimal] | None:
    """7. Доля ОФЗ и сколько рублей не хватает до доли из профиля; None — доля в порядке."""

    total = account.total
    if min_gov_pct <= 0 or total <= 0:
        return None
    gov_value = sum((h.value for h in account.holdings if h.known and h.gov), Decimal(0))
    share = float(gov_value / total * 100)
    if share + 0.005 >= min_gov_pct:
        return None
    return share, (total * Decimal(str(min_gov_pct)) / 100 - gov_value).quantize(Decimal("0.01"))


def gov_finding(share: float, missing: Decimal, min_gov_pct: float, cash: Decimal, legs: list[EventAction],
                basis: Decimal | None = None) -> Finding:
    text = (f"В вашем профиле доля ОФЗ — не меньше {_num(min_gov_pct)}%, сейчас {_pct_text(share)}: "
            f"не хватает {_money_text(missing)}.")
    if legs:
        bought = sum((Decimal(str(a.amount_rub)) for a in legs), Decimal(0))
        text += f" Предлагаю купить ОФЗ на {_money_text(bought)} из свободных денег."
    elif cash < ONE_BOND_RUB:
        text += " Свободных денег на покупку на счёте нет."
    return Finding(kind="gov_share", subject="ofz", title=f"ОФЗ — {_pct_text(share)} счёта", text=text,
                   instruments=_leg_instruments(legs), actions=legs, basis=float(basis) if basis is not None else None)


def cash_threshold(account: Account) -> Decimal:
    """6. Свободные деньги стоит вкладывать, когда их хватает на бумагу и они заметны в счёте."""
    return max(ONE_BOND_RUB, account.total * CASH_SHARE_PCT / 100)


def cash_finding(account: Account, amount: Decimal, legs: list[EventAction]) -> Finding:
    bought = sum((Decimal(str(a.amount_rub)) for a in legs), Decimal(0))
    share = float(amount / account.total * 100) if account.total > 0 else 0.0
    return Finding(
        kind="cash", subject="cash", title=f"Свободно {_money_text(amount)}",
        text=f"На счёте {_money_text(amount)} свободных денег — {_pct_text(share)} счёта. По вашему профилю купоны "
             f"реинвестируются: предлагаю купить {_plural(len(legs), ('выпуск', 'выпуска', 'выпусков'))} "
             f"на {_money_text(bought)}.",
        instruments=_leg_instruments(legs), actions=legs, basis=float(amount),
    )


def _leg_instruments(legs: list[EventAction]) -> list[EventInstrument]:
    return [EventInstrument(name=a.name, logo=a.logo, logo_color=a.logo_color) for a in legs]


def fit_legs(legs: list[EventAction], account: Account, limit_pct: float, amount: Decimal) -> list[EventAction]:
    """Покупки в пределах суммы и лимита на компанию с учётом бумаг, которые уже есть на счёте.

    Сборщик это уже учитывает; здесь — вторая проверка перед тем, как показать предложение клиенту.
    """

    held = account.held_by_issuer()
    cap = account.total * Decimal(str(limit_pct)) / 100
    left = amount
    result: list[EventAction] = []
    for leg in legs:
        lot_value = Decimal(str(leg.amount_rub)) / leg.lots
        if lot_value <= 0:
            continue
        room = left
        key = _issuer(leg.name).lower()
        corporate = issuer_name(leg.name).upper() != "ОФЗ"  # государственные бумаги лимитом на компанию не ограничены
        if corporate:
            room = min(room, cap - held.get(key, Decimal(0)))
        lots = min(leg.lots, int((room / lot_value).to_integral_value(rounding=ROUND_FLOOR))) if room > 0 else 0
        if lots < 1:
            continue
        pieces_per_lot = leg.quantity // leg.lots
        spent = lot_value * lots
        result.append(leg.model_copy(update={"lots": lots, "quantity": lots * pieces_per_lot,
                                             "amount_rub": float(spent.quantize(Decimal("0.01")))}))
        left -= spent
        if corporate:
            held[key] = held.get(key, Decimal(0)) + spent
    return result


# ---------- данные для проверок ----------

class LiveSources:
    """Данные из T‑Invest и репозитория рейтингов. Каждый внешний вызов — с таймаутом и повтором."""

    def __init__(self, settings: Settings, account_id: str, declaration: InvestmentDeclaration | None,
                 knowledge: Any = None) -> None:
        self.settings = settings
        self.account_id = account_id
        self.declaration = declaration
        self._knowledge = knowledge
        self._gateway: TInvestMCPGateway | None = None
        self._gateway_failed = False
        self._gateway_lock = asyncio.Lock()
        self._owner: asyncio.Task | None = None
        self._closing = asyncio.Event()

    @property
    def knowledge(self) -> Any:
        if self._knowledge is None:
            from .knowledge_tools import KnowledgeTools
            from .rag import RAGIndex

            self._knowledge = KnowledgeTools(RAGIndex.from_settings(self.settings), self.settings.documents_dir)
        return self._knowledge

    async def _hold_gateway(self, ready: asyncio.Future) -> None:
        """Соединение с MCP открывает и закрывает одна задача: проверки идут параллельно, в разных задачах."""
        try:
            async with TInvestMCPGateway(self.settings.t_invest_mcp_url, self.settings.t_invest_token,
                                         self.account_id) as gateway:
                ready.set_result(gateway)
                await self._closing.wait()
        except Exception as exc:  # noqa: BLE001
            if not ready.done():
                ready.set_exception(exc)
        except BaseException:
            ready.cancel()
            raise

    async def _gw(self) -> TInvestMCPGateway:
        async with self._gateway_lock:
            if self._gateway is None and not self._gateway_failed:
                ready: asyncio.Future = asyncio.get_running_loop().create_future()
                self._owner = asyncio.create_task(self._hold_gateway(ready))
                try:
                    self._gateway = await asyncio.wait_for(asyncio.shield(ready), GATEWAY_TIMEOUT)
                except BaseException:
                    # Вторую попытку за ту же сверку не делаем: остальные проверки не должны ждать.
                    self._gateway_failed = True
                    self._owner.cancel()
                    raise
        if self._gateway is None:
            raise RuntimeError("T‑Invest недоступен")
        return self._gateway

    async def aclose(self) -> None:
        owner, self._owner, self._gateway = self._owner, None, None
        if owner is None:
            return
        self._closing.set()
        try:
            await asyncio.wait_for(asyncio.gather(owner, return_exceptions=True), CALL_TIMEOUT)
        except Exception:  # noqa: BLE001 — соединение не закрылось вовремя: обрываем
            owner.cancel()

    async def _call(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        gateway = await self._gw()
        raw = await _attempts(lambda: gateway.call(name, arguments))
        payload = json.loads(raw)
        if isinstance(payload, dict) and (payload.get("isError") or payload.get("error")):
            raise RuntimeError(f"T‑Invest вернул ошибку на {name}")
        return _decode(raw)

    async def _market_yields(self, ids: list[str]) -> dict[str, float | None]:
        result: dict[str, float | None] = {}
        for start in range(0, len(ids), 40):
            data = await self._call("invest_get_market_values", {"instrumentId": ids[start:start + 40]})
            for inst in data.get("instruments") or []:
                if not isinstance(inst, dict):
                    continue
                values = {str(v.get("type")): _float((v.get("value") or {}).get("value"))
                          for v in inst.get("values") or [] if isinstance(v, dict)}
                result[f"{inst.get('ticker')}_{inst.get('classCode')}"] = sane_yield(values.get("INSTRUMENT_VALUE_YIELD"))
        return result

    async def account(self) -> Account:
        return await read_account(self.settings, self.account_id)

    async def yields(self, holdings: list[Holding]) -> dict[str, float]:
        """Надёжная доходность к погашению по бумагам, % годовых."""
        market = await self._market_yields([h.instrument_id for h in holdings])
        return {h.uid: market[h.instrument_id] for h in holdings if market.get(h.instrument_id) is not None}

    async def ofz_curve(self, today: date) -> list[OfzPoint]:
        """ОФЗ с постоянным купоном: срок и доходность. Одна на всех клиентов, обновляется раз в 15 минут."""
        cached = _ofz_cache.get(self.settings.t_invest_mcp_url)
        if cached and time.monotonic() - cached[0] < OFZ_CACHE_TTL:
            return cached[1]
        gateway = await self._gw()
        catalog = await _attempts(lambda: gateway.full_bond_catalog({
            "currency": "rub", "instrumentStatus": "INSTRUMENT_STATUS_BASE",
            "maturityDateFrom": (today + timedelta(days=YIELD_MIN_DAYS)).isoformat(),
            "perpetualFlag": False, "responseView": ["FULL"],
        }), CATALOG_TIMEOUT)
        rows = [r for r in catalog if _is_fixed_ofz(r) and _date(r.get("maturityDate"))]
        market = await self._market_yields([f"{r['ticker']}_{r['classCode']}" for r in rows])
        points = [OfzPoint(str(r["name"]), _date(r["maturityDate"]), market[f"{r['ticker']}_{r['classCode']}"])
                  for r in rows if market.get(f"{r['ticker']}_{r['classCode']}") is not None]
        if points:
            _ofz_cache[self.settings.t_invest_mcp_url] = (time.monotonic(), points)
        return points

    async def offers(self, holdings: list[Holding], today: date) -> tuple[dict[str, tuple[date, bool]], bool]:
        """Ближайшая оферта по каждой бумаге в окне напоминаний; второй элемент — все ли бумаги удалось проверить."""
        until = today + timedelta(days=SOON_DAYS)

        async def one(h: Holding) -> tuple[bool, tuple[date, bool] | None]:
            if not h.instrument_id:
                return False, None
            try:
                data = await self._call("invest_get_bond_events", {
                    "instrumentId": h.instrument_id, "from": f"{today.isoformat()}T00:00:00Z",
                    "to": f"{(until + timedelta(days=1)).isoformat()}T00:00:00Z", "responseView": ["FULL"],
                })
            except Exception:  # noqa: BLE001 — по этой бумаге оферту не узнали, остальные проверяем
                return False, None
            best: tuple[date, bool] | None = None
            for e in data.get("events") or []:
                if not isinstance(e, dict) or e.get("eventType") != "EVENT_TYPE_CALL":
                    continue
                when = _date(e.get("eventDate")) or _date(e.get("payDate"))
                if when is None or not today <= when <= until or (best and best[0] <= when):
                    continue
                best = (when, str(e.get("operationType")) != "O")  # «O» — оферта по требованию владельцев
            return True, best

        found: dict[str, tuple[date, bool]] = {}
        complete = True
        for h, (ok, offer) in zip(holdings, await bounded_map(one, holdings)):
            complete &= ok
            if offer:
                found[h.uid] = offer
        return found, complete

    async def ratings(self, holdings: list[Holding]) -> tuple[dict[str, dict[str, Any]], bool]:
        """Найденные рейтинги по бумагам; второй элемент — по всем ли компаниям репозиторий ответил."""

        async def one(issuer: str) -> list[dict[str, Any]] | None:
            return await issuer_ratings(self.knowledge, issuer)

        issuers = list(dict.fromkeys(_issuer(h.name) for h in holdings))
        by_issuer = dict(zip(issuers, await bounded_map(one, issuers)))
        found: dict[str, dict[str, Any]] = {}
        for h in holdings:
            matches = by_issuer.get(_issuer(h.name))
            rating = held_rating(matches, h.name) if matches else None
            if rating:
                found[h.uid] = rating
        return found, all(m is not None for m in by_issuer.values())

    async def credit_radar(self, today: date) -> Any:
        from .credit_radar import load_radar

        return await asyncio.wait_for(load_radar(today), RADAR_TIMEOUT)

    async def unfilled_limits(self, open_events: dict[tuple[str, str], MonitorEvent],
                              known: set[tuple[str, str]]) -> list[Finding]:
        """Лимитные заявки, которые биржа сняла неисполненными: предложение докупить по рынку."""
        from .limit_retry import unfilled_findings

        async def state(order_id: str) -> dict[str, Any]:
            return await self._call("invest_get_order_state", {
                "accountId": self.account_id, "orderId": order_id, "priceType": "PRICE_TYPE_POINT"})

        return await unfilled_findings(self.settings, self.account_id, self.declaration, state, open_events, known)

    async def buy_legs(self, amount: Decimal, account: Account, *, gov_only: bool) -> list[EventAction]:
        """Покупки на сумму amount по профилю клиента — тем же сборщиком, что собирает портфель."""
        if self.declaration is None or account.cash <= 0:
            return []
        gateway = await self._gw()
        criteria = setup_criteria(self.declaration, account.cash, float(amount))
        if gov_only:
            criteria |= {"issuer_keywords": ["офз"], "max_issues": GOV_ISSUES}
        _text, basket, _table, _hint = await asyncio.wait_for(build_portfolio(
            gateway=gateway, knowledge=self.knowledge, account_id=self.account_id, criteria=criteria,
            event_sink=None, declaration=self.declaration, allow_closed=True,
            held_by_issuer=account.held_by_issuer(), account_total=account.total, cover_gov_shortfall=gov_only,
            book_settings=self.settings,
        ), BUILD_TIMEOUT)
        if basket is None:
            return []
        await attach_basket_brands(self.settings, basket)
        return [EventAction(side="buy", name=leg.name, instrument_id=leg.instrument_id, quantity=leg.quantity,
                            lots=leg.lots, amount_rub=leg.amount_rub, logo=leg.logo, logo_color=leg.logo_color)
                for leg in basket.legs if not gov_only or issuer_name(leg.name).upper() == "ОФЗ"]


def _is_fixed_ofz(row: dict[str, Any]) -> bool:
    """ОФЗ‑ПД (серии 25ххх и 26ххх): постоянный купон, без индексации и амортизации."""
    ticker = str(row.get("ticker", "")).upper()
    return (str(row.get("name", "")).lower().startswith("офз") and ticker.startswith(("SU25", "SU26"))
            and bool(row.get("classCode")) and not row.get("floatingCouponFlag") and not row.get("amortizationFlag"))


# ---------- сверка ----------

@dataclass
class Collected:
    findings: list[Finding] = field(default_factory=list)
    complete: set[str] = field(default_factory=set)
    account: Account | None = None


async def collect(sources: Any, declaration: InvestmentDeclaration | None, out: Collected, *,
                  today: date | None = None,
                  open_events: dict[tuple[str, str], MonitorEvent] | None = None,
                  reserved: Decimal = Decimal(0), profile_readable: bool = True,
                  known: set[tuple[str, str]] | None = None) -> Collected:
    """Запускает проверки и складывает находки в out. Упавшая проверка не мешает остальным.

    Без подтверждённого профиля работают только напоминания об офертах и погашениях.
    reserved — рубли, которые клиент уже собирается потратить (портфель ждёт его подтверждения).
    profile_readable=False — профиль прочитать не удалось: предложения по нему не проверяем и не снимаем.
    """

    today = today or date.today()
    open_events = open_events or {}
    try:
        account = out.account = await sources.account()
    except Exception as exc:  # noqa: BLE001
        raise MonitorUnavailable("Счёт прочитать не удалось") from exc
    profile = declaration if declaration is not None and declaration.confirmed else None

    async def run(kind: str, check: Callable[[], Any]) -> None:
        try:
            result = check()
            if inspect.isawaitable(result):
                result = await result
        except Exception as exc:  # noqa: BLE001 — одна проверка не должна ронять остальные
            logger.warning("Monitor check %s skipped: %s", kind, type(exc).__name__)
            return
        findings, complete = result if isinstance(result, tuple) else (result, True)
        out.findings.extend(findings)
        if complete and account.complete:
            out.complete.add(kind)

    async def offers() -> tuple[list[Finding], bool]:
        known = [h for h in account.holdings if h.known]
        found, complete = await sources.offers(known, today) if known else ({}, True)
        return check_offers(account, found, today), complete

    async def ratings() -> tuple[list[Finding], bool]:
        corporate = [h for h in account.holdings if h.known and not h.gov]
        found, complete = await sources.ratings(corporate) if corporate else ({}, True)
        return check_ratings(account, found, profile.min_rating), complete

    async def yields() -> list[Finding]:
        candidates = yield_candidates(account, today)
        if not candidates:
            return []
        own, curve = await asyncio.gather(sources.yields(candidates), sources.ofz_curve(today))
        if not curve:
            raise RuntimeError("нет доходностей ОФЗ для сравнения")
        return check_yields(account, own, curve, today)

    async def radar() -> list[Finding]:
        load = getattr(sources, "credit_radar", None)
        if load is None or not any(h.known and not h.gov and not h.floating for h in account.holdings):
            return []
        from .credit_radar import check_radar

        return check_radar(account, await load(today))

    await run("maturity", lambda: check_maturity(account, today))
    if profile_readable:
        # Срок из поручения не зависит от того, подтверждён ли профиль: поручение дал сам клиент.
        await run("deadline", lambda: check_deadlines(account, declaration, today))
    if profile is None:
        await asyncio.gather(run("offer", offers), run("credit_radar", radar))
        if profile_readable:
            # Профиля нет или он не подтверждён: предложения по нему больше не действуют.
            out.complete.update(PROFILE_KINDS)
        return out

    await run("issuer_limit", lambda: check_issuer_limit(account, float(profile.max_issuer_share_pct)))
    await asyncio.gather(run("offer", offers), run("rating", ratings), run("yield", yields), run("credit_radar", radar))

    if not account.complete:
        # Часть бумаг не опознана: долю ОФЗ и место под лимитом компании точно не посчитать — покупки не предлагаем.
        logger.warning("Monitor buy checks skipped: some holdings have no bond card")
        return out
    # Покупки: сначала доля ОФЗ, затем остальные свободные деньги — одни и те же рубли дважды не предлагаем.
    available = max(Decimal(0), account.cash - reserved)
    limit = float(profile.max_issuer_share_pct)

    async def unfilled() -> list[Finding]:
        """Неисполненные лимитные заявки: докупка по рынку. Эти рубли другим покупкам уже не предлагаем."""
        nonlocal available
        load = getattr(sources, "unfilled_limits", None)
        if load is None:
            return []
        findings = await load(open_events, known or set())
        for finding in findings:
            pending = open_events.get((finding.kind, finding.subject)) if finding.keep else None
            amount = pending.total_buy_rub if pending is not None else sum(a.amount_rub for a in finding.actions)
            available = max(Decimal(0), available - Decimal(str(amount)))
        return findings

    await run("limit_unfilled", unfilled)

    gov_done = False

    async def gov() -> list[Finding]:
        nonlocal available, gov_done
        findings = await gov_check()
        gov_done = True
        return findings

    async def gov_check() -> list[Finding]:
        nonlocal available
        shortfall = gov_shortfall(account, float(profile.min_gov_share_pct))
        if shortfall is None:
            return []
        share, missing = shortfall
        amount = min(max(missing, ONE_BOND_RUB), available)
        legs: list[EventAction] = []
        if amount >= ONE_BOND_RUB:
            existing = open_events.get(("gov_share", "ofz"))
            if existing is not None and existing.actions and _close(existing.basis, amount):
                available -= Decimal(str(existing.total_buy_rub))
                return [Finding(kind="gov_share", subject="ofz", keep=True)]
            legs = fit_legs(await sources.buy_legs(amount, account, gov_only=True), account, limit, amount)
        finding = gov_finding(share, missing, float(profile.min_gov_share_pct), available, legs, amount)
        available -= Decimal(str(sum(a.amount_rub for a in legs)))
        return [finding]

    async def cash() -> list[Finding]:
        if profile.coupon_policy != "reinvest" or available < cash_threshold(account):
            return []
        existing = open_events.get(("cash", "cash"))
        if existing is not None and existing.actions and _close(existing.basis, available):
            return [Finding(kind="cash", subject="cash", keep=True)]
        legs = fit_legs(await sources.buy_legs(available, account, gov_only=False), account, limit, available)
        return [cash_finding(account, available, legs)] if legs else []

    await run("gov_share", gov)
    if gov_done:  # не узнали, сколько нужно на ОФЗ, — остальные деньги пока не распределяем
        await run("cash", cash)
    return out


def _close(basis: float | None, amount: Decimal) -> bool:
    return basis is not None and amount > 0 and abs(Decimal(str(basis)) - amount) <= amount * REBUILD_TOLERANCE


def _reserved_by_basket(settings: Settings, account_id: str) -> Decimal:
    """Рубли под портфель, который клиент собрал и ещё не подтвердил: их второй раз не предлагаем."""
    try:
        basket = BasketStore(settings.basket_path).get()
    except Exception:  # noqa: BLE001
        return Decimal(0)
    if basket is None or basket.account_id != account_id or basket.status not in {"pending", "submitting", "partial", "failed"}:
        return Decimal(0)
    return sum((Decimal(str(leg.amount_rub)) for leg in basket.legs if leg.status != "submitted"), Decimal(0))


async def run_monitor(settings: Settings, account_id: str, *, sources: Any = None,
                      timeout: float = RUN_TIMEOUT, today: date | None = None) -> None:
    """Сверяет счёт с профилем и обновляет ленту агента. MonitorUnavailable — счёт прочитать не удалось.

    Сверки одного счёта идут по очереди; если пришлось ждать чужую и она только что закончилась,
    вторую подряд не запускаем. По истечении timeout в ленту попадает то, что успели проверить.
    """

    store = MonitorStore(settings.monitor_path, settings.order_audit_path)
    key = f"{settings.monitor_path}:{account_id}"
    lock = _run_locks.get(key)
    if lock is None:
        lock = _run_locks[key] = asyncio.Lock()
    waited = lock.locked()
    async with lock:
        if waited:
            checked = store.checked_at(account_id)
            if checked is not None and (utc_now() - checked).total_seconds() < 30:
                return
        profile_readable = True
        try:
            declaration = DeclarationStore(settings.declaration_path).get()
        except Exception:  # noqa: BLE001 — профиль не прочитался: в этот раз только напоминания
            declaration, profile_readable = None, False
        own_sources = sources is None
        if own_sources:
            sources = LiveSources(settings, account_id, declaration)
        out = Collected()
        try:
            async with asyncio.timeout(timeout):
                await collect(sources, declaration, out, today=today, open_events=store.open_events(account_id),
                              reserved=_reserved_by_basket(settings, account_id), profile_readable=profile_readable,
                              known=store.known(account_id))
        except TimeoutError:
            logger.warning("Monitor run timed out, keeping finished checks: %s", sorted(out.complete))
            if out.account is None:
                raise MonitorUnavailable("Счёт прочитать не удалось") from None
        except MonitorUnavailable as exc:
            logger.warning("Monitor run skipped: %s", safe_error_message(exc.__cause__ or exc, settings.t_invest_token))
            raise
        finally:
            if own_sources:
                await sources.aclose()
        store.reconcile(account_id, out.findings, out.complete)

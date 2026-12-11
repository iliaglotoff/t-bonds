"""Детерминированная аналитика портфеля облигаций: купоны, оферты, дюрация, реакция на ставку.

Все числа считает код по данным T-Invest (портфель, события выпуска, цена и
доходность). Модель в этом ответе не участвует, поэтому числа в тексте
совпадают с расчётом.
"""

from __future__ import annotations

import json
import re
import uuid
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any, Callable

from .concurrency import bounded_map
from .source_cache import SourceCache, source_key
from .mcp_gateway import TInvestMCPGateway
from .portfolio_builder import _decode, _float, _money, required_mcp_list

EventSink = Callable[[dict[str, Any]], None]
TAX = 0.13

ANALYTICS_TOPIC = re.compile(
    r"заработ|доход|купон|дюрац|став(?:к|ок)|оферт|чувствител|сколько (я )?получ|выплат|погашен|риск|налог|ндфл"
    r"|earn|income|coupon|duration|rate|yield",
    re.IGNORECASE,
)
ANALYTICS_OBJECT = re.compile(
    r"портфел|мо(и|ей|его|ими?) (облигац|бумаг)|эти(х|ми)? (облигац|бумаг|выпуск)|у меня|по ним|с ними"
    r"|portfolio|my bonds|these bonds",
    re.IGNORECASE,
)
BUILD_WORDS = re.compile(r"собер|сформир|составь|построй|купи|купл|build|assemble", re.IGNORECASE)
# «Сколько купонов я получу?», «какой налог я заплачу?» — про счёт клиента, даже без слова «портфель».
PERSONAL_TOPIC = re.compile(r"купон|налог|ндфл|выплат|оферт|сколько (я )?(получ|заработ)", re.IGNORECASE)
FIRST_PERSON = re.compile(r"(?<![а-яё])(я|мне|мой|моя|мо[её]|мои|моих|моим|моими)(?![а-яё])", re.IGNORECASE)
# «Что такое купон?» — вопрос на объяснение, расчёт по счёту не нужен.
DEFINITION = re.compile(r"что такое|что значит|что это|как работа|как устроен|объясни|чем отлича|расскажи про|what is", re.IGNORECASE)


def is_portfolio_analytics_request(text: str) -> bool:
    text = text or ""
    if BUILD_WORDS.search(text) or DEFINITION.search(text):
        return False
    account_event = re.fullmatch(
        r"\s*(?:(?:покажи|какая|какие|какой|когда)\s+)?ближайш\w*\s+"
        r"(?:купон\w*|выплат\w*|оферт\w*|погашен\w*)[.?!\s]*", text, re.IGNORECASE,
    )
    rate_scenario = re.search(r"ставк\w*.*(?:процентн\w* пункт|п\.\s*п\.).*по облигаци", text, re.I | re.S)
    return bool(account_event or rate_scenario or (ANALYTICS_TOPIC.search(text) and ANALYTICS_OBJECT.search(text))
                or (PERSONAL_TOPIC.search(text) and FIRST_PERSON.search(text)))


@dataclass
class BondFacts:
    name: str
    instrument_id: str
    quantity: int
    nominal: float
    price_pct: float
    aci: float
    ytm_pct: float | None
    maturity: date | None
    floating: bool
    coupons: list[tuple[date, float, bool]] = field(default_factory=list)  # дата, сумма на бумагу, оценка?
    offer: tuple[date, str] | None = None  # ближайшая оферта: дата, вид
    issuer_call: bool = False  # оферта — право эмитента погасить досрочно
    unknown_coupon_dates: list[date] = field(default_factory=list)

    @property
    def dirty_price(self) -> float:
        return self.price_pct / 100 * self.nominal + self.aci

    @property
    def value(self) -> float:
        return self.dirty_price * self.quantity

    @property
    def horizon(self) -> date | None:
        """Дата, до которой считаем дюрацию: ближайшая оферта или погашение."""
        if self.offer:
            return self.offer[0]
        return self.maturity


def _date(value: Any) -> date | None:
    try:
        return date.fromisoformat(str(value)[:10])
    except (TypeError, ValueError):
        return None


def _duration(b: BondFacts, today: date) -> tuple[float | None, float | None]:
    """Дюрация Маколея и модифицированная, в годах, до оферты или погашения."""

    horizon = b.horizon
    if horizon is None or b.ytm_pct is None or horizon <= today:
        return None, None
    y = b.ytm_pct / 100
    flows = [(d, amount) for d, amount, _ in b.coupons if today < d <= horizon]
    flows.append((horizon, b.nominal))
    pv_total = weighted = 0.0
    for d, amount in flows:
        t = (d - today).days / 365.25
        pv = amount / (1 + y) ** t
        pv_total += pv
        weighted += t * pv
    if pv_total <= 0:
        return None, None
    macaulay = weighted / pv_total
    return macaulay, macaulay / (1 + y)


_reminder_catalog = SourceCache()


async def _collect(gateway: TInvestMCPGateway, sink: EventSink | None, *,
                   reminder_days: int | None = None) -> tuple[list[BondFacts], float]:
    raw = await gateway.call("invest_get_portfolio", {"responseView": ["FULL"]})
    portfolio = _decode(raw)
    cash = float(_money(portfolio.get("totalAmountCurrencies")))
    positions = [
        p for p in required_mcp_list(raw, "positions")
        if isinstance(p, dict) and str(p.get("ticker", "")).startswith(("RU", "SU")) and p.get("classCode") not in {"CETS"}
    ]
    if sink:
        sink({"id": f"pa-portfolio-{uuid.uuid4().hex}", "tool": "invest_get_portfolio", "label": "Портфель на счёте",
              "status": "done", "detail": f"Облигаций в портфеле: {len(positions)}", "preview": None, "url": None})
    if not positions:
        return [], cash
    ids = [f"{p['ticker']}_{p['classCode']}" for p in positions]
    market: dict[str, dict[str, float | None]] = {}
    if reminder_days is None:
        data = _decode(await gateway.call("invest_get_market_values", {"instrumentId": ids}))
        for inst in data.get("instruments") or []:
            values = {str(v.get("type")): _float((v.get("value") or {}).get("value")) for v in inst.get("values") or [] if isinstance(v, dict)}
            market[f"{inst.get('ticker')}_{inst.get('classCode')}"] = {
                "price": values.get("INSTRUMENT_VALUE_LAST_PRICE"), "yield": values.get("INSTRUMENT_VALUE_YIELD"),
            }

    today = date.today()
    end = today + timedelta(days=365 * 15 if reminder_days is None else reminder_days)
    async def load(position):
        p, iid = position

        async def card():
            return (_decode(await gateway.call("invest_get_bond", {
                "instrumentId": p["ticker"], "classCode": p["classCode"], "idType": "INSTRUMENT_ID_TYPE_TICKER",
                "responseView": ["FULL"],
            })).get("instrument") or {})

        if reminder_days is not None and p.get("name") and p.get("maturityDate"):
            bond = p
        elif reminder_days is not None and isinstance(gateway, TInvestMCPGateway):
            async def metadata():
                instrument = await card()
                return {k: instrument.get(k) for k in ("name", "maturityDate")}
            bond = await _reminder_catalog.get_or_load(
                source_key("reminder-bond", gateway.url, gateway.token, iid), metadata, ttl=86400,
                cacheable=lambda data: bool(data.get("name") and _date(data.get("maturityDate"))))
        else:
            bond = await card()
        events = required_mcp_list(await gateway.call("invest_get_bond_events", {
            "instrumentId": iid, "from": f"{today.isoformat()}T00:00:00Z",
            "to": f"{end.isoformat()}T23:59:59.999999Z", "responseView": ["FULL"],
        }), "events")
        m = market.get(iid) or {}
        b = BondFacts(
            name=str(bond.get("name") or p["ticker"]), instrument_id=iid,
            quantity=int(float(_money(p.get("quantity")))), nominal=float(_money(bond.get("nominal")) or 1000),
            price_pct=float(m.get("price") or 100), aci=float(_money(bond.get("aciValue"))),
            ytm_pct=m.get("yield"), maturity=_date(bond.get("maturityDate")),
            floating=bool(bond.get("floatingCouponFlag")),
        )
        last_known = 0.0
        seen: set[tuple[str, str]] = set()
        for e in sorted(events, key=lambda e: str(e.get("payDate") or e.get("eventDate"))):
            key = (str(e.get("eventType")), str(e.get("eventDate")), str(e.get("operationType")))
            if key in seen:
                continue
            seen.add(key)
            pay = _date(e.get("payDate") or e.get("eventDate"))
            if pay is None or pay < today:
                continue
            if e.get("eventType") == "EVENT_TYPE_CPN":
                amount = float(_money(e.get("payOneBond")))
                if amount > 0:
                    last_known = amount
                    b.coupons.append((pay, amount, False))
                elif last_known > 0:
                    b.coupons.append((pay, last_known, True))
                else:
                    b.unknown_coupon_dates.append(pay)
            elif e.get("eventType") == "EVENT_TYPE_CALL":
                when = _date(e.get("eventDate")) or pay
                if reminder_days is not None and not today <= when <= end:
                    continue
                issuer_call = str(e.get("operationType")) != "O"
                # На одну дату брокер может вернуть и колл, и пут: право владельца важнее, его нельзя пропустить.
                if b.offer is None or when < b.offer[0] or (when == b.offer[0] and b.issuer_call and not issuer_call):
                    b.issuer_call = issuer_call
                    kind = "досрочное погашение по решению эмитента" if issuer_call else "выкуп по требованию владельцев"
                    b.offer = (when, kind)
        if sink:
            sink({"id": f"pa-events-{uuid.uuid4().hex}", "tool": "invest_get_bond_events", "label": "Купоны и оферты",
                  "status": "done", "detail": f"{b.name} · купонов: {len(b.coupons)}"
                  + (f" · оферта {b.offer[0].strftime('%d.%m.%Y')}" if b.offer else ""), "preview": None, "url": None})
        return b

    rows = zip(positions, ids)
    facts = await bounded_map(load, rows, limit=4) if reminder_days is not None else [await load(row) for row in rows]
    return facts, cash


def _rub(x: float) -> str:
    return f"{x:,.0f}".replace(",", " ") + " ₽"


def _pct(x: float, digits: int = 1) -> str:
    return f"{x:.{digits}f}".replace(".", ",") + "%"


def _in_days(n: int) -> str:
    if n <= 0:
        return "сегодня"
    if n == 1:
        return "завтра"
    word = "день" if n % 10 == 1 and n % 100 != 11 else "дня" if n % 10 in (2, 3, 4) and n % 100 not in (12, 13, 14) else "дней"
    return f"через {n} {word}"


async def analyze_portfolio(
    *, gateway: TInvestMCPGateway, question: str, event_sink: EventSink | None
) -> tuple[str, dict[str, Any] | None]:
    today = date.today()
    year = today + timedelta(days=365)
    facts, cash = await _collect(gateway, event_sink)
    if not facts:
        return "В портфеле выбранного счёта нет облигаций. Соберите портфель — и я посчитаю купоны, оферты и дюрацию.", None

    rows: list[list[str]] = []
    total_value = total_coupons = total_drop = weighted_d = called_cut = 0.0
    estimated = False
    for b in facts:
        cpn = sum(a for d, a, _ in b.coupons if d <= year) * b.quantity
        if b.issuer_call and b.offer and b.offer[0] <= year:
            called_cut += sum(a for d, a, _ in b.coupons if b.offer[0] < d <= year) * b.quantity
        estimated |= any(est for d, _, est in b.coupons if d <= year)
        mac, mod = _duration(b, today)
        delta = (mod or 0) * 0.01 * b.value
        total_value += b.value
        total_coupons += cpn
        total_drop += delta
        weighted_d += (mod or 0) * b.value
        rows.append([
            b.name, str(b.quantity), f"{b.value:,.0f}".replace(",", " "),
            f"{cpn:,.0f}".replace(",", " "), f"{cpn * (1 - TAX):,.0f}".replace(",", " "),
            b.offer[0].strftime("%d.%m.%Y") if b.offer else "нет",
            f"{mac:.2f}" if mac is not None else "—",
            f"+{delta:,.0f}".replace(",", " ") if delta else "—",
        ])
    avg_mod = weighted_d / total_value if total_value else 0
    after_tax = total_coupons * (1 - TAX)

    # Отвечаем на заданный вопрос; состав по выпускам — в таблице под ответом.
    q = question.lower()
    ask_rate = bool(re.search(r"став(?:к|ок)|rate|дюрац|чувствител", q))
    ask_tax = bool(re.search(r"налог|ндфл|tax", q))
    ask_offer = bool(re.search(r"оферт|offer", q))
    ask_maturity = bool(re.search(r"погашен|гасит|maturity", q))
    ask_yield = bool(re.search(r"доходност|yield", q)) and not re.search(r"купон", q)
    ask_risk = bool(re.search(r"риск|опасн|ненад[её]жн|слаб", q)) and not ask_rate
    ask_income = bool(re.search(r"заработ|доход|купон|получ|выплат|earn|income|coupon", q)) and not (ask_yield or ask_risk)
    if not (ask_rate or ask_tax or ask_offer or ask_income or ask_maturity or ask_yield or ask_risk):
        ask_income = True
    soon = sorted((b for b in facts if b.offer and b.offer[0] <= year), key=lambda b: b.offer[0])
    period = re.search(r"(\d{1,2})\s*мес", q)
    period_months = int(period.group(1)) if period and 0 < int(period.group(1)) < 12 else None
    lines: list[str] = []
    if ask_yield:
        priced = [b for b in facts if b.ytm_pct is not None and 0 < b.ytm_pct <= 60 and not b.floating]
        base = sum(b.value for b in priced)
        if base > 0:
            avg = sum(b.ytm_pct * b.value for b in priced) / base
            lines.append(f"Доходность портфеля к погашению — {_pct(avg, 1)} годовых: средняя по выпускам, взвешенная по стоимости.")
            if ask_tax:
                lines.append(f"После НДФЛ 13% — около {_pct(avg * (1 - TAX), 1)} годовых: налог берут и с купонов, "
                             "и с дохода от погашения выше цены покупки.")
            share = base / total_value * 100 if total_value else 0
            if share < 99.5:
                lines.append(f"Посчитана по {len(priced)} из {len(facts)} выпусков ({_pct(share, 0)} стоимости облигаций): "
                             "по флоатерам и бумагам без котировки доходность не публикуется.")
        # С вопросом о налоге те же купоны и НДФЛ назовёт налоговый блок ниже — без повтора.
        if total_coupons > 0 and not ask_tax:
            lines.append(f"Купонами за ближайшие 12 месяцев придёт {_rub(total_coupons)}, после НДФЛ — {_rub(after_tax)}.")
    if ask_risk:
        gov = [b.ytm_pct for b in facts if b.name.upper().startswith("ОФЗ") and b.ytm_pct and not b.floating]
        base = sorted(gov)[len(gov) // 2] if gov else None
        corp = [b for b in facts if not b.name.upper().startswith("ОФЗ") and b.ytm_pct and 0 < b.ytm_pct <= 60 and not b.floating]
        if not corp:
            lines.append("В портфеле только ОФЗ — кредитного риска компаний нет; остаётся риск цены при росте ставок.")
        else:
            ranked = sorted(corp, key=lambda b: b.ytm_pct, reverse=True)
            top = ranked[0]
            spread = f" — на {_pct(top.ytm_pct - base, 1).replace('%', ' п.п.')} выше ОФЗ" if base else ""
            lines.append(f"Самая рискованная по оценке рынка — {top.name}: доходность {_pct(top.ytm_pct, 1)}{spread}, "
                         f"доля {_pct(top.value / (total_value + cash) * 100, 1)} счёта. Чем выше доходность к ОФЗ, тем выше риск, который закладывает рынок.")
            if len(ranked) > 1:
                lines.append("Дальше: " + "; ".join(f"{b.name} — {_pct(b.ytm_pct, 1)}" for b in ranked[1:3]) + ".")
    if ask_maturity:
        dated = sorted((b for b in facts if b.maturity and b.maturity > today), key=lambda b: b.maturity)
        if dated:
            first = dated[0]
            lines.append(f"Ближайшее погашение — {first.name}, {first.maturity.strftime('%d.%m.%Y')} "
                         f"({_in_days((first.maturity - today).days)}): вернётся {_rub(first.nominal * first.quantity)} номинала.")
            if len(dated) > 1 and (dated[1].maturity - today).days <= 365:
                lines.append("Дальше в течение года: " + "; ".join(
                    f"{b.name} — {b.maturity.strftime('%d.%m.%Y')}" for b in dated[1:4] if (b.maturity - today).days <= 365) + ".")
            if not ask_offer and soon and soon[0].offer[0] < first.maturity:
                o = soon[0]
                lines.append(f"Раньше может быть оферта: {o.name} — {o.offer[0].strftime('%d.%m.%Y')}, {o.offer[1]}.")
        else:
            lines.append("Дат погашения по бумагам на счёте T‑Invest не вернул.")
    if ask_offer:
        if soon:
            first = soon[0]
            lines.append(f"Ближайшая оферта — {first.name}, {first.offer[0].strftime('%d.%m.%Y')} "
                         f"({_in_days((first.offer[0] - today).days)}): {first.offer[1]}.")
            lines.append("Решение за эмитентом: если он погасит выпуск, деньги вернутся на счёт по номиналу."
                         if first.issuer_call else
                         "После оферты купон могут изменить; если он не устроит, бумаги можно предъявить к выкупу по номиналу.")
            if len(soon) > 1:
                lines.append("Дальше в течение года: "
                             + "; ".join(f"{b.name} — {b.offer[0].strftime('%d.%m.%Y')}" for b in soon[1:]) + ".")
        else:
            lines.append("В ближайший год оферт по вашим бумагам нет.")
    if ask_rate:
        lines.append(
            f"Если ставки на рынке снизятся на 1 п.п., портфель подорожает примерно на {_rub(total_drop)} "
            f"(+{_pct(avg_mod, 2)} от {_rub(total_value)}); при росте на 1 п.п. — подешевеет примерно на столько же.")
        lines.append(
            f"Чувствительность {'небольшая' if avg_mod < 1.5 else 'заметная'}: средняя дюрация "
            f"{str(round(avg_mod, 2)).replace('.', ',')} года, считаю её до ближайшей оферты.")
        if "ключев" in q:
            try:
                from .key_rate import current_key_rate

                rate = await current_key_rate()
                lines.append(
                    f"Ключевая ставка Банка России на {rate.date} — "
                    f"{str(rate.value).replace('.', ',')}%: {rate.source_url}"
                )
            except Exception:  # noqa: BLE001 — основной расчёт портфеля остаётся полезным
                lines.append("Не удалось обновить ключевую ставку с сайта Банка России; повторите позже.")
    if ask_tax and not ask_rate:
        lines.append(
            f"С купонов за ближайшие 12 месяцев удержат около {_rub(total_coupons * TAX)} НДФЛ по ставке 13%: "
            f"начислят {_rub(total_coupons)}, на счёт придёт {_rub(after_tax)}.")
        lines.append("Налог удерживает брокер при выплате. Если доход по ценным бумагам за год больше 2,4 млн ₽, "
                     "с превышения ставка 15%.")
    elif ask_income and not period and re.search(r"когда|календар|(?:ближайш|следующ)\w*\s+(?:купон|выплат)", q):
        payments = [(d, b.name, f"{'около ' if est else ''}{_rub(a * b.quantity)} до налога")
                    for b in facts for d, a, est in b.coupons if d >= today]
        payments.extend((d, b.name, "сумма пока неизвестна") for b in facts for d in b.unknown_coupon_dates if d >= today)
        if payments:
            lines.append("Ближайшие купоны:")
            lines.extend(f"• {d:%d.%m.%Y} — {name}, {amount}" for d, name, amount in sorted(payments)[:8])
        else:
            lines.append("В доступном календаре нет дат предстоящих купонных выплат.")
    elif ask_income and period_months:
        end = today + timedelta(days=round(period_months * 30.4375))
        payments = sorted((d, a * b.quantity, b.name) for b in facts for d, a, _ in b.coupons if d <= end)
        estimated = any(est for b in facts for d, _, est in b.coupons if d <= end)
        total = sum(amount for _, amount, _ in payments)
        word = "месяц" if period_months % 10 == 1 and period_months != 11 else "месяца" if period_months in (2, 3, 4) else "месяцев"
        lines.append(f"За ближайшие {period_months} {word} купонами придёт {_rub(total)}, после НДФЛ 13% — {_rub(total * (1 - TAX))}.")
        if payments:
            lines.append("Ближайшие выплаты: " + "; ".join(
                f"{d.strftime('%d.%m.%Y')} {name} {_rub(amount)}" for d, amount, name in payments[:8]) + ".")
    elif ask_income:
        lines.append(
            f"За ближайшие 12 месяцев купонами придёт {_rub(total_coupons)}, после НДФЛ 13% — {_rub(after_tax)}. "
            f"Это {_pct(after_tax / total_value * 100)} годовых к текущей стоимости {_rub(total_value)}.")
        if called_cut > 0:
            low = (total_coupons - called_cut) * (1 - TAX)
            lines.append(f"Если эмитент досрочно погасит выпуск, купонов после этой даты не будет: "
                         f"тогда за год придёт {_rub(low)} после налога, а номинал вернётся на счёт.")
    if (ask_tax or ask_income) and estimated:
        lines.append("Часть будущих купонов ещё не объявлена — для них взят последний известный купон.")
    if not (ask_offer or ask_maturity) and soon and (soon[0].offer[0] - today).days <= 30:
        first = soon[0]
        lines.append(f"Скоро оферта: {first.name} — {first.offer[0].strftime('%d.%m.%Y')}, "
                     f"{_in_days((first.offer[0] - today).days)}.")

    table = {
        "title": "Купоны, оферты и чувствительность портфеля",
        "columns": ["Выпуск", "Штук", "Стоимость, ₽", "Купоны за 12 мес, ₽", "После налога, ₽",
                    "Ближайшая оферта", "Дюрация, лет", "При −1 п.п. ставки, ₽"],
        "rows": rows,
    }
    return "\n".join(lines), table


ISSUER_SHARE = re.compile(
    r"дол[яиюе]\w*\s+(?:по\s+)?(?:эмитент|компани)|эмитент\w*.{0,30}дол|концентрац|"
    r"(?:превыш|наруш)\w*.{0,40}лимит|лимит\w*.{0,30}(?:эмитент|компани)",
    re.IGNORECASE,
)


def is_issuer_share_request(text: str) -> bool:
    """«Покажи доли эмитентов», «есть ли превышение лимита на эмитента» — вопрос о счёте, не поручение."""

    text = text or ""
    return bool(ISSUER_SHARE.search(text)) and not re.search(
        r"(?<![а-яё])(поменя|измени|установ|постав|сделай|снизь|увелич|купи|продай|собер)", text, re.IGNORECASE)


def _issuer(name: str) -> str:
    from .portfolio_builder import _issuer as issuer_of
    return "ОФЗ" if name.upper().startswith("ОФЗ") else issuer_of(name)


async def issuer_shares(*, gateway: TInvestMCPGateway, limit_pct: float | None,
                        event_sink: EventSink | None) -> tuple[str, dict[str, Any] | None]:
    """Доли эмитентов в счёте и сравнение с лимитом на одну компанию; ОФЗ — одной строкой, лимит на них не действует."""

    facts, cash = await _collect(gateway, event_sink)
    if not facts:
        return "На счёте нет облигаций — долей эмитентов пока нет.", None
    total = sum(b.value for b in facts) + cash
    by_issuer: dict[str, float] = {}
    for b in facts:
        key = _issuer(b.name)
        by_issuer[key] = by_issuer.get(key, 0.0) + b.value
    ranked = sorted(by_issuer.items(), key=lambda kv: kv[1], reverse=True)
    rows = [[name if name != "ОФЗ" else "ОФЗ (государство)", f"{value:,.0f}".replace(",", " "), _pct(value / total * 100, 1)]
            for name, value in ranked]
    if cash > 0:
        rows.append(["Свободные рубли", f"{cash:,.0f}".replace(",", " "), _pct(cash / total * 100, 1)])
    companies = [(n, v) for n, v in ranked if n != "ОФЗ"]
    gov = by_issuer.get("ОФЗ", 0.0)
    lines: list[str] = []
    if limit_pct is not None:
        over = [(n, v) for n, v in companies if v / total * 100 > limit_pct + 0.05]
        if over:
            lines.append(f"Лимит {_pct(limit_pct, 0)} на одну компанию превышен: "
                         + "; ".join(f"{n} — {_pct(v / total * 100, 1)}" for n, v in over) + ".")
            lines.append("Чтобы вернуть долю в лимит, напишите «Предложи ребалансировку» — подготовлю продажу для подтверждения.")
        elif companies:
            n, v = companies[0]
            lines.append(f"Превышения нет: больше всего у компании {n} — {_pct(v / total * 100, 1)} счёта при лимите {_pct(limit_pct, 0)}.")
        else:
            lines.append("Превышения нет: облигаций компаний на счёте нет.")
    elif companies:
        n, v = companies[0]
        lines.append(f"Крупнейшая компания — {n}: {_pct(v / total * 100, 1)} счёта.")
    if gov:
        lines.append(f"ОФЗ — {_pct(gov / total * 100, 1)} счёта; на государственные бумаги лимит на компанию не действует.")
    lines.append(f"Всего эмитентов: {len(ranked)}.")
    table = {"title": "Доли эмитентов", "columns": ["Эмитент", "Стоимость, ₽", "Доля счёта"], "rows": rows}
    return " ".join(lines), table


def is_profile_compliance_request(text: str) -> bool:
    """«Проверь портфель на соответствие профилю» — сверка счёта с рейтингом и лимитом на компанию из профиля."""

    text = text or ""
    return bool(re.search(r"соответств\w*\s+(?:\w+\s+){0,3}(?:профил|правил|деклараци)"
                          r"|(?:проверь|сверь|проверить|сверить)\w*[^.?!]{0,40}(?:профил|правил\w*\s+инвест|деклараци)",
                          text, re.I)) and not re.search(
        r"(?<![а-яё])(поменя|измени|установ|постав|сделай|купи|продай|собер)", text, re.I)


def is_rating_gap_request(text: str) -> bool:
    return bool(re.search(r"рейтинг", text or "", re.I) and re.search(r"ниже|не\s+соответ|не\s+подход", text or "", re.I)
                and re.search(r"профил|у меня|мо[иех]|портфел|сч[её]т", text or "", re.I))


def _issuer_query(name: str) -> str:
    """Название эмитента без серии: реестр Банка России ищет по названию, а не по ISIN."""

    skip = {"БО", "ГК", "ХК", "ПАО", "АО", "ООО", "ПБО"}
    words = [w for w in name.split() if not re.search(r"\d", w) and w.upper() not in skip and not w.upper().startswith("БО-")]
    return " ".join(words) or name


def pick_rating(matches: list[Any], issuer: str, isin: str) -> dict[str, Any]:
    """Действующий рейтинг: сначала выпуска, затем эмитента, затем других его выпусков; из агентств — самый низкий."""

    from .bond_research import _rating_score
    from .order_identity import _name

    def day(row: dict[str, Any]) -> date:
        try:
            return datetime.strptime(str(row.get("date", "")), "%d.%m.%Y").date()
        except ValueError:
            return date.min

    def current(group: list[dict[str, Any]]) -> list[dict[str, Any]]:
        latest = {(row.get("agency"), row.get("isin", "")): row for row in sorted(group, key=day)}
        return [row for row in latest.values() if _rating_score(str(row.get("rating", ""))) > -100]

    stem = _name(issuer)
    own = [m for m in matches if isinstance(m, dict)
           and stem in _name(f"{m.get('object_name', '')} {m.get('subject_name', '')}")]
    for tier in ([m for m in own if m.get("isin") == isin], [m for m in own if not m.get("isin")], own):
        found = current(tier)
        if found:
            return min(found, key=lambda row: _rating_score(str(row.get("rating", ""))))
    return {}


async def rating_gaps(*, gateway: TInvestMCPGateway, knowledge: Any, declaration: Any,
                      event_sink: EventSink | None) -> tuple[str, dict[str, Any] | None]:
    """Сверка бумаг счёта с минимальным рейтингом профиля по тому же источнику, что и подбор."""

    from .bond_research import _rating_score
    from .concurrency import bounded_map

    floor = declaration.min_rating if declaration else "A-"
    facts, _ = await _collect(gateway, event_sink)
    companies = [b for b in facts if not b.name.upper().startswith("ОФЗ")]
    if not companies:
        return "Облигаций компаний на счёте нет, сравнивать с рейтингом профиля нечего.", None

    async def rating_of(b: BondFacts) -> dict[str, Any]:
        issuer = _issuer_query(b.name)
        try:
            payload = json.loads(await knowledge.call("lookup_credit_ratings", {"query": issuer}))
        except Exception:  # noqa: BLE001 — без подтверждения бумага идёт в группу без рейтинга
            return {}
        return pick_rating(payload.get("matches") or [], issuer, b.instrument_id.rsplit("_", 1)[0])

    found = await bounded_map(rating_of, companies)
    below, unknown, rows = [], [], []
    for b, rating in zip(companies, found):
        value = str(rating.get("rating", ""))
        score = _rating_score(value)
        status = "нет подтверждённого рейтинга" if score == -100 else "ниже профиля" if score < _rating_score(floor) else "соответствует"
        if score == -100:
            unknown.append(b.name)
        elif status == "ниже профиля":
            below.append(f"{b.name} ({value})")
        other_issue = rating.get("isin") and rating.get("isin") != b.instrument_id.rsplit("_", 1)[0]
        rows.append([b.name, (value or "—") + (" · другой выпуск эмитента" if other_issue else ""),
                     str(rating.get("agency", "")) or "—", str(rating.get("date", "")) or "—", status])
    lines = [("Ниже рейтинга профиля " + floor + ": " + ", ".join(below) + ".") if below
             else f"Подтверждённых рейтингов ниже {floor} на счёте нет."]
    if unknown:
        lines.append("Нет подтверждённого действующего рейтинга: " + ", ".join(unknown) + ".")
    lines.append(f"Проверено выпусков компаний: {len(companies)}, ОФЗ в проверку не входят.")
    return " ".join(lines), {"title": "Рейтинги бумаг на счёте", "columns": ["Выпуск", "Рейтинг", "Агентство", "Дата", "Статус"], "rows": rows}


def horizon_end(today: date, months: int) -> date:
    """Последний день горизонта: тот же день месяца через months месяцев (31 января + 1 мес. → 28/29 февраля)."""

    year, month = divmod(today.month - 1 + months, 12)
    year, month = today.year + year, month + 1
    for day in (today.day, 30, 29, 28):
        try:
            return date(year, month, day)
        except ValueError:
            continue
    return date(year, month, 28)


def profile_structure(facts: list[BondFacts], declaration: Any, today: date) -> str:
    """Число выпусков и срок бумаг против профиля. Ручной тест 3 декабря 2026: сверка проверяла только рейтинг
    и доли компаний, а 5 выпусков при минимуме 10 и бумаги дольше горизонта не замечала."""

    if not facts:
        return "Облигаций на счёте нет."
    lines = []
    count, need = len(facts), int(getattr(declaration, "min_issues", 0) or 0)
    if need and count < need:
        lines.append(f"Выпусков {count}, в профиле — от {need}: не хватает {need - count}.")
    else:
        lines.append(f"Выпусков {count}" + (f", в профиле — от {need}: соответствует." if need else "."))
    months = int(getattr(declaration, "horizon_months", 0) or 0)
    if months:
        end = horizon_end(today, months)
        late = []
        for b in facts:
            # Оферта по требованию держателя позволяет выйти раньше погашения; право эмитента — нет.
            exit_day = b.offer[0] if b.offer and not b.issuer_call else b.maturity
            if exit_day and exit_day > end:
                late.append(f"{b.name} ({exit_day.strftime('%d.%m.%Y')})")
        if late:
            lines.append(f"Горизонт {months} мес. — до {end.strftime('%d.%m.%Y')}. Погашаются позже: " + ", ".join(late) + ".")
        else:
            lines.append(f"Все выпуски погашаются в пределах горизонта {months} мес. (до {end.strftime('%d.%m.%Y')}).")
    return " ".join(lines)


async def profile_terms(*, gateway: TInvestMCPGateway, declaration: Any, event_sink: EventSink | None) -> str:
    facts, _ = await _collect(gateway, event_sink)
    return profile_structure(facts, declaration, datetime.now().date())


REMINDER_DAYS = 30


async def portfolio_reminders(gateway: TInvestMCPGateway, days: int = REMINDER_DAYS) -> list[dict[str, Any]]:
    """Оферты и погашения по бумагам в портфеле на ближайшие дни — для пушей и сообщений агента."""

    today = date.today()
    facts, _ = await _collect(gateway, None, reminder_days=days)
    reminders: list[dict[str, Any]] = []
    for b in facts:
        events: list[tuple[date, str]] = []
        if b.offer:
            events.append((b.offer[0], "issuer_call" if b.issuer_call else "put_offer"))
        if b.maturity:
            events.append((b.maturity, "maturity"))
        for when, kind in events:
            left = (when - today).days
            if not 0 <= left <= days:
                continue
            day = when.strftime("%d.%m")
            in_days = "сегодня" if left == 0 else f"через {left} дн."
            if kind == "put_offer":
                title = f"Оферта по {b.name} {in_days}"
                text = (f"{day} можно предъявить {b.quantity} шт. к выкупу по номиналу. После оферты купон могут понизить — "
                        "если новый купон не устроит, выгоднее предъявить бумаги.")
            elif kind == "issuer_call":
                title = f"{b.name}: эмитент может погасить выпуск {in_days}"
                text = (f"{day} эмитент вправе досрочно погасить {b.quantity} шт. по номиналу. Если погасит, деньги вернутся "
                        "на счёт — подскажу, куда их переложить.")
            else:
                title = f"Погашение {b.name} {in_days}"
                text = f"{day} выпуск погашается: {b.quantity} шт. вернутся деньгами по номиналу."
            reminders.append({
                "id": f"{kind}:{b.instrument_id}:{when.isoformat()}", "date": when.isoformat(), "days_left": left,
                "kind": kind, "instrument_id": b.instrument_id, "name": b.name, "quantity": b.quantity,
                "title": title, "text": text, "action": "Что делать с офертой по моим облигациям?"
                if kind != "maturity" else "Куда переложить деньги после погашения моих облигаций?",
            })
    return sorted(reminders, key=lambda r: r["days_left"])

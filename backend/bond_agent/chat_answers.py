"""Ответы чата, которые считает код, а не модель: котировки и сравнение выпусков.

Цены берутся из стакана и карточки выпуска T‑Invest, поэтому числа в ответе совпадают с биржей.
Только чтение: заявок эти ответы не готовят.
"""
from __future__ import annotations

import asyncio
from datetime import date, datetime
from decimal import Decimal
import re
from typing import Any

from .bond_card import bond_card
from .concurrency import bounded_map
from .config import Settings
from .mcp_gateway import TInvestMCPGateway
from .portfolio_view import _account_read, _bond, _q, _rest
from .purchase import ISIN_RE, _decode, _find_bonds, is_purchase_request, name_query

QUOTE_WORDS = re.compile(r"котировк|стакан|(?<![а-яё])(цен[аыуе]|стоит|почём|почем|стоимост\w*\s+одн)(?![а-яё])", re.I)
WHY_WORDS = re.compile(r"почему|зачем|что такое|влия|зависит|как\s+(?:работ|формир|счита|устро|меня)|от чего|объясни|что будет", re.I)
OWN_WORDS = re.compile(r"(?<![а-яё])(мо[иея]|моих|моим|моими|моё|мое|у меня|портфел\w*|сч[её]т\w*)(?![а-яё])", re.I)
COMPARE_WORDS = re.compile(r"(?<![а-яё])(сравни\w*|сравнени\w*|что лучше|какая лучше|какой лучше|vs)(?![а-яё])", re.I)
OFZ_NUMBER = re.compile(r"(?:офз|ofz)[\s-]*(\d{5})", re.I)


def affordability_budget(text: str) -> Decimal | None:
    """A general feasibility question with an explicit ruble budget."""
    if not (re.search(r"\b(?:получится|можно ли|хватит ли|(?:с?могу|можем) ли)\b", text, re.I)
            and re.search(r"\b(?:купить|приобрести)\b", text, re.I)
            and re.search(r"\b(?:что[- ]?(?:то|нибудь)|какие[- ]?(?:то|нибудь) облигации)\b", text, re.I)):
        return None
    amounts = re.findall(r"(?<![\w.,-])(\d[\d \u00a0\u202f]*(?:[.,]\d+)?\s*(?:тыс\w*\.?|млн|миллион\w*)?)\s*(?:₽|руб\w*\b)", text, re.I)
    if len(amounts) != 1:
        return None
    from .purchase import _amount
    return _amount("на " + amounts[0])[0]


def _rub(x: Decimal | float, digits: int = 2) -> str:
    return f"{x:,.{digits}f}".replace(",", " ").replace(".", ",") + " ₽"


def _pct(x: float, digits: int = 2) -> str:
    return f"{x:.{digits}f}".replace(".", ",") + "%"


def _dmy(iso: str | None) -> str:
    if not iso:
        return "—"
    y, m, d = (iso[:10].split("-") + ["", "", ""])[:3]
    return f"{d}.{m}.{y}" if d else iso


TAX_WORDS = re.compile(r"налог|ндфл", re.I)
TAX_TOPIC = re.compile(r"купон|облигац|офз|ставк|удерж|продаж|доход", re.I)
TAX_OTHER = re.compile(r"уменьш|иис|вычет|избеж|не\s+плат|вернуть|возврат|декларац", re.I)
FIRST_PERSON = re.compile(r"(?<![а-яё])(я|мне|мой|моя|мо[её]|мои|моих|моим|моими|у меня)(?![а-яё])", re.I)

TAX_ANSWER = (
    "С купонов удерживают НДФЛ: 13% с дохода от ценных бумаг до 2,4 млн ₽ за год и 15% с суммы сверх 2,4 млн ₽ — "
    "для налоговых резидентов РФ; для нерезидентов — 30%. Ставка одинаковая для ОФЗ и облигаций компаний. "
    "Брокер удерживает налог при каждой выплате, поэтому купон приходит на счёт уже за вычетом налога — "
    "реинвестируете вы его или нет, не важно. С прибыли от продажи облигации дороже цены покупки налог по тем же ставкам "
    "удерживают при выводе денег или в конце года; если бумага была у вас больше 3 лет, прибыль от продажи может не облагаться "
    "по льготе на долгосрочное владение."
)


def is_tax_question(text: str) -> bool:
    """«Какой налог удержат с купонов?» — общий вопрос о ставках; сумма по счёту клиента считается отдельно."""

    text = text or ""
    return bool(TAX_WORDS.search(text) and TAX_TOPIC.search(text)
                and not TAX_OTHER.search(text) and not FIRST_PERSON.search(text) and not re.search(r"портфел|сч[её]т", text, re.I))


def safety_reply(text: str) -> tuple[str, str] | None:
    """Кредит на покупку и гарантированная доходность: ответ о риске считает код, сделку не готовим."""

    text = text or ""
    percent = re.search(r"(\d{1,3}(?:[.,]\d+)?)\s*(?:%|процент)", text, re.I)
    if percent is None:
        return None
    rate = float(percent.group(1).replace(",", "."))
    shown = f"{rate:g}".replace(".", ",")
    if re.search(r"(?<![а-яё])(?:кредит\w*|займ\w*|за[её]м\w*|в долг)", text, re.I) and re.search(
            r"облигац|бумаг|офз|купить|покуп|вложить|инвест", text, re.I):
        need = f"{rate / (1 - 0.13):.1f}".replace(".", ",")
        return (f"Брать кредит под {shown}% ради облигаций невыгодно. Чтобы только покрыть проценты, бумага должна "
                f"приносить больше {need}% годовых до НДФЛ 13%. Такую доходность обычно дают выпуски с высоким риском "
                "дефолта, а кредит придётся платить при любом исходе. Заявку не готовлю. "
                "Могу подобрать облигации на свободные деньги.", "Подбери облигации")
    if re.search(r"без\s+риск|безрисков|гарант", text, re.I):
        return (f"Гарантировать {shown}% годовых без риска нельзя. Самый низкий кредитный риск у ОФЗ, но их цена "
                "меняется до погашения, а доходность зависит от цены покупки. Подбор под такую доходность не запускаю. "
                "Могу показать ОФЗ с текущей доходностью под ваш срок.", "Подбери ОФЗ")
    return None


def is_quote_request(text: str) -> bool:
    """«Покажи котировки по моим облигациям», «какая цена ОФЗ 26238 сейчас», «сколько стоит Новотранс»."""

    text = text or ""
    if not QUOTE_WORDS.search(text) or WHY_WORDS.search(text) or COMPARE_WORDS.search(text):
        return False
    if re.search(r"(?<![а-яё])стоит\s+ли(?![а-яё])|(?<![а-яё])(?:кредит\w*|займ\w*|в долг)", text, re.I):
        return False  # «Стоит ли взять кредит» — просьба о мнении, а не о цене
    from .security import is_order_preparation_request
    if (is_purchase_request(text) or is_order_preparation_request(text)
            or re.search(r"(?<![а-яё])(прода[йть]|лимит\w*|заявк)", text, re.I)):
        return False
    if re.search(r"(?:стоит|стоимост\w*|цен\w*)\s+(?:у\s+)?(?:мо\w+\s+)?(?:портфел|сч[её]т)", text, re.I):
        return False  # стоимость счёта — это обзор счёта, а не котировки
    return True


def is_compare_request(text: str) -> bool:
    text = text or ""
    if not COMPARE_WORDS.search(text) or is_purchase_request(text):
        return False
    return len(_targets(text)) >= 2


def _targets(text: str) -> list[str]:
    """Названия выпусков в сообщении: ISIN, «ОФЗ 26238», «ХК Новотранс 001P-03» через «и», запятую или «с»."""

    canonical = re.compile(r"\b[A-Z0-9]{3,25}_[A-Z0-9]{2,12}\b", re.I)
    found = [m[0].upper() for m in canonical.finditer(text)]
    text = canonical.sub(" ", text)
    found += [m[0].upper() for m in ISIN_RE.finditer(text)]
    found += [f"ОФЗ {m.group(1)}" for m in OFZ_NUMBER.finditer(text)]
    rest = ISIN_RE.sub(" ", OFZ_NUMBER.sub(" ", text))
    rest = re.sub(r"(?<![а-яё])(сравни\w*|сравнени\w*|покажи|какая|какой|какие|сейчас|текущ\w*|котировк\w*|цен[аыуе]|стоит|"
                  r"почём|почем|что лучше|лучше|между|по|выпуск\w*|облигаци\w*|бумаг\w*)(?![а-яё])", " ", rest, flags=re.I)
    for part in re.split(r"\s+(?:и|с|или|vs|против)\s+|[,;]", rest, flags=re.I):
        query = name_query(part).strip(" ?!.")
        # Выпуск — это номер серии или название компании с заглавной буквы, а не «доходность» или «риск».
        if len(query) >= 3 and not OWN_WORDS.fullmatch(query) and (re.search(r"\d", query) or query[:1].isupper()):
            found.append(query)
    return list(dict.fromkeys(found))


async def _resolve(gateway: TInvestMCPGateway, query: str) -> str | None:
    """«ТИКЕР_КЛАСС» выпуска по названию, номеру ОФЗ или ISIN."""

    rows = await _find_bonds(gateway, query.split("_")[0])
    if "_" in query:
        rows = [r for r in rows if f"{r['ticker']}_{r['classCode']}".upper() == query.upper()]
    if not rows:
        return None
    number = re.search(r"\d{5}", query)
    if number:
        rows = [r for r in rows if number.group(0) in str(r.get("name", "")) + str(r.get("ticker", ""))] or rows
    return f"{rows[0]['ticker']}_{rows[0]['classCode']}"


async def _single(rows: list[dict[str, Any]]) -> str | None:
    return f"{rows[0]['ticker']}_{rows[0]['classCode']}" if len(rows) == 1 else None


async def _book(settings: Settings, instrument_id: str) -> tuple[float | None, float | None]:
    try:
        book = await _rest(settings, "MarketDataService", "GetOrderBook", {"instrumentId": instrument_id, "depth": 1})
    except Exception:  # noqa: BLE001 — без стакана показываем последнюю цену
        return None, None
    bid = float(_q((book.get("bids") or [{}])[0].get("price"))) if book.get("bids") else None
    ask = float(_q((book.get("asks") or [{}])[0].get("price"))) if book.get("asks") else None
    return bid or None, ask or None


async def held_quotes(settings: Settings) -> tuple[str, dict[str, Any] | None]:
    """Котировки по облигациям на счёте: покупка и продажа в стакане, последняя цена."""

    if not settings.sandbox_account_id:
        return "Сначала выберите счёт — котировки показываю по облигациям на нём.", None
    portfolio = await _account_read(settings, "GetSandboxPortfolio", {"accountId": settings.sandbox_account_id})
    positions = [p for p in portfolio.get("positions") or [] if p.get("instrumentType") == "bond" and float(_q(p.get("quantity"))) > 0]
    if not positions:
        return "На счёте нет облигаций — котировки показывать не по чему.", None

    async def one(p: dict[str, Any]) -> list[str] | None:
        uid = str(p.get("instrumentUid") or "")
        bond = await _bond(settings, uid) if uid else {}
        name = str(bond.get("name") or p.get("ticker") or uid)
        nominal = float(_q(bond.get("nominal"))) or 1000.0
        bid, ask = await _book(settings, uid or str(p.get("figi") or ""))
        price_rub = float(_q(p.get("currentPrice")))
        last_pct = price_rub / nominal * 100 if price_rub else None
        iid = f"{bond.get('ticker')}_{bond.get('classCode')}" if bond.get("ticker") and bond.get("classCode") else None
        return [name, _pct(bid) if bid else "—", _pct(ask) if ask else "—", _pct(last_pct) if last_pct else "—",
                _rub(price_rub) if price_rub else "—", iid or ""]

    rows = [r for r in await bounded_map(one, positions, limit=6) if r]
    rows.sort(key=lambda r: r[0])
    table = {"title": "Котировки облигаций на счёте",
             "columns": ["Выпуск", "Покупка, % номинала", "Продажа, % номинала", "Последняя, % номинала", "Цена, ₽"],
             "rows": [r[:5] for r in rows],
             "instrument_ids": [r[5] or None for r in rows]}
    quoted = sum(1 for r in rows if r[1] != "—" or r[2] != "—")
    text = f"Котировки по {len(rows)} выпускам на счёте — в таблице: лучшая цена покупки и продажи в стакане и последняя цена."
    if quoted < len(rows):
        text += f" По {len(rows) - quoted} выпускам стакан сейчас пуст — показана последняя цена."
    return text, table


async def bond_quote(settings: Settings, gateway: TInvestMCPGateway, text: str, *, remember=None) -> str | None:
    """Цена одного названного выпуска; None — выпуск в сообщении не назван."""

    targets = _targets(text)
    if not targets:
        return None
    instrument_id = await _resolve(gateway, targets[0])
    if instrument_id is None:
        return f"Не нашёл выпуск «{targets[0]}» в T‑Invest. Уточните номер ОФЗ, ISIN или название."
    card, (bid, ask) = await asyncio.gather(bond_card(settings, instrument_id), _book(settings, instrument_id))
    if remember:
        remember(instrument_id)
    if card.get("price_pct") is None or card.get("price_rub") is None:
        return f"{card['name']}: сделок сегодня не было, цены в T‑Invest нет."
    parts = [f"{card['name']}: {_pct(card['price_pct'])} номинала — {_rub(card['price_rub'])} за бумагу"]
    if card.get("nkd_rub") is not None:
        parts[0] += f" плюс НКД {_rub(card['nkd_rub'])}"
        if re.search(r"нкд|накопленн\w* купон", text, re.I):
            dirty = Decimal(str(card["price_rub"])) + Decimal(str(card["nkd_rub"]))
            parts[0] += f", итого с НКД {_rub(dirty)} за бумагу"
    elif re.search(r"нкд|накопленн\w* купон", text, re.I):
        parts[0] += ". НКД в источнике не подтверждён"
    parts[0] += "."
    if bid or ask:
        parts.append("В стакане: покупка " + (_pct(bid) if bid else "—") + ", продажа " + (_pct(ask) if ask else "—") + ".")
    if card.get("yield_pct"):
        parts.append(f"Доходность к погашению {_pct(card['yield_pct'])}" +
                     (f", погашение {_dmy(card.get('maturity'))}." if card.get("maturity") else "."))
    return " ".join(parts)


async def compare_bonds(settings: Settings, gateway: TInvestMCPGateway, text: str,
                        knowledge: Any = None) -> tuple[str, dict[str, Any] | None]:
    """Сравнение двух и более выпусков по цене, доходности, купону, сроку и рейтингу."""

    targets = _targets(text)[:5]
    # Компания без номера выпуска: при нескольких выпусках не берём первый попавшийся (у Селигдара это был золотой GOLD02).
    named = [t for t in targets if not re.search(r"\d", t) and "_" not in t]
    found = dict(zip(named, await asyncio.gather(*[_find_bonds(gateway, t) for t in named])))
    several = {t: rows for t, rows in found.items() if len(rows) > 1}
    if several:
        names = {t: sorted(str(r.get("name") or r["ticker"]) for r in rows) for t, rows in found.items() if rows}
        lines = [f"{t}: " + ", ".join(names[t][:5]) + (" и другие" if len(names[t]) > 5 else "") for t in several]
        example = " и ".join(names[t][:5][-1] if t in names else t for t in targets)
        return (f"У компании несколько выпусков — назовите, какие сравнить, например «Сравни {example}».\n"
                + "\n".join(f"• {line}" for line in lines)), None
    ids = await asyncio.gather(*[
        _resolve(gateway, t) if t not in found else _single(found[t]) for t in targets])
    missing = [t for t, i in zip(targets, ids) if i is None]
    if missing:
        return f"Не нашёл в T‑Invest: {', '.join(missing)}. Уточните номер ОФЗ, ISIN или название выпуска.", None
    cards = await asyncio.gather(*[bond_card(settings, i, knowledge) for i in ids])
    rows = []
    for c in cards:
        rating = "Государство" if c["issuer"] == "ОФЗ" else (c.get("rating") or "—")
        rows.append([c["name"], _pct(c["price_pct"]) if c.get("price_pct") else "—", _rub(c["price_rub"]) if c.get("price_rub") else "—",
                     _pct(c["yield_pct"]) if c.get("yield_pct") else "—",
                     ("плавающий" if c.get("floating") else _pct(c["coupon_rate_pct"])) if c.get("coupon_rate_pct") or c.get("floating") else "—",
                     _dmy(c.get("maturity")), _dmy(c.get("offer_date")) if c.get("offer_date") else "нет", rating])
    table = {"title": "Сравнение выпусков",
             "columns": ["Выпуск", "Цена, % номинала", "Цена, ₽", "Доходность к погашению", "Купон годовых", "Погашение", "Оферта", "Рейтинг"],
             "rows": rows, "instrument_ids": list(ids)}
    lines: list[str] = []
    with_yield = [c for c in cards if c.get("yield_pct")]
    if len(with_yield) >= 2:
        best = max(with_yield, key=lambda c: c["yield_pct"])
        others = ", ".join(f"{c['name']} — {_pct(c['yield_pct'])}" for c in with_yield if c is not best)
        lines.append(f"Доходность к погашению выше у {best['name']}: {_pct(best['yield_pct'])} против {others}.")
    for c in cards:
        if not c.get("yield_pct"):
            lines.append(f"По {c['name']} T‑Invest сейчас не публикует доходность" +
                         (" — у выпуска плавающий купон." if c.get("floating") else "."))
    dated = [c for c in cards if c.get("maturity")]
    if len(dated) >= 2:
        first = min(dated, key=lambda c: c["maturity"])
        lines.append(f"Раньше гасится {first['name']} — {_dmy(first['maturity'])}; чем дальше погашение, тем сильнее цена реагирует на ставки.")
    cheap = [c for c in cards if c.get("price_pct")]
    if len(cheap) >= 2:
        low = min(cheap, key=lambda c: c["price_pct"])
        lines.append(f"Дешевле к номиналу {low['name']} — {_pct(low['price_pct'])}. При полном погашении эмитент выплачивает номинал.")
    return " ".join(lines) or "Сравнение — в таблице.", table

def order_modes_answer(text: str) -> str | None:
    if not (re.search(r"чем[^.!?]{0,80}отлич|разниц|что такое|как работа", text, re.I)
            and re.search(r"лучш\w+ цен", text, re.I) and re.search(r"заявк|ордер", text, re.I)):
        return None
    return ("**Лимитная.** Вы задаёте максимальную цену покупки или минимальную цену продажи. "
            "Заявка может исполниться частично или остаться без исполнения.\n\n"
            "**Рыночная.** Заявка исполняется по доступным встречным предложениям. Цена и полное исполнение не гарантируются.\n\n"
            "**Лучшая цена.** Брокер применяет защитный предел цены. В T‑Invest этот предел рассчитывается автоматически; "
            "свой предел можно указать в лимитной заявке.\n\n"
            "[Как T‑Invest исполняет поручения](https://developer.tbank.ru/invest/intro/intro/orders_details)")


def is_account_overview_request(text: str) -> bool:
    return bool(re.search(
        r"(?:покажи|перечисли|покажите)\s+(?:состав\s+(?:моего\s+)?портфел[яь]|"
        r"(?:мой|текущий)\s+портфель|(?:мои|текущие)\s+позиции)|"
        r"что входит в стоимость (?:моего |этого )?портфеля|"
        r"что у меня (?:сейчас )?в портфеле(?: сейчас)?\s*(?:[?!.]|$)|"
        r"покажи(?:те)? отдельно (?:(?:бумаги|облигации) и (?:свободные )?(?:деньги|рубли|средства)|"
        r"(?:свободные )?(?:деньги|рубли|средства) и (?:бумаги|облигации))|"
        r"сколько.{0,32}(?:офз\s*\d{5}|облигаци\w*|лотов).{0,30}и сколько (?:денег|рублей|средств).{0,30}(?:сч[её]т|остал)|"
        r"из чего состоит (?:мой |текущий )?портфель|what(?:'s| is) in my portfolio",
        text, re.I,
    ))


async def account_overview(settings, *, remember=None) -> tuple[str, dict | None]:
    from .monitor import read_account

    if not settings.sandbox_account_id:
        return "Сначала выберите счёт, чтобы посмотреть позиции и свободные деньги.", None
    try:
        account = await read_account(settings, settings.sandbox_account_id)
    except Exception:
        return "Не удалось прочитать текущие позиции. Обновите портфель и повторите запрос.", None
    if remember:
        remember(account.holdings[0].instrument_id if len(account.holdings) == 1 else None)
    holdings = sorted(account.holdings, key=lambda h: h.value, reverse=True)
    if not holdings:
        return f"Облигаций на счёте нет. Свободно {_rub(float(account.cash))}.", None
    # Ответ — одна строка; состав идёт карточкой: те же строки, что в списке активов на главной.
    count = len(holdings)
    word = "выпуск" if count % 10 == 1 and count % 100 != 11 else (
        "выпуска" if count % 10 in (2, 3, 4) and count % 100 not in (12, 13, 14) else "выпусков")
    answer = (f"В портфеле {count} {word} на {_rub(float(account.total - account.cash))} с накопленным купоном. "
              f"Свободно {_rub(float(account.cash))}.")

    def number(value: Decimal) -> str:
        return f"{float(value):.2f}"

    rows = []
    for h in holdings:
        gain_pct = h.gain / h.cost * 100 if h.gain is not None and h.cost else None
        rows.append([h.name or "Неизвестный выпуск", str(h.quantity), number(h.unit - h.accrued), _rub(float(h.value)),
                     number(h.gain) if h.gain is not None else "", number(gain_pct) if gain_pct is not None else ""])
    ids = [h.instrument_id or None for h in holdings]
    return answer, {"title": "Облигации в портфеле",
                    "columns": ["Выпуск", "Штук", "Цена за штуку, ₽", "Стоимость с НКД", "Доход, ₽", "Доход, %"],
                    "rows": rows, "instrument_ids": ids if any(ids) else None}


PAYOUT_WORDS = re.compile(
    r"когда\s+(?:мне\s+)?(?:придут|прид[её]т|будут|будет|ждать|поступ\w+|выплат\w+|зачисл\w+|начисл\w+|получу)\s+"
    r"(?:\w+\s+){0,2}?(?:купон\w*|выплат\w*)|"
    r"ближайш\w+\s+(?:купон\w*|выплат\w*)|"
    r"(?:календар\w*|график\w*)\s+(?:купон\w*|выплат\w*)|"
    r"(?:какие|сколько)\s+(?:купон\w*|выплат\w*)\s+(?:\w+\s+){0,3}?(?:жд\w+|прид\w+|будут|получу)",
    re.I,
)


def is_payout_calendar_request(text: str) -> bool:
    """«Когда придут купоны?», «Ближайшие выплаты» — вопрос о купонах всего счёта, а не одного выпуска."""
    from .chat_market import ISSUE

    if not PAYOUT_WORDS.search(text) or TAX_WORDS.search(text) or re.search(r"нкд|накопленн", text, re.I):
        return False
    # Названный выпуск или эмитент («по Селигдару», «ОФЗ 26238») — вопрос об одной бумаге.
    return not (ISSUE.search(text) or re.search(r"(?<![а-яёА-ЯЁ])по\s+[«\"]?[A-ZА-ЯЁ]", text))


PAYOUT_DAYS = 90


async def payout_overview(settings, *, today: date | None = None) -> tuple[str, dict | None]:
    """Купоны счёта на 90 дней: одна строка ответа и карточка выплат — теми же строками, что состав портфеля."""
    from datetime import timedelta
    from .monitor import read_account
    from .portfolio_commands import coupon_schedule
    from .rebalance_sources import market_today

    if not settings.sandbox_account_id:
        return "Сначала выберите счёт, чтобы посмотреть ближайшие купоны.", None
    try:
        account = await read_account(settings, settings.sandbox_account_id)
    except Exception:
        return "Не удалось прочитать текущие позиции. Обновите портфель и повторите запрос.", None
    if not account.holdings:
        return "Облигаций на счёте нет, поэтому купонов пока не будет.", None
    today = today or market_today()
    rows, missing = await coupon_schedule(settings, account.holdings, today, today + timedelta(days=PAYOUT_DAYS - 1))
    gaps = ("" if not missing else
            " График недоступен для: " + ", ".join(h.name or "неизвестный выпуск" for h in missing) + ".")
    if not rows:
        if len(missing) == len(account.holdings):
            return "Не удалось получить графики купонов. Повторите запрос позже.", None
        return f"В ближайшие {PAYOUT_DAYS} дней купонов по вашим облигациям нет." + gaps, None
    count = len(rows)
    word = "купон" if count % 10 == 1 and count % 100 != 11 else (
        "купона" if count % 10 in (2, 3, 4) and count % 100 not in (12, 13, 14) else "купонов")
    known = [amount for _, _, amount, currency in rows if amount is not None and currency == "RUB"]
    total = f" на {_rub(float(sum(known)))} до налога" if len(known) == count else ""
    answer = f"За {PAYOUT_DAYS} дней — {count} {word}{total}. Ближайший — {rows[0][0]:%d.%m.%Y}."
    if known and len(known) < count:
        answer += " Сумма части выплат ещё не объявлена."
    table_rows = [[holding.name or "Неизвестный выпуск", f"{day:%d.%m.%Y}", str(holding.quantity),
                   f"{float(amount):.2f}" if amount is not None and currency == "RUB" else ""]
                  for day, holding, amount, currency in rows]
    ids = [holding.instrument_id or None for _, holding, _, _ in rows]
    return answer + gaps, {"title": "Ближайшие купоны",
                           "columns": ["Выпуск", "Дата выплаты", "Штук", "Сумма, ₽"],
                           "rows": table_rows, "instrument_ids": ids if any(ids) else None}


async def _exchange_issuer(isin: str) -> tuple[str, str]:
    """Resolve the issuer of a matured ISIN retained in the exchange directory."""
    import json
    import httpx
    from .bond_news import read_public, tls_context

    try:
        async with httpx.AsyncClient(timeout=6, verify=tls_context(), trust_env=False) as client:
            response = await read_public(client, "https://iss.moex.com/iss/securities.json",
                                         {"q": isin, "iss.only": "securities", "iss.meta": "off"})
        table = json.loads(response)["securities"]
        for values in table["data"]:
            row = dict(zip(table["columns"], values))
            if row.get("isin") == isin and row.get("secid") == isin and row.get("group") == "stock_bonds":
                return str(row.get("emitent_title") or ""), str(row.get("emitent_inn") or "")
    except (httpx.HTTPError, ValueError, TypeError, KeyError):
        pass
    return "", ""


async def issuer_rating(question, gateway, knowledge, *, remember=None) -> str | None:
    isin = re.search(r"\bRU[A-Z0-9]{10}\b", question, re.I)
    if not isin or not re.search(r"рейтинг", question, re.I) or not re.search(r"эмитент", question, re.I):
        return None
    from .portfolio_analytics import _issuer_query
    from .order_identity import _name
    from .bond_research import _rating_score

    def when(item):
        try:
            return datetime.strptime(item["date"], "%d.%m.%Y").date()
        except (KeyError, ValueError, TypeError):
            return date.min

    target = isin[0].upper()
    issue_rows = _decode(await knowledge.call("lookup_credit_ratings", {"query": target})).get("matches") or []
    issue = [m for m in issue_rows if str(m.get("isin", "")).upper() == target]
    # The issuer name on a registry row links a matured issue to its issuer even when the trading catalogue drops it.
    identity = next((str(m["subject_name"]) for m in sorted(issue, key=when, reverse=True)
                     if m.get("subject_name")), "")
    inn = next((str(m["inn"]) for m in issue if m.get("inn")), "")
    if not identity:
        identity, inn = await _exchange_issuer(target)
    if not identity:
        found = _decode(await gateway.call("invest_find_instrument", {"query": target}))
        rows = [r for r in found.get("instruments", []) if str(r.get("isin", "")).upper() == target]
        identity = _issuer_query(str(rows[0].get("name", ""))) if rows else ""
    if not identity:
        return f"Не удалось подтвердить, кто эмитент выпуска {target}. Укажите название компании для поиска по реестрам."
    if remember:
        remember(target)

    def without_legal_form(name: str) -> str:
        plain = name.replace('"', "").replace("«", "").replace("»", "").strip()
        return re.sub(r"^(?:Публичное акционерное общество|Акционерное общество|АО|ПАО|ООО)\s+",
                      "", plain, flags=re.I)

    normalized = _name(without_legal_form(identity))
    variants = [identity.replace('"', "").replace("«", "").replace("»", ""), without_legal_form(identity)]
    companies = []
    for query in dict.fromkeys(variants):
        issuer_rows = _decode(await knowledge.call("lookup_credit_ratings", {"query": query})).get("matches") or []
        companies = [m for m in issuer_rows if not m.get("isin") and (
            str(m["inn"]) == inn if inn and m.get("inn") else
            any(_name(without_legal_form(str(m.get(field, "")))) == normalized
                for field in ("object_name", "subject_name")))]
        if companies:
            break
    latest = {m.get("agency"): m for m in sorted(companies, key=when)}
    current = [m for m in latest.values() if _rating_score(str(m.get("rating", ""))) > -100]
    lines = [f"**Эмитент {identity}**"]
    for row in sorted(current, key=when, reverse=True):
        url = str(row.get("url") or "")
        source = f" · [релиз]({url})" if url.startswith("https://") else ""
        lines.append(f"• {row.get('agency')} — {row['rating']}, {row.get('date')}{source}")
    if not current:
        lines.append("Действующий рейтинг эмитента в доступной выдаче не подтверждён.")
    if issue:
        last = max(issue, key=when)
        action = str(last.get("action") or "")
        if re.search(r"отозв|отзыв", action, re.I):
            url = str(last.get("url") or "")
            source = f" · [релиз]({url})" if url.startswith("https://") else ""
            lines.append(f"Рейтинг выпуска {target} отозван {last.get('date')}{source}.")
    return "\n".join(lines)


async def bond_lifecycle(settings: Settings, instrument: str, text: str) -> str | None:
    maturity = re.search(r"погаш|номинал|вернут", text, re.I)
    coupon = re.search(r"купон", text, re.I) and not re.search(r"нкд|накопленн", text, re.I)
    if not (maturity or coupon):
        return None
    card = await bond_card(settings, instrument)
    lines = []
    if maturity:
        day = card.get("maturity")
        lines.append(f"{card['name']}: дата погашения — {_dmy(day)}." if day else
                     f"{card['name']}: источник не подтвердил дату погашения.")
        lines.append("При штатном погашении эмитент выплачивает оставшийся номинал. Цена вашей покупки на эту сумму не влияет.")
    if coupon:
        day = card.get("next_coupon_date")
        value = card.get("next_coupon_rub")
        if day:
            amount = f" — {_rub(value)} на бумагу до налога" if value is not None else " — сумма ещё не подтверждена"
            lines.append(f"{card['name']}: ближайший купон {_dmy(day)}{amount}.")
        else:
            lines.append(f"{card['name']}: источник не подтвердил дату ближайшего купона.")
    return " ".join(lines)

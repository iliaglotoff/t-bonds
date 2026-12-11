"""Покупка облигаций из чата: «купи РЖД на 50 000», «покупай все 5», «бери эти».

Модель здесь не участвует. Код находит выпуски (в последней показанной таблице,
по ISIN или по названию), берёт цену и НКД из T-Invest, раскладывает сумму на
лоты и собирает корзину заявок. В чате она показывается карточкой с кнопкой
«Подтвердить покупку» — вводить коды подтверждения не нужно.
"""

from __future__ import annotations

import re
import uuid
from decimal import Decimal
from typing import Any, Callable

from .basket import Basket, BasketLeg
from .bond_research import _word_stem, sane_yield
from .concurrency import bounded_map
from .mcp_gateway import TInvestMCPGateway
from .portfolio_builder import (CASH_RESERVE, _issuer, MARKET_HOURS_NOTE, _decode, _float, _money, _plural, _rub,
                                closed_for_trading, free_rubles)

EventSink = Callable[[dict[str, Any]], None]


def _subject(names: list[str], case: str) -> str:
    """«выпуску РЖД 30» / «4 выпускам» (дательный) или «РЖД 30» / «4 выпуска» (винительный)."""

    if len(names) == 1:
        return f"выпуску {names[0]}" if case == "dat" else names[0]
    forms = ("выпуску", "выпускам", "выпускам") if case == "dat" else ("выпуск", "выпуска", "выпусков")
    return _plural(len(names), forms)


def _skipped_text(skipped: list[tuple[str, str]], cash: Decimal | None = None, min_lot: Decimal | None = None,
                  budget: Decimal | None = None) -> str:
    """По фразе на причину, без перечня: «Сейчас нет торгов по 4 выпускам — …. На ПГК 003P-01 не хватает денег: …»"""

    by_reason: dict[str, list[str]] = {}
    for reason, name in skipped:
        by_reason.setdefault(reason, []).append(name)
    out = []
    if names := by_reason.get("closed"):
        out.append(f"Сейчас нет торгов по {_subject(names, 'dat')} — биржа открыта по будням с 10:00 до 18:40 МСК.")
    if names := by_reason.get("no_money"):
        if budget is not None and cash is not None and min_lot is not None and budget < min_lot <= cash:
            # Денег на счёте хватает, мала названная сумма.
            out.append(f"На {_rub(budget)} {_subject(names, 'acc')} не купить: лот от {_rub(min_lot)}.")
        else:
            money = f": свободно {_rub(cash)}, лот от {_rub(min_lot)}" if cash is not None and min_lot is not None else ""
            out.append(f"На {_subject(names, 'acc')} не хватает денег{money}.")
    for reason, text in (("no_price", "нет цены в T‑Invest"), ("not_found", "не нашёл торгуемый выпуск"),
                         ("qual", "только для квалифицированных инвесторов")):
        if names := by_reason.get(reason):
            out.append(f"{_subject(names, 'acc')[:1].upper()}{_subject(names, 'acc')[1:]}: {text}.")
    return " ".join(out)


BUY_INTENT = re.compile(
    r"(?<![а-яё])(купи(?:те)?|куп|купим|покупай(?:те)?|покупаем|бери(?:те)?|берём|берем|возьми(?:те)?|возьм[её]м|докупи(?:те)?|прикупи(?:те)?|приобрети(?:те)?)(?![а-яё])"
    r"|(?<![a-z])(buy|purchase)(?![a-z])",
    re.IGNORECASE,
)
PURCHASE_REQUEST_PREFIX = re.compile(
    r"\b(?:хочу|хотим|хотел(?:а)?\s+бы|можешь|можете|сможешь|сможете|мог(?:ла|ли)?\s+бы|нужно|надо)\s+(?=купить\b)",
    re.IGNORECASE,
)
ALL_REF = re.compile(r"(?<![а-яё])(все|всё|эти|их|каждую|каждый|обе|оба)(?![а-яё])|(?<![a-z])(all|them|these)(?![a-z])",
                     re.IGNORECASE)
ISIN_RE = re.compile(r"\b(RU[0-9A-Z]{10}|SU[0-9A-Z]{10})\b", re.IGNORECASE)
CONFIRM_WORDS = re.compile(r"^\s*(да|ок|окей|подтверждаю|подтвердить|подтверди|согласен|отправляй|отправь)"
                           r"([ ,.!]+(заявк\w*|покупк\w*|всё|все))?\s*[.!]*\s*$", re.IGNORECASE)
NUMBER_WORDS = {"одну": 1, "один": 1, "одного": 1, "две": 2, "два": 2, "три": 3, "четыре": 4, "пять": 5, "шесть": 6,
                "семь": 7, "восемь": 8, "девять": 9, "десять": 10}
# Quantities are often grouped for readability (`1 000 000`, including NBSP
# copied from chat). Keep this separate from money parsing: it means pieces,
# never a budget, and the captured value must not leak into an instrument name.
_COUNT_TOKEN = r"(?:\d{1,3}(?:[ \u00a0\u202f]\d{3})+|\d{1,12}|" + "|".join(NUMBER_WORDS) + r")"


NON_BOND_ASSETS = (
    ("акци", "акции"), ("etf", "фонды"), ("бпиф", "фонды"), ("фонд", "фонды"), ("валют", "валюту"), ("доллар", "валюту"),
    ("юан", "валюту"), ("евро", "валюту"), ("золот", "золото"), ("крипт", "криптовалюту"), ("биткоин", "криптовалюту"),
    ("фьючерс", "фьючерсы"), ("опцион", "опционы"),
)
QUESTION_WORDS = re.compile(r"(?<![а-яё])(что|чего|какие|какую|какой|какая|как|где|когда|почему|зачем|сколько|стоит|лучше|посоветуй\w*|"
                            r"подскажи\w*|можно ли)(?![а-яё])|\?", re.IGNORECASE)
CRITERIA_WORDS = re.compile(r"рейтинг|доходн|над[её]жн|погашен|срок|купон|\bгод|\bлет\b|отрасл|сектор", re.IGNORECASE)
_AMOUNT_NUM = r"(\d[\d \u00a0\u202f]*(?:[.,]\d+)?)\s*(млрд|миллиард\w*|миллион\w*|к|k|тыс\w*|тыщ\w*|т\.|млн|лям\w*|m)?"
_CURRENCY = r"(?:руб(?:ль|ля|лей)?\.?|₽|р\.?)(?![а-яёa-z0-9])"
_OWN_BUDGET = re.compile(
    r"(?:(?:у\s+меня\s+)?на\s+(?:сч[её]т[еу]|балансе)|(?:мой\s+)?бюджет)\s*"
    r"(?:(?:сейчас|всего|только|осталось|есть|составляет)\s+)*[:—]?\s*" + _AMOUNT_NUM + r"\s*" + _CURRENCY,
    re.IGNORECASE,
)
_MONEY_REF = re.compile(r"(?<![а-яё])на\s+(?:них|эти\s+(?:деньги|средства)|вс[её]\s+(?:деньги|средства))(?![а-яё])", re.I)
_NOISE = re.compile(
    r"(?<![а-яёa-z])(купи\w*|куп|покупа\w*|покупк\w*|бери|бер[её]м|возьм\w*|докупи\w*|прикупи\w*|приобрети\w*|мне|пожалуйста|ещ[её]|облигаци\w*|бумаг\w*|"
    r"выпуск\w*|штук\w*|шт|лот\w*|на|по|за|руб\w*|тыс\w*|тыщ\w*|млн|все|вс[её]|деньги|денег|сумму|свободные|хочу|давай|можно|компании|"
    r"эмитента|buy|please|эту|этот|эти|е[её]|его|их|то|же|самое|столько|тоже|раз|повтори\w*|перв\w*|втор\w*|трет\w*|последн\w*|"
    r"одну|один|самую|самый|целы\w*|девелопер\w*|застройщик\w*)(?![а-яёa-z])", re.IGNORECASE)


class IssuerChoice:
    """По названию нашлось несколько выпусков: показываем их списком, а не покупаем наугад."""

    def __init__(self, query: str) -> None:
        self.query = query


def non_bond_asset(text: str) -> str | None:
    """«акции», «валюту»… если просят не облигации; про облигации — None."""

    lower = (text or "").lower()
    if re.search(r"облигац|офз|бонд", lower):
        return None
    return next((label for stem, label in NON_BOND_ASSETS if re.search(r"(?<![а-яёa-z])" + stem, lower)), None)


def issuer_after_asset(text: str) -> str | None:
    """«акции Сбера на 100 тысяч» → «Сбера»."""

    match = re.search(r"(?:акци\w*|бумаг\w*)\s+(?:компании\s+)?([A-ZА-ЯЁ][\w\-]*(?:\s+[A-ZА-ЯЁ][\w\-]*)?)", text or "")
    return match.group(1) if match else None


def stem(word: str) -> str:
    """Грубая основа слова для поиска эмитента: «Газпрома» → «газпром», «Роснефти» → «роснефт»."""

    return _word_stem(word)


def name_query(text: str) -> str:
    """Что осталось от просьбы без глагола, суммы и количества: «ОФЗ 26238», «Газпрома»."""

    rest = ISIN_RE.sub(" ", text or "")
    rest = PURCHASE_REQUEST_PREFIX.sub(" ", rest)
    rest = BUY_INTENT.sub(" ", rest)
    rest = _OWN_BUDGET.sub(" ", rest)
    rest = _MONEY_REF.sub(" ", rest)
    # The execution mode is not part of the bond's name. Basket purchases are
    # market orders; keep limit-price instructions intact for separate handling.
    rest = re.sub(r"(?<![а-яё])(?:по\s+)?(?:текущей\s+)?рыночной\s+цене(?![а-яё])", " ", rest, flags=re.I)
    rest = re.sub(r"\b(?:что|какие)[\s-]+(?:нибудь|то)\b", " ", rest, flags=re.I)
    # Сначала количество («по 1 штуке»), потом сумму — иначе номер выпуска склеится со словом «штук».
    count = _COUNT_TOKEN
    rest = re.sub(r"(?:по\s+)?(?<!\w)" + count + r"\s*(?:штук\w*|шт\.?|бумаг\w*|облигаци\w*|лот\w*)", " ", rest, flags=re.IGNORECASE)
    rest = re.sub(r"^\s*" + count + r"\s+(?=офз\b|самую\b|самый\b)", " ", rest, flags=re.I)
    rest = re.sub(r"(?:на|по)\s+(?:сумму\s+)?" + _AMOUNT_NUM + r"\s*(?:руб\w*|₽|р\.?(?![а-яё]))?", " ", rest, flags=re.IGNORECASE)
    rest = re.sub(r"[₽.!?«»\"()]", " ", rest)
    rest = _NOISE.sub(" ", rest)
    rest = re.sub(r"(?<!\w)[—–-](?!\w)", " ", rest)
    return " ".join(rest.split())


def repeat_legs_for(named: str, legs: list) -> list:
    """Строки прошлой корзины, которые названы в «купи ещё ОФЗ 26232 столько же»: по номеру выпуска или по названию."""

    key = named.lower().replace("ё", "е")
    numbers = set(re.findall(r"\d{3,}", key))
    if numbers:
        return [leg for leg in legs if numbers & set(re.findall(r"\d{3,}", str(leg.name)))]
    words = [w for w in re.findall(r"[а-яa-z]{3,}", key)]
    return [leg for leg in legs if words and all(w[:5] in str(leg.name).lower().replace("ё", "е") for w in words)]


def _pieces(text: str) -> int | None:
    """«10 штук», «5 облигаций» — количество бумаг каждого выпуска."""

    count = r"(" + _COUNT_TOKEN + r")"
    match = re.search(r"(?<!\w)" + count + r"\s*(?:штук\w*|шт\.?|бумаг\w*|облигаци\w*)", text or "", re.I)
    if not match:
        rest = BUY_INTENT.sub(" ", PURCHASE_REQUEST_PREFIX.sub(" ", text or "")).strip()
        match = re.match(count + r"\s+(?=офз\b|самую\b|самый\b)", rest, re.I)
    token = match[1] if match else ""
    normalized = re.sub(r"[ \u00a0\u202f]", "", token)
    value = (int(normalized) if normalized.isdigit() else NUMBER_WORDS.get(normalized.lower())) if match else None
    return value if value and value > 0 else None


def _lots(text: str) -> int | None:
    match = re.search(r"(?<!\w)(" + _COUNT_TOKEN + r")\s*лот(?:а|ов)?\b", text, re.I)
    if not match:
        return None
    token = "".join(match[1].lower().split())
    return int(token) if token.isdigit() else NUMBER_WORDS.get(token)


def _invalid_pieces(text: str) -> bool:
    """Detect non-positive, fractional or negative piece counts as whole numbers.

    Do not search for a bare `0` inside a grouped quantity: the final `000` in
    `1 000 000 штук` is not a zero-quantity request.
    """
    match = re.search(
        r"(?<!\w)(-\s*\d+(?:[.,]\d+)?|\d[\d \u00a0\u202f]*(?:[.,]\d+)?)\s*"
        r"(?:штук\w*|шт\.?|бумаг\w*|облигаци\w*|лот\w*)",
        text or "", re.I,
    )
    if not match:
        return False
    normalized = re.sub(r"[ \u00a0\u202f]", "", match[1]).replace(",", ".")
    try:
        value = Decimal(normalized)
    except Exception:
        return True
    return value <= 0 or value != value.to_integral_value()


async def _find_bonds(gateway: TInvestMCPGateway, query: str) -> list[dict[str, Any]]:
    """Торгуемые облигации по названию; слова запроса приводим к основе, чтобы находить по «Газпрома»."""

    # Сначала название как есть (так его присылает нажатие на строку подборки), потом с основами слов.
    stemmed = " ".join(w if re.search(r"\d", w) else stem(w) for w in query.split())
    by_ticker: dict[str, dict[str, Any]] = {}
    for attempt in dict.fromkeys([query.strip(), stemmed]):
        found = _decode(await gateway.call("invest_find_instrument",
                                           {"query": attempt, "instrumentKind": "INSTRUMENT_TYPE_BOND", "apiTradeAvailableFlag": True}))
        for row in found.get("instruments") or []:
            if isinstance(row, dict) and row.get("ticker") and row.get("classCode"):
                current = by_ticker.get(row["ticker"])
                if current is None or (str(row["classCode"]).startswith("TQ") and not str(current["classCode"]).startswith("TQ")):
                    by_ticker[row["ticker"]] = row
        if by_ticker:
            break
    return list(by_ticker.values())


def _refs_all(text: str) -> bool:
    """«Купи все», «бери эти» — но не «на все деньги»."""

    cleaned = re.sub(r"на\s+(все|всю|весь|вс[её])\s+(деньги|сумм\w*|баланс|средств\w*|сч[её]т\w*|свободн\w*)", " ", _MONEY_REF.sub(" ", text or ""),
                     flags=re.IGNORECASE)
    return bool(ALL_REF.search(cleaned))


def is_purchase_request(text: str) -> bool:
    query = text or ""
    # A noun or a past-tense report is not an instruction. Infinitives only
    # become actions when requested: «хочу купить», not «где купить?».
    if re.search(r"\b(?:где|как|когда|зачем|почему)\b.*\b(?:buy|purchase)\b|\b(?:where|how|when|why)\b.*\b(?:buy|purchase)\b", query, re.I):
        return False
    return bool(BUY_INTENT.search(query) or PURCHASE_REQUEST_PREFIX.search(query)
                or re.match(r"^\s*(?:пожалуйста[, ]+)?купить\b", query, re.I))


def is_purchase_status_question(text: str) -> bool:
    """A question about a previous purchase must not restart a purchase flow."""
    from .security import is_order_preparation_request
    query = text or ""
    if is_purchase_request(query) or is_order_preparation_request(query):
        return False
    if re.search(r"что такое|что (?:значит|означает)|как (?:работает|устроена|происходит|проходит|оформляется)", query, re.I):
        return False
    return bool(re.search(r"\bпокупк\w*\b", query, re.I) and (
        re.search(r"\bгде\b|что\s+(?:с|по)\b|статус|прошла|прошли|исполн|отправлена|состоялась|появится", query, re.I)
        or re.fullmatch(r"\s*покупка[?!. ]*", query, re.I)))


def is_bare_confirmation(text: str) -> bool:
    """«Подтверждаю», «да, покупай» без кода: отвечаем, где кнопка."""
    return bool(CONFIRM_WORDS.match(text or ""))


def _amount(text: str) -> tuple[Decimal | None, Decimal | None]:
    """Сумма на всё («на 50 000 ₽») и сумма на каждый выпуск («по 10 000»)."""

    def parse(number: str, unit: str | None) -> Decimal:
        value = Decimal(number.replace(" ", "").replace(" ", "").replace(",", "."))
        unit = (unit or "").lower()
        if unit.startswith(("к", "k", "тыс", "тыщ", "т.")):
            value *= 1000
        elif unit.startswith(("млрд", "миллиард")):
            value *= 1_000_000_000
        elif unit.startswith(("м", "m", "млн", "лям")):
            value *= 1_000_000
        return value

    # A currency multiplier must end at a word boundary: «20 корпоративных» is
    # not 20k. Skip horizons and quantities, and honor the most recent amount.
    num = r"(\d[\d \u00a0\u202f]*(?:[.,]\d+)?)\s*((?:тыс\w*|тыщ\w*|млрд|миллиард\w*|миллион\w*|млн|лям\w*|[кkmм]|т\.)(?![а-яёa-z]))?"

    def last_amount(prefix: str) -> Decimal | None:
        found = None
        for match in re.finditer(prefix + num, text, re.IGNORECASE):
            tail = text[match.end():]
            if re.match(r"\s*(год|лет|мес|дн|недел)", tail, re.IGNORECASE):
                continue
            if not match.group(2) and re.match(r"\s*(штук|шт|бумаг|облигаци|лот)", tail, re.IGNORECASE):
                continue
            found = parse(match.group(1).replace("\u202f", ""), match.group(2))
        return found

    per = last_amount(r"(?<![а-яё])по\s+")
    total = last_amount(r"(?<![а-яё])на\s+(?:сумму\s+)?")
    # A stated balance is a spending cap only when the user explicitly refers
    # to that money, or labels it as a budget. Never mistake an issue number or
    # a quoted bond price for the purchase amount; explicit на/по wins.
    if per is None and total is None:
        balances = list(_OWN_BUDGET.finditer(text))
        if balances and (_MONEY_REF.search(text) or re.search(r"\bбюджет\b", balances[-1].group(0), re.I)):
            total = parse(balances[-1].group(1).replace("\u202f", ""), balances[-1].group(2))
    return (None, per) if per is not None else (total, None)


def _count(text: str) -> int | None:
    match = re.search(r"(?:все|всё|первы[еx])\s+(\d+|" + "|".join(NUMBER_WORDS) + r")", text, re.IGNORECASE)
    if not match:
        return None
    token = match.group(1).lower()
    return int(token) if token.isdigit() else NUMBER_WORDS.get(token)


ORDINALS = (("перв", 0), ("втор", 1), ("трет", 2), ("четв", 3), ("пят", 4))


def _ordinal(text: str) -> int | None:
    """«купи первую», «вторую», «второго выпуска», «последнюю» — номер строки таблицы (−1 для последней)."""

    lower = (text or "").lower()
    if re.search(r"(?<![а-яё])последн(юю|ий|ее|яя|его)", lower):
        return -1
    for root, index in ORDINALS:
        if re.search(r"(?<![а-яё])" + root + r"\w{0,4}(ую|ый|ой|ое|ая|ью|ого|его)(?![а-яё])", lower):
            return index
    return None


def _covered(part: str, targets: list[dict[str, str]]) -> bool:
    """Название из текста уже есть среди найденных выпусков."""

    numbers = set(re.findall(r"\d{2,}", part))
    for target in targets:
        name = target.get("name", "").lower()
        if numbers:
            if numbers & set(re.findall(r"\d{2,}", name)):
                return True
        elif all(_word_stem(word) in name for word in part.split()):
            return True
    return False


def _table_targets(table: Any, text: str) -> list[dict[str, str]]:
    """Выпуски из последней таблицы: все, первые N или упомянутые в тексте по названию."""

    if table is None:
        return []
    cols = [c.lower() for c in table.columns]

    def col(*names: str) -> int | None:
        return next((i for i, c in enumerate(cols) if any(n in c for n in names)), None)

    i_name, i_isin, i_ticker, i_rating = col("выпуск", "назван", "бумага"), col("isin"), col("тикер"), col("рейтинг")
    rows = []
    for row in table.rows:
        cells = [str(c) for c in row]
        isin = cells[i_isin] if i_isin is not None else ""
        ticker = cells[i_ticker] if i_ticker is not None else ""
        ident = isin if ISIN_RE.fullmatch(isin or "") else ticker if ticker else ""
        if not ident and i_name is None:
            continue
        rows.append({"id": ident, "name": cells[i_name] if i_name is not None else ident,
                     "rating": cells[i_rating] if i_rating is not None else ""})
    if not rows:
        return []
    lower = text.lower()
    # Название строки целиком в тексте (нажатие на строку подборки) — берём только её,
    # иначе общий кусок вроде «001Р» зацепил бы соседние выпуски.
    exact = [r for r in rows if r["name"] and r["name"].lower() in lower]
    exact = [r for r in exact if not any(r is not o and r["name"].lower() in o["name"].lower() for o in exact)]
    mentioned = exact or [r for r in rows if r["name"] and any(
        len(w) >= 3 and w in lower for w in re.split(r"[\s\-·,()]+", r["name"].lower()) if not w.isdigit()
    ) and _name_number_matches(r["name"], lower)]
    if _refs_all(text) or _count(text):
        n = _count(text) or len(rows)
        return rows[:n]
    index = _ordinal(text)
    if index is not None and not mentioned:
        return rows[index:index + 1] if index >= 0 and index < len(rows) else rows[-1:] if index == -1 else []
    return mentioned


def _name_number_matches(name: str, text: str) -> bool:
    """«РЖД 30» не путать с «РЖД 28»: если в тексте есть номер выпуска, он должен совпасть."""
    numbers_in_text = set(re.findall(r"\d{2,}", text))
    numbers_in_name = set(re.findall(r"\d{2,}", name.lower()))
    return not numbers_in_text or not numbers_in_name or bool(numbers_in_text & numbers_in_name)


async def _resolve(gateway: TInvestMCPGateway, target: dict[str, str]) -> dict[str, Any] | None:
    """Находит торгуемый выпуск: тикер и режим торгов, номинал, НКД, лот."""

    query = target.get("id") or target.get("name") or ""
    found = _decode(await gateway.call("invest_find_instrument",
                                       {"query": query, "instrumentKind": "INSTRUMENT_TYPE_BOND", "apiTradeAvailableFlag": True}))
    rows = [r for r in found.get("instruments") or [] if isinstance(r, dict) and r.get("ticker") and r.get("classCode")]
    if not rows:
        return None
    rows.sort(key=lambda r: (not str(r.get("classCode", "")).startswith("TQ"), r.get("classCode", "")))
    best = rows[0]
    bond = _decode(await gateway.call("invest_get_bond", {
        "instrumentId": best["ticker"], "classCode": best["classCode"],
        "idType": "INSTRUMENT_ID_TYPE_TICKER", "responseView": ["FULL"],
    })).get("instrument") or {}
    return {**best, **bond, "rating": target.get("rating", "")}


async def build_purchase(
    *,
    gateway: TInvestMCPGateway,
    account_id: str,
    text: str,
    table: Any,
    qualified: bool,
    event_sink: EventSink | None,
    repeat: list[dict[str, str]] | None = None,
    repeat_budget: Decimal | None = None,
    issuer_cap_pct: float | None = None,
    account_total: Decimal | None = None,
    held_by_issuer: dict[str, Decimal] | None = None,
) -> tuple[str, Basket | None] | IssuerChoice | None:
    """Корзина заявок по просьбе купить.

    None — не поняли, что покупать (отвечает модель). IssuerChoice — назвали эмитента, у которого несколько выпусков.
    """

    pieces, lots = _pieces(text), _lots(text)
    if pieces and lots:
        return ("Укажите количество в одной единице: штуках или лотах.", None)
    if _invalid_pieces(text):
        return ("Укажите целое положительное количество облигаций. Покупка не подготовлена.", None)
    targets = list(repeat or []) or _table_targets(table, text)
    for isin in dict.fromkeys(m.upper() for m in ISIN_RE.findall(text)):
        if not any(t["id"].upper() == isin for t in targets):
            targets.append({"id": isin, "name": isin, "rating": ""})
    missing: list[str] = []
    query = name_query(text)
    names_allowed = (not repeat and not _refs_all(text) and not _count(text) and not _ordinal(text)
                     and query and not CRITERIA_WORDS.search(text) and not QUESTION_WORDS.search(text))
    if names_allowed:
        # Названия из текста: «ОФЗ 26238 и ОФЗ 26212». Часть могла уже найтись в последней таблице.
        parts = [part.strip() for part in re.split(r"\s+и\s+|[;,]", query) if part.strip()]
        if parts and all(len(part.split()) <= 4 for part in parts):
            for part in parts:
                if _covered(part, targets):
                    continue
                rows = await _find_bonds(gateway, part)
                numbers = set(re.findall(r"\d{2,}", part))
                exact = [r for r in rows if numbers and numbers & set(re.findall(r"\d{2,}", str(r.get("name", ""))))]
                pick = exact or rows
                if len(pick) == 1:
                    targets.append({"id": str(pick[0]["ticker"]), "name": str(pick[0].get("name") or pick[0]["ticker"]), "rating": ""})
                elif len(pick) > 1 and len(parts) == 1 and not targets:
                    return IssuerChoice(part)
                else:
                    missing.append(part)
            if len(parts) > 1 and missing == parts and not targets:
                # «Рога и копыта», «Мечел и Ко» — «и» внутри названия: ищем целиком и в ответе называем целиком.
                rows = await _find_bonds(gateway, query)
                if len(rows) == 1:
                    targets.append({"id": str(rows[0]["ticker"]), "name": str(rows[0].get("name") or rows[0]["ticker"]), "rating": ""})
                    missing = []
                elif len(rows) > 1:
                    return IssuerChoice(query)
                else:
                    missing = [query]
    if not targets:
        if missing:
            return (f"Не нашёл облигацию «{missing[0]}». Проверьте название или попросите подобрать.", None)
        return None

    eid = f"buy-{uuid.uuid4().hex}"
    if event_sink:
        event_sink({"id": eid, "tool": "invest_find_instrument", "label": "Готовлю заявки", "status": "running",
                    "detail": _plural(len(targets), ("выпуск", "выпуска", "выпусков")), "url": None})
    resolved, skipped = [], [("not_found", part) for part in missing]
    async def resolve(target):
        return await _resolve(gateway, target)
    for t, row in zip(targets[:10], await bounded_map(resolve, targets[:10])):
        if row is None:
            skipped.append(("not_found", t["name"]))
        elif row.get("forQualInvestorFlag") and not qualified:
            skipped.append(("qual", str(row.get("name") or t["name"])))
        else:
            resolved.append(row)
    if not resolved:
        return ("Купить сейчас не получится. " + _skipped_text(skipped), None)

    closed = await closed_for_trading(gateway, [f"{r['ticker']}_{r['classCode']}" for r in resolved])
    if closed:
        names = [str(r.get("name") or r["ticker"]) for r in resolved if f"{r['ticker']}_{r['classCode']}" in closed]
        resolved = [r for r in resolved if f"{r['ticker']}_{r['classCode']}" not in closed]
        if not resolved:
            what = "этому выпуску" if len(names) == 1 else "этим выпускам"
            return (f"Сейчас по {what} нет торгов — биржа работает по будням с 10:00 до 18:40 МСК. "
                    "Повторите покупку в торговые часы.", None)
        skipped.extend(("closed", name) for name in names)

    ids = [f"{r['ticker']}_{r['classCode']}" for r in resolved]
    data = _decode(await gateway.call("invest_get_market_values", {"instrumentId": ids}))
    market = {}
    for inst in data.get("instruments") or []:
        values = {str(v.get("type")): _float((v.get("value") or {}).get("value")) for v in inst.get("values") or [] if isinstance(v, dict)}
        market[f"{inst.get('ticker')}_{inst.get('classCode')}"] = values
    cash = await free_rubles(gateway)
    available = (cash * (1 - CASH_RESERVE)).quantize(Decimal("0.01"))
    total, per_item = _amount(text)
    budget = per_item * len(resolved) if per_item else total if total else (repeat_budget or available)
    short_of_cash = budget > available
    if short_of_cash:
        budget = available

    legs = []
    for r, iid in zip(resolved, ids):
        price = (market.get(iid) or {}).get("INSTRUMENT_VALUE_LAST_PRICE")
        if not price:
            skipped.append(("no_price", str(r.get("name"))))
            continue
        nominal = _money(r.get("nominal")) or Decimal("1000")
        lot = int(r.get("lot") or 1)
        unit = ((Decimal(str(price)) / 100) * nominal + _money(r.get("aciValue"))) * lot
        legs.append({"row": r, "iid": iid, "unit": unit, "lots": 0, "price": price,
                     "yield": sane_yield((market.get(iid) or {}).get("INSTRUMENT_VALUE_YIELD"))})
    if not legs:
        return ("Купить сейчас не получится. " + _skipped_text(skipped, cash), None)
    quantity_reduced = False
    if pieces or lots:
        # Назвали количество бумаг: берём столько лотов каждого выпуска, на сколько хватает денег.
        remaining = min(available, budget)
        for leg in legs:
            lot = int(leg["row"].get("lot") or 1)
            if pieces and pieces % lot:
                return (f"Один лот {leg['row'].get('name')} — {lot} шт. Укажите количество, кратное размеру лота. Заявка не подготовлена.", None)
            wanted = lots or pieces // lot
            leg["lots"] = min(wanted, int(min(remaining, per_item or remaining) // leg["unit"]))
            remaining -= leg["unit"] * leg["lots"]
            quantity_reduced = quantity_reduced or leg["lots"] < wanted
    else:
        share = budget / len(legs)
        for leg in legs:
            leg["lots"] = int(share // leg["unit"])
        left = budget - sum(l["unit"] * l["lots"] for l in legs)
        for leg in sorted(legs, key=lambda l: l["yield"] or 0, reverse=True):
            extra = int(left // leg["unit"])
            if extra > 0:
                leg["lots"] += extra
                left -= leg["unit"] * extra
    # Лимит профиля «на одну компанию» действует и на покупку по просьбе: сумма из чата его не отменяет.
    capped: list[str] = []
    dropped: list[str] = []
    if issuer_cap_pct is not None and issuer_cap_pct < 100 and account_total is not None and account_total > 0:
        used = dict(held_by_issuer or {})
        cap = account_total * Decimal(str(issuer_cap_pct)) / 100
        for leg in legs:
            issuer = _issuer(str(leg["row"].get("name") or "")).lower()
            if issuer.upper() == "ОФЗ" or leg["lots"] <= 0:
                continue
            allowed = max(int((cap - used.get(issuer, Decimal(0))) // leg["unit"]), 0)
            if allowed < leg["lots"]:
                leg["lots"] = allowed
                capped.append(str(leg["row"].get("name") or leg["iid"]))
            used[issuer] = used.get(issuer, Decimal(0)) + leg["unit"] * leg["lots"]
        if capped and not any(l["lots"] for l in legs):
            return (f"Покупка не подготовлена: по профилю на одну компанию — не больше {issuer_cap_pct:g}% счёта, "
                    f"а по {_subject(capped, 'dat')} лимит уже выбран. Лимит меняется в профиле.", None)
        dropped = [str(l["row"].get("name") or l["iid"]) for l in legs
                   if l["lots"] <= 0 and str(l["row"].get("name") or l["iid"]) in capped]
        legs = [l for l in legs if l["lots"] > 0 or str(l["row"].get("name") or l["iid"]) not in capped]
    too_small = [l for l in legs if l["lots"] == 0]
    legs = [l for l in legs if l["lots"] > 0]
    min_lot = min((l["unit"] for l in too_small), default=None)
    skipped.extend(("no_money", str(l["row"].get("name"))) for l in too_small)
    if not legs:
        return ("Купить сейчас не получится. " + _skipped_text(skipped, cash, min_lot, budget / max(len(legs) + len(too_small), 1)), None)

    spent = sum(l["unit"] * l["lots"] for l in legs)
    with_yield = [l for l in legs if l["yield"] is not None]
    avg = (sum(Decimal(str(l["yield"])) * l["unit"] * l["lots"] for l in with_yield)
           / sum(l["unit"] * l["lots"] for l in with_yield)) if with_yield else None
    basket = Basket(
        account_id=account_id, title=f"Покупка: {_plural(len(legs), ('выпуск', 'выпуска', 'выпусков'))}",
        budget_rub=float(budget), cash_rub=float(cash), total_rub=float(spent.quantize(Decimal('0.01'))),
        cash_left_rub=float((cash - spent).quantize(Decimal("0.01"))), avg_yield_pct=float(avg.quantize(Decimal("0.01"))) if avg is not None else None,
        warnings=[],
        legs=[BasketLeg(
            instrument_id=l["iid"], name=str(l["row"].get("name") or l["iid"]), isin=str(l["row"].get("isin", "")),
            rating=str(l["row"].get("rating") or ""), yield_pct=round(float(l["yield"]), 2) if l["yield"] is not None else None,
            price_pct=float(l["price"]), price_step=_price_step(l["row"]), maturity=str(l["row"].get("maturityDate", "")),
            call_date=str(l["row"].get("callDate") or "") or None,
            quantity=l["lots"] * int(l["row"].get("lot") or 1), lots=l["lots"],
            amount_rub=float((l["unit"] * l["lots"]).quantize(Decimal("0.01"))),
        ) for l in legs],
    )
    if event_sink:
        event_sink({"id": eid, "tool": "invest_find_instrument", "label": "Готовлю заявки", "status": "done",
                    "detail": f"{_plural(len(legs), ('заявка', 'заявки', 'заявок'))} на {_rub(spent)}", "url": None})
    if len(legs) == 1:
        leg = legs[0]
        what = f"{leg['row'].get('name')} — {leg['lots'] * int(leg['row'].get('lot') or 1)} шт на {_rub(spent)}"
    else:
        what = f"{_plural(len(legs), ('выпуск', 'выпуска', 'выпусков'))} на {_rub(spent)}"
    parts = [f"Готово к покупке: {what}."]
    if quantity_reduced:
        parts.append("Полное количество не помещается в доступные деньги или указанный бюджет. Подготовлено меньше — проверьте количество перед подтверждением.")
    if short_of_cash and not capped:
        parts.append(f"Свободно только {_rub(cash)}, собрал на них.")
    reduced = [name for name in capped if name not in dropped]
    if dropped:
        parts.append(f"По профилю на одну компанию — не больше {issuer_cap_pct:g}% счёта: по "
                     f"{_subject(dropped, 'dat')} лимит уже выбран, их не добавил.")
    if reduced:
        parts.append(f"{'И' if dropped else 'По профилю'} на одну компанию — не больше {issuer_cap_pct:g}% счёта, поэтому по "
                     f"{_subject(reduced, 'dat')} собрал меньше.")
    if skipped:
        parts.append(_skipped_text(skipped, cash, min_lot, budget / max(len(legs) + len(too_small), 1)))
    parts.append("Нажмите «Подтвердить покупку».")
    text_out = " ".join(parts)
    return text_out, basket


def _price_step(row: dict) -> float | None:
    """Шаг цены бумаги из каталога, % номинала."""
    from .portfolio_builder import _money
    return float(_money(row.get("minPriceIncrement"))) or None


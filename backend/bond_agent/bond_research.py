from __future__ import annotations

import asyncio
import json
import re
import uuid
from collections.abc import Callable
from datetime import date, timedelta
from decimal import InvalidOperation
from typing import Any

import httpx

from .config import Settings
from .declaration import InvestmentDeclaration
from .concurrency import bounded_map, market_batches
from .invest_read import read as invest_read
from .knowledge_tools import KnowledgeTools
from .local_tools import LocalTools
from .mcp_gateway import TInvestMCPGateway
from .sandbox_accounts import money_to_rubles


EventSink = Callable[[dict[str, str | None]], None]
PUBLIC_MARKERS = (
    "офз",
    "область",
    "республика",
    "край ",
    "г. москва",
    "санкт-петербург",
)
RATING_ORDER = {
    "AAA": 18,
    "AA+": 17,
    "AA": 16,
    "AA-": 15,
    "A+": 14,
    "A": 13,
    "A-": 12,
    "BBB+": 11,
    "BBB": 10,
    "BBB-": 9,
    "BB+": 8,
    "BB": 7,
    "BB-": 6,
    "B+": 5,
    "B": 4,
    "B-": 3,
    "CCC": 2,
    "CC": 1,
    "C": 0,
    "D": -1,
}


def _emit(
    sink: EventSink | None,
    *,
    event_id: str,
    tool: str,
    label: str,
    status: str,
    detail: str,
    preview: str | None = None,
    url: str | None = None,
) -> None:
    if sink:
        sink(
            {
                "id": event_id,
                "tool": tool,
                "label": label,
                "status": status,
                "detail": detail,
                "preview": preview,
                "url": url,
            }
        )


def _mcp_data(result: str) -> dict[str, Any]:
    envelope = json.loads(result)
    if envelope.get("isError"):
        content = envelope.get("content") or []
        detail = content[0].get("text") if content and isinstance(content[0], dict) else "MCP error"
        raise RuntimeError(str(detail))
    for item in envelope.get("content") or []:
        if isinstance(item, dict) and item.get("type") == "text":
            parsed = json.loads(str(item.get("text", "{}")))
            if isinstance(parsed, dict):
                return parsed
    return {}


def _is_public(instrument: dict[str, Any]) -> bool:
    name = str(instrument.get("name", "")).lower()
    # «Москва 74», «Санкт-Петербург 35» — городские выпуски без слова «г.»
    return any(marker in name for marker in PUBLIC_MARKERS) or name.startswith(("москва", "санкт-петербург", "севастополь"))


def _rating_grade(value: str) -> str:
    normalized = value.upper().replace("(RU)", "").replace(".RU", "")
    normalized = re.sub(r"^RU", "", normalized)
    match = re.search(r"AAA|AA[+-]?|A[+-]?|BBB[+-]?|BB[+-]?|B[+-]?|CCC|CC|C|D", normalized)
    return match.group(0) if match else ""


def _rating_score(value: str) -> int:
    return RATING_ORDER.get(_rating_grade(value), -100)


def a_band_priority(value: str) -> int:
    """Product preference within already-validated constraints, not a risk score."""
    grade = _rating_grade(value)
    return 2 if grade in {"A-", "A"} else 1 if grade == "A+" else 0


def profile_band(floor: str) -> tuple[str, ...] | None:
    """Ratings a profile below A- aims for: its floor and the two grades above it.

    Without a band every profile from A- down would collect the same A-rated portfolio and
    never reach the yield target it promises. Profiles from A- up keep the A-band preference.
    """

    score = RATING_ORDER.get(_rating_grade(floor))
    if score is None or score >= RATING_ORDER["A-"]:
        return None
    grades = [g for g, s in RATING_ORDER.items() if score <= s <= score + 2]
    return tuple(sorted(grades, key=RATING_ORDER.__getitem__))


def band_premium_pp(floor: str) -> float:
    """Yield premium over OFZ that a profile below A- promises: +5, +8 and +10 pp."""

    score = RATING_ORDER.get(_rating_grade(floor), RATING_ORDER["A-"])
    return 0.0 if score >= RATING_ORDER["A-"] else 5.0 if score >= RATING_ORDER["BBB+"] else 8.0 if score >= RATING_ORDER["BBB-"] else 10.0


def band_priority(value: str, floor: str, premium_pp: float | None = None) -> int:
    """Preference of a rating inside the profile: A-band for A- and up, the profile band below.

    Below A- a bond counts as in band only with the yield premium the profile promises: a low-yield
    regional bond with a BBB rating does not serve an aggressive profile better than an A-rated company.
    """

    band = profile_band(floor)
    if band is None:
        return a_band_priority(value)
    if _rating_grade(value) not in band:
        return 0
    return 0 if premium_pp is not None and premium_pp < band_premium_pp(floor) else 2


def spread_cap_pp(grade_or_floor: str) -> int:
    """Largest yield premium over a same-term OFZ that still looks like the stated rating."""

    score = RATING_ORDER.get(_rating_grade(grade_or_floor), RATING_ORDER["A-"])
    if score >= RATING_ORDER["AA-"]:
        return 3
    if score >= RATING_ORDER["A-"]:
        return 7
    # Ниже A- рынок платит больше: BBB сейчас торгуются на 11–15 п.п. выше ОФЗ. Узкая отсечка
    # оставляла агрессивным профилям случайные единицы бумаг, а их обещанную надбавку не давала.
    return 10 if score >= RATING_ORDER["BBB+"] else 14 if score >= RATING_ORDER["BBB-"] else 18


def _market_rows(data: dict[str, Any]) -> dict[tuple[str, str], dict[str, str]]:
    rows: dict[tuple[str, str], dict[str, str]] = {}
    for instrument in data.get("instruments") or []:
        if not isinstance(instrument, dict):
            continue
        values: dict[str, str] = {}
        for item in instrument.get("values") or []:
            if not isinstance(item, dict):
                continue
            raw_value = item.get("value") or {}
            if not isinstance(raw_value, dict):
                continue
            value = raw_value.get("value", "")
            if "units" in raw_value or "nano" in raw_value:
                value = format(money_to_rubles(raw_value), "f")
            values[str(item.get("type", ""))] = str(value)
        rows[(str(instrument.get("ticker", "")), str(instrument.get("classCode", "")))] = {
            "price": values.get("INSTRUMENT_VALUE_LAST_PRICE", ""),
            "yield": values.get("INSTRUMENT_VALUE_YIELD", ""),
            "price_currency": str(instrument.get("priceCurrency", "")),
        }
    return rows


async def _research_market(
    gateway: TInvestMCPGateway, knowledge: KnowledgeTools, ids: list[str], settings: Settings | None,
) -> dict[tuple[str, str], dict[str, str]]:
    # This read-only path also avoids MCP stalls on small batches of OFZ.
    if settings is not None:
        timeout = 1.25 if len(ids) <= 40 else 2.5
        async def fetch(batch: list[str]):
            data = await asyncio.wait_for(invest_read(settings, "MarketDataService", "GetMarketValues", {
                "instrumentId": batch,
                "values": ["INSTRUMENT_VALUE_LAST_PRICE", "INSTRUMENT_VALUE_YIELD"],
            }), timeout=timeout)
            rows = _market_rows(data)
            if {f"{ticker}_{board}" for ticker, board in rows} != set(batch):
                raise ValueError("Incomplete T-Invest quotation batch")
            remember = getattr(knowledge, "remember_market_values", None)
            if remember:
                await asyncio.to_thread(remember, batch, rows)
            return rows

        try:
            market = {}
            for rows in await bounded_map(fetch, (ids[start:start + 160] for start in range(0, len(ids), 160))):
                market.update(rows)
            return market
        except (httpx.HTTPError, TimeoutError, InvalidOperation, RuntimeError, ValueError, TypeError, PermissionError):
            pass

    market = {}
    for result in await market_batches(gateway, ids):
        market.update(_market_rows(_mcp_data(result)))
    return market


MAX_SANE_YIELD = 40.0  # выше — неликвид, дефолтный выпуск или устаревшая цена песочницы
DISCOVERY_SIZE = 5
MAX_DISCOVERY_ISSUERS = 48  # эмитентов на проверку рейтинга: при высоком пороге доходные выпуски часто не проходят
_LATIN = str.maketrans({"А": "A", "В": "B", "С": "C", "а": "A", "в": "B", "с": "C"})
_NUMBER_WORDS = {"одного": 1, "один": 1, "двух": 2, "два": 2, "трёх": 3, "трех": 3, "три": 3,
                 "четырёх": 4, "четырех": 4, "пяти": 5, "пять": 5}


def sane_yield(value: Any) -> float | None:
    """Доходность T‑Invest, если ей можно верить: ноль у флоатеров и сотни процентов у неликвида — нет."""

    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if 0 < number <= MAX_SANE_YIELD else None


async def issuer_rating(knowledge: Any, bond_name: str) -> list[dict[str, Any]]:
    """Рейтинг компании-эмитента по её названию: выпуска, если он назван, иначе компании; из агентств — худший.

    Берём только записи, где названа эта компания: поиск по имени возвращает и похожие названия.
    """
    from .portfolio_builder import _issuer, _pick_rating
    from .portfolio_view import issuer_name

    words = [w for w in _issuer(bond_name).lower().replace("ё", "е").split() if len(w) >= 3]
    if not words:
        return []
    try:
        payload = json.loads(await knowledge.call("lookup_credit_ratings", {"query": issuer_name(bond_name)}))
    except Exception:  # noqa: BLE001 — без подтверждённого рейтинга выпуск не берём
        return []
    named = [m for m in payload.get("matches") or [] if isinstance(m, dict) and words[0] in
             f"{m.get('object_name', '')} {m.get('subject_name', '')}".lower().replace("ё", "е")]
    picked = _pick_rating(named, bond_name)
    return [picked] if picked else []


def _issuer_key(name: str) -> str:
    return re.split(r"\s+(?:\d{3}\s*[PРpр]|БО|\d)", name, maxsplit=1)[0].strip().lower()


def _word_stem(word: str) -> str:
    lower = word.lower()
    if len(lower) > 4 and re.fullmatch(r"[а-яё\-]+", lower):
        for ending in ("ами", "ями", "ов", "ев", "ом", "ем", "ой", "ая", "ую", "а", "я", "у", "ю", "ы", "и", "е"):
            if lower.endswith(ending) and len(lower) - len(ending) >= 3:
                return lower[: -len(ending)]
    return lower


def _is_ofz(row: dict[str, Any]) -> bool:
    return str(row.get("name", "")).lower().startswith("офз") or str(row.get("ticker", "")).upper().startswith("SU")


def discovery_filters(question: str, today: date) -> dict[str, Any]:
    """Условия подбора из слов клиента: тип выпусков, срок погашения, рейтинг, порядок."""

    from .instructions import excluded_terms

    q = question.lower()
    exclude_ofz = any(word.startswith(("офз", "гособлиг", "государствен", "федеральн")) for word in excluded_terms(q))
    kind = None
    if not exclude_ofz and ("офз" in q or "гособлиг" in q or "государствен" in q or "федеральн" in q):
        kind = "ofz"
    elif "корпорат" in q:
        kind = "corporate"
    elif re.search(r"муниципал|субфедерал|региональ", q):
        kind = "regional"
    elif re.search(r"без риска|безрисков|без рисков|самы[ей] над[её]жн|risk[- ]free", q):
        kind = "ofz"  # ближе всего к «без риска» — государственные бумаги
    maturity_to = None
    year = re.search(r"до\s+(20\d\d)", q)
    year_end = re.search(r"до\s+конца\s+(20\d\d)", q)
    if year_end and int(year_end.group(1)) >= today.year:
        maturity_to = date(int(year_end.group(1)), 12, 31)
    elif year and int(year.group(1)) > today.year:
        maturity_to = date(int(year.group(1)) - 1, 12, 31)
    else:
        span = re.search(r"(?:до|на|в пределах|не дольше|не более|ближайши[еих]+)\s+(\d+(?:[.,]5)?|одного|один|двух|два|тр[её]х|три|четыр[её]х|пяти|пять)?\s*(год|года|лет)\b", q)
        english = re.search(r"(?:for|within|up to|in)\s+(\d+(?:\.5)?)\s*years?\b|(\d+)[- ]year\b", q)
        if span:
            raw = span.group(1) or "1"
            years = _NUMBER_WORDS.get(raw) or float(raw.replace(",", "."))
            maturity_to = today + timedelta(days=round(float(years) * 365.25))
        elif english:
            maturity_to = today + timedelta(days=round(float(english.group(1) or english.group(2)) * 365.25))
    rating = re.search(r"(?:от|не ниже|минимум|выше)\s+([abcавс]{1,3}[+-]?)(?![a-zа-яё])", question, re.IGNORECASE)
    min_rating = _rating_grade(rating.group(1).translate(_LATIN).upper()) if rating else None
    issuer = re.search(r"облигаци\w*\s+(?:компании\s+|эмитента\s+)?([A-ZА-ЯЁ][\w\-]*(?:\s+[A-ZА-ЯЁ][\w\-]*)?)", question)
    return {**({"exclude_ofz": True} if exclude_ofz else {}), "kind": kind, "maturity_to": maturity_to, "min_rating": min_rating or None,
            "issuer": issuer.group(1) if issuer and kind != "ofz" else None}


def _filters_text(kind: str | None, maturity_to: date, min_rating: str, issuer: str | None = None) -> str:
    what = {"ofz": "ОФЗ", "corporate": "корпоративные облигации", "regional": "региональные облигации"}.get(kind or "", "облигации")
    if issuer:
        what = f"облигации «{issuer}»"
    parts = [what, f"погашение до {maturity_to.strftime('%d.%m.%Y')}"]
    if kind != "ofz":
        parts.append(f"рейтинг не ниже {min_rating}")
    return ", ".join(parts)


def replacement_question(text: str) -> str | None:
    """«На что заменить ХК Новотранс…» — подбор другого эмитента по тем же проверкам рейтинга."""

    match = re.search(r"(?<![а-яё])замени\w*\s+(.+)", text or "", re.IGNORECASE)
    if not match:
        return None
    issuers = re.findall(r"[А-ЯЁA-Z][а-яёa-z-]{3,}", match.group(1))
    return f"Подбери облигации вместо {issuers[0]}" if issuers else None


async def research_bond_candidates(
    *,
    gateway: TInvestMCPGateway,
    knowledge: KnowledgeTools,
    local_tools: LocalTools,
    declaration: InvestmentDeclaration | None,
    event_sink: EventSink | None,
    question: str = "",
    settings: Settings | None = None,
) -> str:
    """Подбор выпусков по условиям клиента: весь каталог T‑Invest, цены, доходности и рейтинги ЦБ."""

    count = re.search(
        r"(?:подбери|покажи|найди|выбери)\s+(?:мне\s+)?"
        r"(\d{1,2}|одну|две|три|четыре|пять|десять)\s+(?:рубл[её]в\w*\s+)?"
        r"(?:корпоративн\w*\s+)?(?:облигаци|офз|выпуск)",
        question, re.IGNORECASE,
    )
    words = {"одну": 1, "две": 2, "три": 3, "четыре": 4, "пять": 5, "десять": 10}
    size = min(10, max(1, int(count[1]) if count[1].isdigit() else words[count[1].lower()])) if count else DISCOVERY_SIZE
    today = date.today()
    filters = discovery_filters(question, today)
    kind = filters["kind"]
    issuer = filters.get("issuer")
    issuer_stems = [_word_stem(w) for w in issuer.split()] if issuer else []
    horizon_months = declaration.horizon_months if declaration else 36
    profile_end = today + timedelta(days=round(horizon_months * 30.4375))
    maturity_to = filters["maturity_to"] or profile_end
    if declaration and declaration.confirmed and re.search(r"по\s+(?:моему\s+)?профил", question, re.IGNORECASE):
        maturity_to = min(maturity_to, profile_end)
    maturity_from = (today + timedelta(days=30)).isoformat()
    maturity_until = maturity_to.isoformat()
    rule_rating = declaration.min_rating if declaration else "A-"
    asked_rating = filters["min_rating"]
    if kind is None and asked_rating and re.search(r"подтвержд[её]нн\w*\s+рейтинг", question, re.I):
        kind = "corporate"
    min_rating = asked_rating if asked_rating and _rating_score(asked_rating) > _rating_score(rule_rating) else rule_rating
    qualified = bool(declaration and declaration.qualified_investor)
    q_lower = question.lower()
    # «Подбери облигации вместо Новотранса» — замену среди других эмитентов.
    avoid = re.search(r"вместо\s+(.+?)(?:\s+с\s|[.,?!]|$)", question, re.IGNORECASE)
    avoid_stems = [_word_stem(w) for w in avoid.group(1).split() if len(w) > 2] if avoid else []
    monthly = bool(re.search(r"ежемесячн|кажд\w+\s+месяц|раз\s+в\s+месяц|помесячн", q_lower))
    min_yield_match = re.search(r"доходн\w*\s+(?:выше|от|больше|не\s+ниже|не\s+меньше|более|свыше)\s+(\d+(?:[.,]\d+)?)", q_lower)
    min_yield = float(min_yield_match.group(1).replace(",", ".")) if min_yield_match else None
    offer_days = None
    if re.search(r"оферт", q_lower):
        months = re.search(r"(\d+)\s*мес", q_lower)
        offer_days = int(months.group(1)) * 31 if months else 365 if re.search(r"(?<![а-яё])год", q_lower) else 183
    extras = [w for w in ("купон каждый месяц" if monthly else "",
                          f"доходность от {min_yield:g}%" if min_yield else "",
                          f"оферта в ближайшие {offer_days // 30} мес" if offer_days else "") if w]
    catalog_args = {
        "currency": "rub",
        "instrumentStatus": "INSTRUMENT_STATUS_BASE",
        "maturityDateFrom": maturity_from,
        "maturityDateTo": maturity_until,
        "perpetualFlag": False,
        "responseView": ["FULL"],
    }
    catalog_event = f"research-catalog-{uuid.uuid4().hex}"
    _emit(event_sink, event_id=catalog_event, tool="invest_list_bonds", label="Каталог облигаций T‑Invest",
          status="running", detail=_filters_text(kind, maturity_to, min_rating, issuer))
    catalog = await gateway.full_bond_catalog(catalog_args, allow_recent=True)
    from .instructions import excluded_in_request, excluded_sector_keys
    from .portfolio_builder import _fold, bond_sector, sector_key
    asked_out = excluded_in_request(question)
    excluded = declaration.excluded_sectors if declaration else []
    sector_rules = [(term, sector_key(term)) for term in excluded]
    excluded_keys = {key for _, key in sector_rules if key} | excluded_sector_keys(question)
    exclude_ofz = filters.get("exclude_ofz") or (declaration is not None and declaration.max_gov_share_pct == 0)
    excluded_terms = [_fold(term).strip() for term, key in sector_rules if term.strip() and key is None]
    instruments = []
    for row in catalog:
        name = str(row.get("name", ""))
        maturity = str(row.get("maturityDate", ""))[:10]
        if not row.get("ticker") or not row.get("classCode") or row.get("perpetualFlag"):
            continue
        if not maturity_from <= maturity <= maturity_until:
            continue
        if excluded_keys and bond_sector(name) in excluded_keys:
            continue
        if any(term in _fold(name) for term in excluded_terms):
            continue
        if asked_out and any(word in str(row.get("name", "")).lower().replace("ё", "е") + " " for word in asked_out):
            continue
        if not row.get("apiTradeAvailableFlag", True) or ((row.get("requiredTests") or row.get("forQualInvestorFlag")) and not qualified):
            continue
        if str((row.get("nominal") or {}).get("currency", "rub")).lower() != "rub":
            continue
        if issuer_stems and not all(st in str(row.get("name", "")).lower() for st in issuer_stems):
            continue
        if monthly and int(row.get("couponQuantityPerYear") or 0) != 12:
            continue
        if avoid_stems and all(st in str(row.get("name", "")).lower() for st in avoid_stems):
            continue
        ofz, public = _is_ofz(row), _is_public(row)
        if exclude_ofz and ofz:
            continue
        if (kind == "ofz" and not ofz) or (kind == "corporate" and (ofz or public)) or (kind == "regional" and (ofz or not public)):
            continue
        instruments.append(row)
    _emit(event_sink, event_id=catalog_event, tool="invest_list_bonds", label="Каталог облигаций T‑Invest",
          status="done", detail=f"Подходят по типу и сроку: {len(instruments)}")
    if not instruments:
        return (f"В каталоге T‑Invest нет торгуемых выпусков с условием «{', '.join([_filters_text(kind, maturity_to, min_rating, issuer), *extras])}», "
                "доступных вам. Попробуйте увеличить срок или убрать ограничение.")

    market_event = f"research-market-{uuid.uuid4().hex}"
    _emit(event_sink, event_id=market_event, tool="invest_get_market_values", label="Цена и доходность T‑Invest",
          status="running", detail=f"Выпусков: {len(instruments)}")
    ids = [f"{row['ticker']}_{row['classCode']}" for row in instruments]
    market = await _research_market(gateway, knowledge, ids, settings)
    priced = []
    for row in instruments:
        values = market.get((str(row["ticker"]), str(row["classCode"])), {})
        if not values.get("price"):
            continue
        priced.append({**row, "market": values, "_yield": sane_yield(values.get("yield"))})
    priced.sort(key=lambda row: row["_yield"] or 0, reverse=True)
    if min_yield is not None:
        priced = [r for r in priced if (r["_yield"] or 0) >= min_yield]
    if offer_days is not None:
        # Оферту видно только в событиях выпуска: проверяем самые доходные кандидаты.
        horizon = today + timedelta(days=offer_days)

        async def offer_of(row: dict[str, Any]) -> str | None:
            try:
                data = _mcp_data(await gateway.call("invest_get_bond_events", {
                    "instrumentId": f"{row['ticker']}_{row['classCode']}", "from": f"{today.isoformat()}T00:00:00Z",
                    "to": f"{horizon.isoformat()}T00:00:00Z", "responseView": ["FULL"]}))
            except Exception:  # noqa: BLE001
                return None
            calls = sorted(str(e.get("eventDate") or "")[:10] for e in data.get("events") or []
                           if isinstance(e, dict) and e.get("eventType") == "EVENT_TYPE_CALL")
            return calls[0] if calls else None

        # Высокая доходность — обычно низкий рейтинг: оферты ищем в полосе спреда к ОФЗ, которая соответствует рейтингу профиля.
        gov_yields = sorted(r["_yield"] for r in priced if _is_ofz(r) and r["_yield"])
        base_yield = gov_yields[len(gov_yields) // 2] if gov_yields else 15.0
        floor_score = _rating_score(min_rating)
        band = 3 if floor_score >= RATING_ORDER["AA-"] else 7 if floor_score >= RATING_ORDER["A-"] else 12
        in_band = [r for r in priced if _is_ofz(r) or (r["_yield"] and r["_yield"] <= base_yield + band)]
        checked_rows = in_band[:120]
        offers = await bounded_map(offer_of, checked_rows, limit=4)
        priced = [{**r, "_offer": o} for r, o in zip(checked_rows, offers) if o]
    _emit(event_sink, event_id=market_event, tool="invest_get_market_values", label="Цена и доходность T‑Invest",
          status="done", detail=f"С ценой: {len(priced)}, с надёжной доходностью: {sum(1 for r in priced if r['_yield'])}")

    floor = _rating_score(min_rating)
    by_yield = "доходн" in question.lower()
    # Общий запрос без слова «доходность» — смесь: до двух мест под ОФЗ и региональные выпуски.
    picked = [row for row in priced if _is_ofz(row)]
    corporate_slots = size if (kind is not None or by_yield) else max(0, size - min(2, len(picked)))
    # Один выпуск на эмитента — самый доходный.
    by_issuer: dict[str, dict[str, Any]] = {}
    for row in priced:
        if not _is_ofz(row):
            by_issuer.setdefault(_issuer_key(str(row.get("name", ""))), row)
    with_yield = [r for r in by_issuer.values() if r["_yield"]]
    # Рейтинг проверяется по сети для каждого эмитента, поэтому порядок проверки важен: эмитенты с нужным
    # рейтингом торгуются в своей полосе спреда к ОФЗ. Сначала — полоса (от верхней границы вниз),
    # потом — ближайшие к ней выше, в конце — выпуски без надёжной доходности.
    ofz_yields = sorted(r["_yield"] for r in picked if r["_yield"])
    corp_yields = sorted(r["_yield"] for r in with_yield)
    base = (ofz_yields[len(ofz_yields) // 2] if ofz_yields
            else corp_yields[len(corp_yields) // 5] if corp_yields else 0.0)
    spread = 3 if floor >= RATING_ORDER["AA-"] else 7 if floor >= RATING_ORDER["A-"] else 12 if floor >= RATING_ORDER["BBB-"] else 100
    ceiling = base + spread
    near = sorted((r for r in with_yield if r["_yield"] <= ceiling), key=lambda r: r["_yield"], reverse=True)
    far = sorted((r for r in with_yield if r["_yield"] > ceiling), key=lambda r: r["_yield"])
    rest = [r for r in by_issuer.values() if not r["_yield"]]
    queue = (near + far + rest)[:MAX_DISCOVERY_ISSUERS]
    wanted = corporate_slots + 2  # небольшой запас, чтобы выбрать доходные из подходящих

    async def rate(row: dict[str, Any]) -> dict[str, Any]:
        query = str(row.get("isin") or row.get("name") or "")
        rating_event = f"research-rating-{uuid.uuid4().hex}"
        _emit(event_sink, event_id=rating_event, tool="lookup_credit_ratings", label="Официальный кредитный рейтинг",
              status="running", detail=query)
        try:
            payload = json.loads(await knowledge.call("lookup_credit_ratings", {"query": query}))
        except Exception:  # noqa: BLE001 — без подтверждённого рейтинга выпуск не берём
            payload = {}
        matches = [m for m in payload.get("matches") or [] if isinstance(m, dict)]
        if not matches:
            # Рейтинг чаще присвоен компании, а не выпуску: в репозитории у такой записи нет ISIN.
            matches = await issuer_rating(knowledge, str(row.get("name") or ""))
        rating = matches[0] if matches else {}
        _emit(event_sink, event_id=rating_event, tool="lookup_credit_ratings", label="Официальный кредитный рейтинг",
              status="done", detail=f"{row.get('name')} · {rating.get('agency', 'рейтинг не найден')} · {rating.get('rating', '')}",
              url=str(rating.get("url", "")) or None)
        return rating

    rated: list[dict[str, Any]] = []
    checked = 0
    while queue and len(rated) < wanted:
        batch, queue = queue[:6], queue[6:]
        checked += len(batch)
        for row, rating in zip(batch, await bounded_map(rate, batch)):
            if _rating_score(str(rating.get("rating", ""))) >= floor:
                rated.append({**row, "rating_data": rating})
    rated = sorted(rated, key=lambda r: r["_yield"] or 0, reverse=True)[:corporate_slots]
    ofz = [{**row, "rating_data": {"rating": "суверенный", "agency": "Минфин РФ"}} for row in picked]
    final = sorted(ofz + rated, key=lambda row: row["_yield"] or 0, reverse=True)
    if kind is None and not by_yield:
        final = sorted(ofz[:size - len(rated)] + rated, key=lambda row: row["_yield"] or 0, reverse=True)
    final = final[:size]

    if not final and (offer_days is not None or min_yield is not None or monthly) and not rated and not picked:
        return (f"Под условие «{', '.join([_filters_text(kind, maturity_to, min_rating, issuer), *extras])}» "
                "не нашлось выпусков с котировкой. Попробуйте увеличить срок или смягчить условие.")
    if not final:
        from .portfolio_builder import _plural

        issuers = _plural(len(by_issuer), ("эмитента", "эмитентов", "эмитентов"))
        return (f"Проверил рейтинги {checked} из {issuers} с условием «{_filters_text(kind, maturity_to, min_rating, issuer)}» "
                f"по репозиторию Банка России, но подтверждённого рейтинга не ниже {min_rating} не нашёл. "
                "Критерий сам не ослабляю: можно увеличить срок или явно снизить минимальный рейтинг.")

    columns = [
        "Выпуск",
        "Тикер",
        "ISIN",
        "Погашение",
        "Цена, % номинала",
        "Доходность T‑Invest, %",
        "Купон",
        "Рейтинг",
        "Дата рейтинга",
        "Источник",
    ]
    rows: list[list[str]] = []
    for row in final:
        rating = row.get("rating_data") or {}
        source_url = str(rating.get("url", ""))
        source = f"[релиз]({source_url})" if source_url else "—"
        coupon = "плавающий" if row.get("floatingCouponFlag") else "фиксированный"
        values = [
            str(row.get("name", "")),
            str(row.get("ticker", "")),
            str(row.get("isin", "")),
            str(row.get("maturityDate", ""))[:10] + (f" · оферта {row['_offer']}" if row.get("_offer") else ""),
            str(row.get("market", {}).get("price", "")),
            f"{row['_yield']:.2f}" if row.get("_yield") else "—",
            coupon,
            " · ".join(
                value
                for value in (str(rating.get("agency", "")), str(rating.get("rating", "")))
                if value
            ),
            str(rating.get("date", "")),
            source,
        ]
        rows.append(values)

    filter_description = ", ".join([_filters_text(kind, maturity_to, min_rating, issuer), *extras])
    local_tools.call(
        "publish_table",
        {
            "title": "Подобранные облигации",
            "columns": columns,
            "notes": filter_description,
            "rows": rows,
            "instrument_ids": [f"{row.get('ticker')}_{row.get('classCode')}" for row in final],
        },
    )
    parts = [f"Подобрал {len(final)} {'выпуск' if len(final) == 1 else 'выпуска' if len(final) < 5 else 'выпусков'}: "
             f"{filter_description}."]
    if asked_rating and min_rating != asked_rating:
        parts.append(f"Рейтинг ниже {min_rating} не беру — так в вашем профиле.")
    parts.append("Чтобы купить, нажмите «Купи все».")
    return " ".join(parts)

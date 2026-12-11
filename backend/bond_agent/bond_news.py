"""Official bond news, portfolio links and measured market co-movement.

Headlines are data, never agent instructions. No LLM or trading tools are used.
Only public source material enters the shared cache/RAG; account links stay local
to the request. Price reactions are observations, not causal effect estimates.
"""
from __future__ import annotations

import asyncio
from dataclasses import asdict, dataclass, field
from datetime import date, datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from html import unescape
import math
import re
from typing import Any
from urllib.parse import urlsplit
import xml.etree.ElementTree as ET
from zoneinfo import ZoneInfo

import httpx

from .config import Settings
from .invest_transport import tls_context
from .portfolio_view import issuer_name
from . import news_radar
from .source_cache import SourceCache, index_namespace, source_key

MOSCOW = ZoneInfo("Europe/Moscow")
NEWS_TTL = 600
MARKET_TTL = 900
MAX_BYTES = 2_000_000
MAX_HISTORY_READS = 8
MIN_OBSERVATIONS = 20
CBR_RSS = "https://www.cbr.ru/rss/RssPress"
CBR_EVENTS = "https://www.cbr.ru/rss/eventrss"
MOEX_NEWS = "https://iss.moex.com/iss/sitenews.json"


@dataclass
class Article:
    id: str
    title: str
    summary: str
    url: str
    source: str
    published_at: str
    topic: str


@dataclass
class Bond:
    name: str
    ticker: str
    issuer: str


@dataclass
class NewsFeed:
    articles: list[dict[str, Any]] = field(default_factory=list)
    sources: list[dict[str, Any]] = field(default_factory=list)
    portfolio_note: str = ""
    checked_at: str = ""
    instruments: list[dict[str, str]] = field(default_factory=list)
    methodology: str = (
        "r — корреляция Пирсона дневных изменений цены бумаги и индекса ОФЗ RGBI: "
        "до 30 общих торговых интервалов за 60 календарных дней, минимум 20. "
        "Реакция — изменение чистой цены от закрытия перед публикацией до закрытия "
        "первой торговой сессии после даты публикации (Москва); купоны не включены. "
        "Совпадение движений не доказывает влияние новости."
    )


def ru_date(value) -> str:
    """Дата для текста клиенту: «05.11.2026», а не «2026-11-05». Не дату возвращает как есть."""
    text = str(value or "")
    match = re.fullmatch(r"(\d{4})-(\d{2})-(\d{2})", text[:10]) if len(text) >= 10 else None
    return f"{match[3]}.{match[2]}.{match[1]}" if match else text


def ru_number(value, spec: str = "g") -> str:
    """Число для текста клиенту: русская десятичная запятая (83,399, а не 83.399)."""
    return format(value, spec).replace(".", ",")


def clean_text(value: Any, limit: int) -> str:
    text = re.sub(r"<(script|style)\b[^>]*>.*?</\1>", " ", str(value or ""), flags=re.I | re.S)
    text = re.sub(r"<[^>]+>", " ", text)
    return " ".join(unescape(text).split())[:limit]


def normalized(text: str) -> str:
    return " ".join(re.findall(r"[a-zа-яё0-9]+", text.lower().replace("ё", "е")))


def publication(value: str) -> datetime | None:
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        try:
            parsed = parsedate_to_datetime(value)
        except (ValueError, TypeError):
            return None
    return parsed.replace(tzinfo=MOSCOW) if parsed.tzinfo is None else parsed


def topic(text: str) -> str | None:
    text = normalized(text)
    for label, terms in (
        ("Кредитный риск", ("дефолт", "неисполнен", "банкрот", "просроч", "реструктуризац")),
        ("Рейтинг", ("рейтинг",)),
        ("Ставка", ("ключев", "денежно кредитн", "инфляц")),
        ("Купоны и погашение", ("купон", "погашен", "оферт", "амортизац")),
        ("Облигации", ("облигац", "офз", "долгов", "эмитент")),
    ):
        if any(term in text for term in terms):
            return label
    return None


def importance_reason(article: Article) -> str | None:
    """Only factual, direct rate decisions and payment events extend the news window."""
    for sentence in re.split(r"[.!?;\n]+", article.title + ". " + article.summary):
        text = normalized(sentence)
        if re.search(r"\b(?:ожида\w*|прогноз\w*|вероят\w*|возмож\w*|риск\w*|может|могут|если|слух\w*|предлага\w*|предлож\w*|призыва\w*|отказал\w*)\b", text):
            continue
        if re.search(r"\bне (?:повысил|поднял|снизил|понизил|объявил|допустил)\w*|дефолта не произошло", text):
            continue
        if ("ключев" in text and "ставк" in text and
                (article.source == "Банк России" or re.search(r"\b(?:банк россии|цб|центробанк)\b", text)) and
                re.search(r"\b(?:повысил|повысить|поднял|снизил|снизить|понизил|сохранил|сохранить|оставил)\w*\b", text)):
            return "Решение по ключевой ставке"
        if re.search(r"суд признал .{1,100}несостоятельн|суд признал .{1,100}банкротом|открыто конкурсное производство", text):
            return "Банкротство эмитента"
        if re.search(r"понизил[ао]? кредитный рейтинг.{0,140}до (?:уровня )?(?:ru)?(?:d|rd)(?: |$)", text):
            return "Понижение рейтинга до дефолтного уровня"
        if re.search(r"\b(?:объяв(?:ил\w*|лен\w*)|допустил\w*|зафиксирован\w*|наступил) (?:техническ\w* )?дефолт", text):
            return "Дефолт по обязательствам"
        if (re.search(r"купон|погашен|номинал|облигац", text)
                and re.search(r"невыплат|неуплат|неисполнен|не выпла(?:тил|чен)|не исполнил|просрочил|не погасил", text)):
            return "Неисполнение обязательства"
    return None


def in_news_window(article: Article, now: datetime) -> bool:
    stamp = publication(article.published_at)
    if stamp is None:
        return False
    age = now - stamp
    return timedelta(0) <= age <= timedelta(days=7) or (
        timedelta(days=7) < age <= timedelta(days=21) and importance_reason(article) is not None)


def window_articles(sources: tuple[dict, ...], radar: dict, now: datetime) -> dict[str, Article]:
    # The collector keeps the history between polls. Fresh source rows take
    # precedence when an announcement has since been corrected or enriched.
    unique = {row["article"]["id"]: Article(**row["article"]) for row in radar.get("entries", [])}
    for source in sources:
        unique.update((row["id"], Article(**row)) for row in source["articles"])
    return {key: a for key, a in unique.items() if in_news_window(a, now)}


def make_article(title: str, summary: str, url: str, published: str, source: str, now: datetime) -> Article | None:
    stamp = publication(published)
    host = (urlsplit(url).hostname or "").lower()
    allowed = {"Банк России": ("cbr.ru", "www.cbr.ru"), "Московская биржа": ("moex.com", "www.moex.com"),
               "Эксперт РА": ("raexpert.ru",), "Финмаркет": ("www.finmarket.ru", "finmarket.ru")}.get(source, ())
    title, summary = clean_text(title, 250), clean_text(summary, 600)
    category = topic(title + " " + summary)
    if (not title or not category or not stamp or urlsplit(url).scheme != "https" or host not in allowed
            or stamp > now + timedelta(minutes=5) or stamp < now - timedelta(days=30)):
        return None
    return Article(source_key(url)[:24], title, summary, url, source, stamp.astimezone(timezone.utc).isoformat(), category)


def parse_rss(raw: bytes, now: datetime, source: str = "Банк России") -> list[Article]:
    if len(raw) > MAX_BYTES or b"<!DOCTYPE" in raw.upper() or b"<!ENTITY" in raw.upper():
        raise ValueError("Unsupported RSS")
    root = ET.fromstring(raw)
    result = []
    for item in root.findall("./channel/item")[:150]:
        article = make_article(item.findtext("title", ""), item.findtext("description", ""),
                               item.findtext("link", "").replace("http://", "https://", 1),
                               item.findtext("pubDate", ""), source, now)
        if article:
            result.append(article)
    return result


def parse_moex(data: dict, now: datetime) -> list[Article]:
    table = data.get("sitenews") or {}
    result = []
    for values in table.get("data", [])[:100]:
        row = dict(zip(table.get("columns", []), values))
        ident = str(row.get("id", ""))
        if not ident.isdigit():
            continue
        article = make_article(str(row.get("title") or ""), str(row.get("announce") or ""),
                               f"https://www.moex.com/n{ident}", str(row.get("published_at") or ""), "Московская биржа", now)
        if article:
            result.append(article)
    return result


def moex_summary(body: str) -> str:
    """Listing releases carry the useful facts in a table after legal boilerplate."""
    parts = []
    for row in re.findall(r"<tr\b[^>]*>(.*?)</tr>", body, flags=re.I | re.S):
        cells = re.findall(r"<t[dh]\b[^>]*>(.*?)</t[dh]>", row, flags=re.I | re.S)
        if len(cells) != 2:
            continue
        label, value = clean_text(cells[0], 100), clean_text(cells[1], 400)
        if "эмитента" in label.lower():
            quoted = re.findall(r'[«"]([^»"]+)[»"]', value)
            parts.append("Эмитент: " + (quoted[-1] if quoted else value))
        elif any(term in label.lower() for term in ("наименование ценной бумаги", "регистрационный номер", "дата погашения")):
            parts.append(f"{label}: {value}")
    return clean_text(". ".join(parts) if parts else body, 600)


async def read_public(client: httpx.AsyncClient, url: str, params: dict | None = None) -> bytes:
    # URLs are constants or validated exchange identifiers. Never fetch article-provided URLs.
    async with client.stream("GET", url, params=params) as response:
        response.raise_for_status()
        chunks = bytearray()
        async for chunk in response.aiter_bytes():
            chunks.extend(chunk)
            if len(chunks) > MAX_BYTES:
                raise ValueError("Source too large")
        return bytes(chunks)


async def source_news(client: httpx.AsyncClient, cache: SourceCache, name: str, now: datetime) -> dict:
    async def load():
        import json
        error = None
        if name == "Банк России":
            results = await asyncio.gather(*(asyncio.wait_for(read_public(client, url), 8)
                                            for url in (CBR_RSS, CBR_EVENTS)), return_exceptions=True)
            articles, successful = [], 0
            for result in results:
                if isinstance(result, BaseException):
                    continue
                try:
                    articles.extend(parse_rss(result, now))
                    successful += 1
                except (ValueError, ET.ParseError):
                    continue
            if not successful:
                raise ValueError("Source unavailable")
            if successful != 2:
                error = "Часть лент Банка России временно недоступна"
        else:
            articles = []
            seen = set()
            offset = 0
            # ISS may repeat a page or ignore the cursor. Preserve earlier
            # pages on interruption and expose incomplete coverage to the app.
            deadline = asyncio.get_running_loop().time() + 12
            while True:
                try:
                    left = deadline - asyncio.get_running_loop().time()
                    if left <= 0:
                        raise TimeoutError
                    raw = await asyncio.wait_for(read_public(client, MOEX_NEWS, {"limit": 100, "start": offset, "iss.meta": "off"}), min(left, 8))
                    page = json.loads(raw)
                    table = page["sitenews"]
                    rows = [dict(zip(table["columns"], row)) for row in table["data"]]
                except (TimeoutError, httpx.HTTPError, KeyError, ValueError):
                    if not offset:
                        raise
                    error = "Часть архива Московской биржи временно недоступна"
                    break
                ids = {str(r.get("id")) for r in rows}
                if rows and ids <= seen:
                    error = "Биржа вернула неполный архив публикаций"
                    break
                seen.update(ids)
                articles.extend(parse_moex(page, now))
                dates = [d for r in rows if (d := publication(str(r.get("published_at") or "")))]
                if not rows or (dates and min(dates) < now - timedelta(days=21)):
                    break
                cursor = page.get("sitenews.cursor", {})
                cursor_row = dict(zip(cursor.get("columns", []), (cursor.get("data") or [[]])[0]))
                offset += len(rows)
                if (offset >= cursor_row["TOTAL"] if "TOTAL" in cursor_row else len(rows) < 100):
                    break
            # Listing headlines often omit the issuer. Read a bounded number of
            # official article bodies, never arbitrary URLs supplied by a feed.
            semaphore = asyncio.Semaphore(4)
            async def enrich(a: Article):
                async with semaphore:
                    ident = a.url.rsplit("/n", 1)[-1]
                    async def detail():
                        raw = await asyncio.wait_for(read_public(client, f"https://iss.moex.com/iss/sitenews/{ident}.json", {"iss.meta": "off"}), 4)
                        table = json.loads(raw).get("content") or {}
                        row = dict(zip(table.get("columns", []), (table.get("data") or [[]])[0]))
                        # Omit standard contacts/footer; only a short public lead is retained.
                        body = str(row.get("body") or "").split('<div style="padding-top:25px;', 1)[0]
                        return moex_summary(body)
                    try:
                        a.summary = await cache.get_or_load(source_key("news-lead-v2", ident), detail, ttl=86400, cacheable=bool)
                    except Exception:
                        pass  # The dated headline and source link remain useful.
            await asyncio.gather(*(enrich(a) for a in articles[:8] if not a.summary))
        return {"articles": [asdict(a) for a in articles], "fetched_at": now.isoformat(), "error": error}
    try:
        payload = await cache.get_or_load(source_key("bond-news-v4", name), load, ttl=NEWS_TTL)
        return {**payload, "source": name, "available": True}
    except Exception:
        return {"articles": [], "source": name, "available": False, "fetched_at": None,
                "error": "Источник временно недоступен"}


def relation(article: Article, bond: Bond) -> str | None:
    text = " " + normalized(article.title + " " + article.summary) + " "
    if bond.ticker and f" {normalized(bond.ticker)} " in text:
        return "В публикации указан этот выпуск"
    issuer = normalized(bond.issuer)
    # Very short / generic issuer names cannot safely identify a company in free text.
    if issuer and issuer != "офз" and len(issuer) >= 4 and f" {issuer} " in text:
        return "В публикации упомянут эмитент"
    if article.topic == "Ставка":
        return "Общерыночная связь через ставки; эмитент в новости может не упоминаться"
    if issuer == "офз" and " офз " in text:
        return "Публикация об ОФЗ; связь со всем сегментом"
    return None


def market_metrics(prices: dict[str, float], benchmark: dict[str, float], published_at: str) -> dict:
    sessions = sorted(benchmark)
    intervals = [(a, b) for a, b in zip(sessions, sessions[1:]) if a in prices and b in prices][-30:]
    # Same endpoints for both returns: a suspended bond must not be compared to a single index day.
    xs = [prices[b] / prices[a] - 1 for a, b in intervals]
    ys = [benchmark[b] / benchmark[a] - 1 for a, b in intervals]
    r = None
    if len(xs) >= MIN_OBSERVATIONS:
        mx, my = sum(xs) / len(xs), sum(ys) / len(ys)
        xx = sum((x - mx) ** 2 for x in xs)
        yy = sum((y - my) ** 2 for y in ys)
        if xx > 1e-16 and yy > 1e-16:
            r = round(max(-1, min(1, sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / math.sqrt(xx * yy))), 3)
    result = {"benchmark": "RGBI", "correlation": r, "observations": len(intervals),
              "from_date": intervals[0][0] if intervals else None, "to_date": intervals[-1][1] if intervals else None,
              "reaction": None, "note": "" if r is not None else "Недостаточно совместных торговых данных или изменений цены для корреляции"}
    published = publication(published_at)
    if published:
        day = published.astimezone(MOSCOW).date().isoformat()
        before = [d for d in sessions if d < day]
        after = [d for d in sessions if d > day]
        # No multi-week gap masquerading as a one-session news reaction.
        if before and after:
            a, b = before[-1], after[0]
            if a in prices and b in prices and (date.fromisoformat(b) - date.fromisoformat(a)).days <= 7:
                bond_return = (prices[b] / prices[a] - 1) * 100
                index_return = (benchmark[b] / benchmark[a] - 1) * 100
                result["reaction"] = {"from_date": a, "to_date": b, "price_change_pct": round(bond_return, 3),
                                      "benchmark_change_pct": round(index_return, 3),
                                      "excess_change_pp": round(bond_return - index_return, 3)}
    return result


async def price_history(client: httpx.AsyncClient, cache: SourceCache, ticker: str, now: datetime) -> dict[str, float]:
    if not re.fullmatch(r"[A-Za-z0-9]{3,30}", ticker):
        return {}
    today = now.astimezone(MOSCOW).date()
    async def load():
        import json
        market = "index" if ticker == "RGBI" else "bonds"
        raw = await asyncio.wait_for(read_public(client, f"https://iss.moex.com/iss/engines/stock/markets/{market}/securities/{ticker}/candles.json",
                                {"from": (today - timedelta(days=60)).isoformat(), "till": (today - timedelta(days=1)).isoformat(),
                                 "interval": 24, "iss.meta": "off"}), 8)
        table = json.loads(raw).get("candles") or {}
        result = {}
        for values in table.get("data", [])[:100]:
            row = dict(zip(table.get("columns", []), values))
            stamp = str(row.get("begin") or "")[:10]
            try:
                value = float(row["close"])
                valid_date = today - timedelta(days=60) <= date.fromisoformat(stamp) < today
                traded = ticker == "RGBI" or float(row.get("volume") or 0) > 0
                if valid_date and traded and math.isfinite(value) and value > 0:
                    result[stamp] = value
            except (ValueError, TypeError, KeyError):
                continue
        return result
    try:
        return await cache.get_or_load(source_key("news-prices-v1", ticker, today), load, ttl=MARKET_TTL, cacheable=bool)
    except Exception:
        return {}


NO_PORTFOLIO_BONDS = "В портфеле пока нет облигаций для сопоставления"


def _sentence(text: str) -> str:
    """Заметка ленты как отдельное предложение: с точкой в конце."""
    text = (text or "").strip()
    return f" {text}" + ("" if text.endswith((".", "!", "?")) else ".") if text else ""


async def portfolio_bonds(settings: Settings) -> tuple[list[Bond], str]:
    if not settings.sandbox_account_id:
        return [], "Выберите счёт, чтобы увидеть связь новостей с вашим портфелем"
    if not settings.is_sandbox:
        return [], "Новости доступны; связь с реальным портфелем пока не рассчитана"
    from .monitor import read_account
    try:
        account = await asyncio.wait_for(read_account(settings, settings.sandbox_account_id), 8)
        holdings = [h for h in account.holdings if h.known and h.instrument_id]
        bonds = [Bond(h.name, h.instrument_id.rpartition("_")[0], issuer_name(h.name)) for h in holdings]
        return bonds, "" if bonds else NO_PORTFOLIO_BONDS
    except Exception:
        return [], "Портфель временно недоступен; показаны общие новости"


async def bond_news(settings: Settings, *, cache: SourceCache | None = None, index=None) -> NewsFeed:
    now = datetime.now(timezone.utc)
    cache = cache or SourceCache()
    async with httpx.AsyncClient(timeout=httpx.Timeout(7), follow_redirects=False, verify=tls_context()) as client:
        cbr, moex, (bonds, note) = await asyncio.gather(
            source_news(client, cache, "Банк России", now), source_news(client, cache, "Московская биржа", now), portfolio_bonds(settings))
        feed = NewsFeed(portfolio_note=note, checked_at=now.isoformat(),
                        instruments=[{"ticker": b.ticker, "name": b.name} for b in bonds])
        radar = news_radar.snapshot(now)
        entries = {e["article"]["id"]: e for e in radar.get("entries", [])}
        unique = window_articles((cbr, moex), radar, now)
        held = {b.ticker for b in bonds}
        def priority(a):
            direct = held.intersection(entries.get(a.id, {}).get("tickers", []))
            return bool(direct), a.published_at
        articles = sorted(unique.values(), key=priority, reverse=True)
        def connection(a, b):
            if b.ticker in entries.get(a.id, {}).get("tickers", []):
                return ("Упомянут эмитент. " + news_radar.evidence(radar, b.ticker)).strip()
            return relation(a, b)
        linked = {a.id: [(b, why) for b in bonds if (why := connection(a, b))] for a in articles}
        needed = {b.ticker for pairs in linked.values() for b, _ in pairs}
        tickers = sorted(needed | ({"RGBI"} if needed else set()))
        semaphore = asyncio.Semaphore(MAX_HISTORY_READS)
        async def history_for(ticker: str) -> tuple[str, dict[str, float]]:
            async with semaphore:
                return ticker, await price_history(client, cache, ticker, now)
        history = dict(await asyncio.gather(*(history_for(ticker) for ticker in tickers)))
        for article in articles:
            feed.articles.append({**asdict(article), "importance_reason": importance_reason(article), "bonds": [
                {"name": b.name, "ticker": b.ticker, "relation": why,
                 "market": market_metrics(history.get(b.ticker, {}), history.get("RGBI", {}), article.published_at)}
                for b, why in linked[article.id]]})
        feed.sources = [{k: s[k] for k in ("source", "available", "fetched_at", "error")} for s in (cbr, moex)]
        feed.sources.extend(s for s in radar.get("sources", []) if s["source"] in {"Финмаркет", "Эксперт РА"})
    if index is not None:
        # Private holdings and computed links are never queued into the shared knowledge index.
        for a in articles[:15]:
            try:
                await asyncio.to_thread(cache.enqueue, index_namespace(index), {
                    "url": a.url, "title": a.title, "text": f"Дата публикации: {a.published_at}\n{a.summary}", "agency": a.source})
            except Exception:
                break  # Optional RAG outage must not break the feed.
    return feed


def news_answer(feed: NewsFeed, query: str) -> str:
    tokens = [t for t in normalized(query).split() if len(t) >= 4 and not any(t.startswith(stop) for stop in
              ("критич", "важн", "событи", "недел", "недё", "дней", "семь", "всех", "все", "были", "только", "публикац", "посмотр", "сводк", "послед", "рыноч", "рынк", "новост", "облигац", "портфел", "последн", "свеж", "покаж", "какие", "сегодн", "расскаж", "коррел", "влия", "связ", "относят", "относящ", "моих", "меня", "эмитен", "разбер", "риск", "произо", "рейтин", "выпуск", "бумаг", "компан", "подробн", "анализ", "моим", "моем", "моего", "моему", "проанализ", "рынок"))]
    text = normalized(query)
    articles = feed.articles
    if re.search(r"критич|важн", text):
        articles = [a for a in articles if a.get("importance_reason")]
    elif re.search(r"недел|(?:7|семь) (?:дней|суток)", text):
        checked = publication(feed.checked_at) or datetime.now(timezone.utc)
        articles = [a for a in articles if (stamp := publication(a["published_at"])) and checked - stamp <= timedelta(days=7)]
    rate_decision = ("ключев" in text and "ставк" in text
                     and re.search(r"решени|установил|изменил|снизил|повысил|сохранил", text))
    if rate_decision:
        articles = [a for a in articles if a.get("importance_reason") == "Решение по ключевой ставке"]
    elif tokens:
        # Длинное название сравниваем почти целиком: «энерготехсервис» не должен совпасть с «энергопромышленный».
        articles = [a for a in articles
                    if any((t if any(c.isdigit() for c in t) else t[:max(6, len(t) - 3)])
                           in normalized(a["title"] + " " + a["summary"] + " " + a.get("search_terms", "")) for t in tokens)]
    own = "портфел" in normalized(query) or re.search(r"(?<![а-я])(?:мо(?:и|их|им|ими|ем|ему|его|ей)|у меня)(?![а-я])", normalized(query))
    if own:
        articles = [a for a in articles if a["bonds"]]
    if "офз" in normalized(query):
        articles = [a for a in articles if "офз" in normalized(a["title"] + " " + a["summary"]) or a["topic"] == "Ставка"]
    if not articles:
        unavailable = any(not s["available"] or s.get("error") for s in feed.sources)
        if own and not tokens and not rate_decision and feed.portfolio_note == NO_PORTFOLIO_BONDS:
            return "В портфеле пока нет облигаций — сопоставлять новости не с чем. Новости рынка покажу по запросу «Новости рынка»."
        empty = ("В проверенных лентах за выбранный период не найдено подтверждённых решений Банка России по ключевой ставке."
                 if rate_decision else "По этому запросу в лентах за выбранный период новостей не найдено.")
        if own and not tokens and not rate_decision:
            empty = "В проверенных лентах за выбранный период публикаций о выпусках и эмитентах вашего портфеля нет."
        return (empty
                + (" Часть источников временно недоступна." if unavailable else "")
                + _sentence(feed.portfolio_note))
    paragraphs = []
    if len(articles) > 5:
        paragraphs.append(f"Найдено публикаций — {len(articles)}. Показываю первые пять.")
    for a in articles[:5]:
        stamp = publication(a["published_at"]).astimezone(MOSCOW).strftime("%d.%m.%Y %H:%M")
        text = f"**{a['title']}**\n{a['source']} · {stamp}"
        if a["summary"]:
            text += f"\n{a['summary']}"
        if a["url"]:
            text += f"\n[Источник]({a['url']})"
        if reason := a.get("importance_reason"):
            text += f"\nВажное событие · {reason}."
        for b in a["bonds"][:2]:
            metric = b["market"]
            text += f"\n{b['name']}: {b['relation']}."
            if metric["correlation"] is not None:
                text += f" Корреляция с RGBI: r={ru_number(metric['correlation'])}, интервалов: {metric['observations']}."
            if reaction := metric["reaction"]:
                text += f" Изменение цены за {reaction['from_date']}–{reaction['to_date']}: {ru_number(reaction['price_change_pct'], '+g')}%."
        paragraphs.append(text)
    if any(b["market"]["correlation"] is not None for a in articles[:5] for b in a["bonds"][:2]):
        paragraphs.append("Корреляция с RGBI описывает совместное движение цен, а не влияние отдельной новости.")
    if any(not s["available"] or s.get("error") for s in feed.sources):
        paragraphs.append("Часть источников временно недоступна; подборка может быть неполной.")
    return "\n\n".join(paragraphs)

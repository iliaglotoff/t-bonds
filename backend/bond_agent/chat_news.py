"""Use broker headlines only in the chat's current-news path."""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
import logging
import re

from . import bond_news as news
from .config import Settings
from .mcp_gateway import TInvestMCPGateway

LOG = logging.getLogger(__name__)
BROKER = "Т‑Инвестиции (MCP)"
FRESH = re.compile(
    r"\b(?:за (?:последн[а-я]+ )?(?:сутки|24\s*час[а-я]*)"
    r"|сегодня|сейчас|свеж[а-я]*|последн[а-я]*)\b", re.I
)
HISTORY = re.compile(
    r"\b(?:(?P<yesterday>вчера)|(?P<previous_week>на прошлой неделе|за прошлую неделю)"
    r"|(?P<previous_month>в прошлом месяце|за прошлый месяц)"
    r"|(?P<month>за (?:последний )?месяц)"
    r"|(?P<week>за (?:эту |последнюю )?неделю)|за (?:последн[а-я]+ )?(?P<days>\d{1,2})\s*(?:дн[а-я]*|суток)"
    r"|за (?:последн[а-я]+ )?(?P<weeks>две|три|[2-4])\s*недел[а-я]*"
    r"|(?P<date>\d{4}-\d{2}-\d{2}|\d{1,2}\.\d{1,2}\.\d{4})|истор(?:и[яиюе]|ическ[а-я]*)|архив[а-я]*)\b", re.I
)
QUERY_FILLER = re.compile(r"\b(?:обзор|самые|самых|сделай|пожалуйста|давай)\b", re.I)
TICKER = re.compile(r"\b(?:RU|SU)[A-Z0-9]{10}\b", re.I | re.ASCII)


ARTICLE_REQUEST = re.compile(
    r"Разбери новость «[^\n]{1,400}»\n\[Публикация\]\((https://[^\s]{1,2048})\)", re.I,
)


async def article_analysis(settings: Settings, url: str) -> str:
    """Explain one publication from the server's feed; the URL is a lookup key."""
    feed = await news.bond_news(settings)
    article = next((row for row in feed.articles if row["url"] == url), None)
    if article is None:
        return await _archive_analysis(settings, feed, url) or "Этой публикации сейчас нет в ленте новостей."
    title = _safe_text(article["title"], 300)
    summary = _safe_text(article["summary"], 450)
    lines = [f"**{title}**\n{_safe_text(article['source'], 60)} · {news.ru_date(article['published_at'])}"]
    if summary:
        lines.append(summary)
    bonds = article["bonds"]
    if not bonds:
        lines.append(feed.portfolio_note or "Связанных выпусков в выбранном портфеле не нашлось.")
    else:
        related = []
        observed = False
        for bond in bonds[:3]:
            name = _safe_text(bond["name"], 88)
            reason = _safe_text(bond["relation"], 140).rstrip(".")
            detail = f" {reason}." if reason else ""
            if reaction := bond["market"]["reaction"]:
                amount = news.ru_number(reaction["price_change_pct"], "+.2f")
                detail += f" Цена изменилась на {amount}% за период вокруг публикации."
                observed = True
            related.append(f"- **{name}**.{detail}")
        lines.append("**Связь с портфелем**\n" + "\n".join(related))
        if observed:
            lines.append("По одному движению цены нельзя установить причину.")
        else:
            lines.append("Для оценки движения цены после публикации пока недостаточно котировок.")
    lines.append(f"[Источник]({url})")
    return "\n\n".join(lines)


async def _account_bonds(settings) -> list[tuple[str, str]] | None:
    """Название и ISIN облигаций выбранного счёта; None — счёт не выбран или не прочитан."""
    account_id = getattr(settings, "sandbox_account_id", "")
    if not account_id:
        return None
    from .monitor import read_account
    try:
        account = await asyncio.wait_for(read_account(settings, account_id), 8)
    except Exception:
        return None
    return [(h.name, h.isin) for h in account.holdings if h.name]


def _same_issuer(holding: str, issuer: str) -> bool:
    """Бумага счёта выпущена тем же эмитентом: «ХК Новотранс 002Р-01» и «Новотранс»."""
    from .portfolio_view import issuer_name
    own, watched = news.normalized(issuer_name(holding)), news.normalized(issuer)
    return bool(own and watched) and (own == watched or own.endswith(" " + watched))


def _ru_dates(text: str) -> str:
    return re.sub(r"\b\d{4}-\d{2}-\d{2}\b", lambda m: news.ru_date(m[0]), text)


async def _archive_analysis(settings, feed, url: str) -> str:
    """Публикация старше окна ленты, но есть в архиве «Мониторинга»: те же проверенные факты радара."""
    from . import news_radar

    item = next((row for row in news_radar.archive()["items"] if row["url"] == url), None)
    if item is None:
        return ""
    stamp = news.publication(item["published_at"])
    day = stamp.astimezone(news.MOSCOW).strftime("%d.%m.%Y") if stamp else news.ru_date(item["published_at"])
    lines = [f"**{_safe_text(item['title'], 300)}**", f"{_safe_text(item['source'], 60)} · {day}"]
    names = list(dict.fromkeys(_safe_text(i["name"], 60) for i in item["issuers"] if i["name"]))
    if names:
        lines.append(("Публикация связана с эмитентом " if len(names) == 1 else "Публикация связана с эмитентами ")
                     + ", ".join(names) + ".")
    data = news_radar.read()
    bonds = await _account_bonds(settings)
    held = {isin: name for name, isin in bonds or [] if isin} or {row["ticker"]: row["name"] for row in feed.instruments}
    related = [f"- **{_safe_text(held[i['isin']], 88)}**. Упомянут эмитент. {_ru_dates(news_radar.evidence(data, i['isin']))}".rstrip()
               for i in item["issuers"] if i["isin"] in held]
    if related:
        lines.append("**Связь с портфелем**\n" + "\n".join(related))
    else:
        if len(item["issuers"]) == 1 and (evidence := news_radar.evidence(data, item["issuers"][0]["isin"])):
            lines.append(_ru_dates(evidence))
        other = list(dict.fromkeys(_safe_text(name, 88) for name, _ in bonds or []
                                   if any(_same_issuer(name, i["name"]) for i in item["issuers"])))
        if other:
            lines.append(("На счёте есть другой выпуск этого эмитента, " if len(other) == 1
                          else "На счёте есть другие выпуски этого эмитента, ") + ", ".join(f"**{name}**" for name in other[:3])
                         + ". Спред замерен по выпуску из списка наблюдения, а не по этой бумаге.")
        elif bonds is not None:
            lines.append("Бумаг этого эмитента на выбранном счёте нет.")
        elif getattr(settings, "sandbox_account_id", "") and not getattr(settings, "is_sandbox", True):
            lines.append("Связь с бумагами счёта сейчас не проверена.")
        else:
            lines.append(feed.portfolio_note or "Бумаг этого выпуска в выбранном портфеле нет.")
    lines.append("Связь по эмитенту и рыночные данные сами по себе не устанавливают причину движения.")
    lines.append(f"[Источник]({url})")
    return "\n\n".join(lines)


def _calendar_date(value: str) -> datetime | None:
    if "." not in value:
        return news.publication(value)
    try:
        return datetime.strptime(value, "%d.%m.%Y").replace(tzinfo=news.MOSCOW)
    except ValueError:
        return None


def _period(query: str, now: datetime) -> tuple[str, datetime | None, datetime, bool]:
    today = now.astimezone(news.MOSCOW).replace(hour=0, minute=0, second=0, microsecond=0)
    if match := HISTORY.search(query):
        start, end = None, now
        if match["yesterday"]:
            start, end = today - timedelta(days=1), today
        elif match["previous_week"]:
            end = today - timedelta(days=today.weekday())
            start = end - timedelta(days=7)
        elif match["previous_month"]:
            end = today.replace(day=1)
            start = (end - timedelta(days=1)).replace(day=1)
        elif match["month"]:
            start = now - timedelta(days=30)
        elif match["week"]:
            start = now - timedelta(days=7)
        elif match["days"]:
            start = now - timedelta(days=int(match["days"]))
        elif match["weeks"]:
            weeks = {"две": "2", "три": "3"}.get(match["weeks"].lower(), match["weeks"])
            start = now - timedelta(weeks=int(weeks))
        elif match["date"]:
            dates = [_calendar_date(m["date"]) for m in HISTORY.finditer(query) if m["date"]]
            start, end = (dates[0], dates[-1] + timedelta(days=1)) if all(dates) else (today, today)
        return FRESH.sub(" ", HISTORY.sub(" ", query)), start, end, False
    if FRESH.search(query) and re.search(r"новост", query, re.I):
        start = today if re.search(r"\bсегодня\b", query, re.I) else now - timedelta(days=1)
        return FRESH.sub(" ", query), start, now, True
    return query, None, now, False


async def broker_headlines(settings: Settings, ticker: str | None) -> list[dict] | None:
    """Keep the upstream response request-local and bounded, including on timeout."""
    rows = None
    try:
        async with asyncio.timeout(6), TInvestMCPGateway(
            settings.t_invest_mcp_url, settings.t_invest_token,
        ) as gateway:
            arguments = {"limit": 25}
            if ticker:
                arguments["instrumentId"] = ticker
            page = await gateway.news_page(arguments)
            rows = page["items"]
            cursor = page.get("nextCursor")
            if isinstance(cursor, str) and cursor:
                page = await gateway.news_page({**arguments, "cursor": cursor})
                rows = rows + page["items"]
    except Exception as exc:
        LOG.info("Chat MCP news unavailable: %s", type(exc).__name__)
    if rows is not None:
        LOG.info("Chat MCP news received: %d items", len(rows))
    return rows


def _safe_text(value: object, limit: int) -> str:
    return news.clean_text(value, limit).translate(str.maketrans("[]<>`*", "（）‹›ʼ∗"))


def _merge_headlines(feed: news.NewsFeed, rows: list[dict], now: datetime, ticker: str | None) -> None:
    known = {news.normalized(a["title"]) for a in feed.articles}
    for row in rows:
        if not isinstance(row, dict):
            continue
        title = _safe_text(row.get("title"), 250)
        stamp = news.publication(str(row.get("ts") or ""))
        raw_ids = row.get("instrumentId")
        identifiers = {v.upper() for v in raw_ids if isinstance(v, str)} if isinstance(raw_ids, list) else set()
        if ticker:
            identifiers.add(ticker)
        key = news.normalized(title)
        summary = _safe_text(row.get("summary"), 300)
        category = news.topic(title + " " + summary)
        bonds = []
        for held in feed.instruments:
            if held["ticker"].upper() in identifiers:
                bonds.append({**held, "relation": "В публикации указан выпуск",
                              "market": {"reaction": None, "correlation": None}})
        if (not key or key in known or not stamp or not timedelta(0) <= now - stamp <= timedelta(days=1)
                or not (category or ticker or bonds)):
            continue
        provider = _safe_text(row.get("source"), 50)
        provider = {"tass": "ТАСС", "interfax": "Интерфакс", "ria": "РИА Новости"}.get(provider.lower(), provider)
        source = f"{BROKER} · {provider}" if provider else BROKER
        # A broker news item need not include a public URL. Attribute it without making a link up.
        article = news.Article(
            id="t-invest:" + str(row.get("id") or key), title=title, summary=summary, url="",
            source=source, published_at=stamp.isoformat(), topic=category or "Облигации",
        )
        feed.articles.append({**vars(article), "importance_reason": news.importance_reason(article),
                              "bonds": bonds, "search_terms": " ".join(sorted(identifiers))})
        known.add(key)


async def answer(settings: Settings, query: str, *, index=None) -> str:
    now = datetime.now(timezone.utc)
    topic_query, start, end, fresh = _period(query, now)
    topic_query = QUERY_FILLER.sub(" ", topic_query)
    ticker_match = TICKER.search(topic_query)
    ticker = ticker_match[0].upper() if ticker_match else None
    archive = news.bond_news(settings, index=index)
    rows = None
    if fresh:
        feed, rows = await asyncio.gather(archive, broker_headlines(settings, ticker))
        if rows is not None:
            _merge_headlines(feed, rows, now, ticker)
        feed.articles.sort(key=lambda a: news.publication(a["published_at"]), reverse=True)
    else:
        feed = await archive
    if start is not None:
        feed.articles = [a for a in feed.articles
                         if (stamp := news.publication(a["published_at"])) and start <= stamp < end]
    reply = news.news_answer(feed, topic_query)
    if fresh and rows is None:
        reply += "\n\nНовости Т‑Инвестиций временно недоступны."
    return reply

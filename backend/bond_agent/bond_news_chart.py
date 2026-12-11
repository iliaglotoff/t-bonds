"""One measured chart context shared by native UI and chat. No trading operations."""
from __future__ import annotations

import asyncio
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
import re

import httpx

from . import bond_news as news
from .config import Settings
from .source_cache import SourceCache


@dataclass
class NewsChart:
    ticker: str
    name: str
    points: list[dict]
    events: list[dict]
    market: dict
    sources: list[dict]
    checked_at: str
    note: str
    methodology: str


def build_chart(bond: news.Bond, prices: dict[str, float], benchmark: dict[str, float],
                articles: list[news.Article], sources: list[dict], now: datetime, *, radar_links=None) -> NewsChart:
    days = sorted(prices.keys() & benchmark.keys())
    points = [{"date": day, "price": prices[day], "benchmark": benchmark[day],
               "price_change_pct": round((prices[day] / prices[days[0]] - 1) * 100, 4),
               "benchmark_change_pct": round((benchmark[day] / benchmark[days[0]] - 1) * 100, 4)} for day in days]
    events = []
    for article in sorted(articles, key=lambda a: a.published_at):
        stamp = news.publication(article.published_at)
        day = stamp.astimezone(news.MOSCOW).date().isoformat() if stamp else ""
        why = (radar_links or {}).get(article.id) or news.relation(article, bond)
        if (why and stamp and news.in_news_window(article, now)
                and days and days[0] <= day <= days[-1]):
            events.append({**asdict(article), "importance_reason": news.importance_reason(article), "date": day, "relation": why,
                           "reaction": news.market_metrics(prices, benchmark, article.published_at)["reaction"]})
    note = ""
    if len(points) < 2:
        note = "Недостаточно общих закрытий облигации и RGBI для графика. Повторите позже."
    elif any(not s["available"] or s.get("error") for s in sources):
        note = "Часть источников новостей недоступна; отметки публикаций могут быть неполными."
    return NewsChart(bond.ticker, bond.name, points, events,
                     news.market_metrics(prices, benchmark, ""), sources, now.isoformat(), note,
                     "Линии — изменение от первого общего закрытия (0%), чистая цена облигации и RGBI. "
                     "Показаны только общие завершённые сессии за последние 60 календарных дней; "
                     "купоны и НКД не включены. Отметки — даты связанных публикаций за 7 дней, важные события — за 21 день, по Москве, "
                     "включая выходные. Отсутствующие котировки не восстанавливаем. " + news.NewsFeed().methodology)


async def load_chart(settings: Settings, bond: news.Bond, *, cache: SourceCache | None = None) -> NewsChart:
    now = datetime.now(timezone.utc)
    cache = cache or SourceCache()
    async with httpx.AsyncClient(timeout=httpx.Timeout(7), follow_redirects=False, verify=news.tls_context()) as client:
        prices, benchmark, cbr, moex = await asyncio.gather(
            news.price_history(client, cache, bond.ticker, now), news.price_history(client, cache, "RGBI", now),
            news.source_news(client, cache, "Банк России", now), news.source_news(client, cache, "Московская биржа", now))
    sources = [{k: s[k] for k in ("source", "available", "fetched_at", "error")} for s in (cbr, moex)]
    radar = news.news_radar.snapshot(now)
    articles = news.window_articles((cbr, moex), radar, now)
    links = {}
    for entry in radar.get("entries", []):
        if bond.ticker in entry["tickers"] and entry["article"]["id"] in articles:
            links[entry["article"]["id"]] = ("Упомянут эмитент. " + news.news_radar.evidence(radar, bond.ticker)).strip()
    sources.extend(s for s in radar.get("sources", []) if s["source"] in {"Финмаркет", "Эксперт РА"})
    return build_chart(bond, prices, benchmark, list(articles.values()), sources, now, radar_links=links)


def chart_issue_query(query: str) -> str | None:
    from .chat_market import ISSUE

    explicit = ISSUE.search(query)
    if explicit:
        return explicit[0]
    # Exchange names may use either Cyrillic Р or Latin P in the issue series.
    corporate = re.search(
        r"(?:график(?:е|а)?|движени[ея] цен[ыа]?)\s+(?:(?:цены|облигации|выпуска)\s+)?"
        r"([\w«» -]{1,65}?\b\d{3}\s*[рp]\s*[-–]?\s*\d{1,2})\b", query, re.I)
    return corporate[1].strip() if corporate else None


def resolve_bond(bonds: list[news.Bond], query: str) -> news.Bond | None:
    def key(value: str) -> str:
        return " " + news.normalized(value).translate(str.maketrans("ро", "po")) + " "

    text = key(query)
    matches = [b for b in bonds if key(b.ticker) in text or key(b.name) in text
               or any(re.search(r"(?<!\d)" + code + r"(?!\d)", query) for code in re.findall(r"(?<!\d)\d{5}(?!\d)", b.name))]
    if len(matches) == 1:
        return matches[0]
    generic = re.fullmatch(r"(?:(?:покажи|разбери|проанализируй) )?(?:(?:мой|этот) )?график"
                           r"(?: (?:моей облигации|моего выпуска|бумаги из портфеля))?", news.normalized(query))
    return bonds[0] if not matches and len(bonds) == 1 and generic else None


def chart_summary(chart: NewsChart, *, focus: str = "trend", event_ids: list[str] | None = None) -> str:
    """Every displayed number, date and event title is code-derived, never provider prose."""
    if len(chart.points) < 2:
        return chart.note
    first, last = chart.points[0], chart.points[-1]
    m = chart.market
    text = (f"**{chart.name} · {chart.ticker}**\n{news.ru_date(first['date'])} — {news.ru_date(last['date'])}\n"
            f"Чистая цена: {news.ru_number(first['price'], '.3f')}% → {news.ru_number(last['price'], '.3f')}% номинала; "
            f"изменение **{news.ru_number(last['price_change_pct'], '+.2f')}%**. "
            f"RGBI: {news.ru_number(first['benchmark'], '.2f')} → {news.ru_number(last['benchmark'], '.2f')} пункта "
            f"(**{news.ru_number(last['benchmark_change_pct'], '+.2f')}%**). Купоны и НКД не включены.\n\n")
    text += (f"Корреляция дневных изменений с RGBI **r={news.ru_number(m['correlation'])}**, "
             f"{m['observations']} интервалов за {news.ru_date(m['from_date'])} — {news.ru_date(m['to_date'])}."
             if m['correlation'] is not None else m['note'] + ".")
    if focus == "market":
        gap = last['price_change_pct'] - last['benchmark_change_pct']
        text += f"\n\nРазница изменений от первого общего закрытия: **{news.ru_number(gap, '+.2f')} п.п.** в пользу облигации при положительном значении, в пользу RGBI при отрицательном."
    elif focus == "volatility":
        a, b = max(zip(chart.points, chart.points[1:]), key=lambda pair: abs(pair[1]['price'] / pair[0]['price'] - 1))
        movement = (b['price'] / a['price'] - 1) * 100
        text += (f"\n\nНаибольшее по модулю изменение между соседними доступными закрытиями: "
                 f"**{news.ru_number(movement, '+.2f')}%**, {news.ru_date(a['date'])} — {news.ru_date(b['date'])}. Это не внутридневная волатильность.")
    elif focus == "trend":
        low = min(chart.points, key=lambda p: p['price'])
        high = max(chart.points, key=lambda p: p['price'])
        text += (f"\n\nМинимальное закрытие: {news.ru_number(low['price'], '.3f')}% номинала ({news.ru_date(low['date'])}); "
                 f"максимальное: {news.ru_number(high['price'], '.3f')}% ({news.ru_date(high['date'])}).")
    chosen = [e for e in chart.events if e['id'] in (event_ids or [])]
    events = chosen[:5] if chosen else chart.events[-5:]
    if events:
        text += "\n\n**Публикации рядом с движениями цены**"
    for event in events:
        text += f"\n\n{news.ru_date(event['date'])} · [{event['title']}]({event['url']})\n{event['source']}. {event['relation']}."
        if reaction := event["reaction"]:
            text += (f"\nЗа закрытия {news.ru_date(reaction['from_date'])} — {news.ru_date(reaction['to_date'])}: цена {news.ru_number(reaction['price_change_pct'], '+.2f')}%, "
                     f"RGBI {news.ru_number(reaction['benchmark_change_pct'], '+.2f')}%, разница {news.ru_number(reaction['excess_change_pp'], '+.2f')} п.п.")
        else:
            text += "\nПолного интервала для реакции пока нет."
    if not chart.events:
        text += "\n\nВ доступных официальных лентах за выбранный период связанных публикаций внутри периода графика не найдено."
    if chart.note:
        text += "\n\n" + chart.note
    text += f"\n\nОбщих закрытий: {len(chart.points)}. Источник цен: [Московская биржа](https://www.moex.com)."
    return text + "\n\nСовпадение по времени не доказывает влияние новости. Корреляция относится к RGBI, а не к тексту публикаций."

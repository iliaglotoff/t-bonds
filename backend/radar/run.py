"""Collect public headlines and closing prices; publish facts and a prospective ledger."""
import argparse
import asyncio
from datetime import date, datetime, timedelta, timezone
import json
import logging
import os
from pathlib import Path
import re

import httpx

from bond_agent.bond_news import MOSCOW, make_article, parse_rss, read_public, source_news
from bond_agent.invest_transport import tls_context
from bond_agent.source_cache import SourceCache
from dataclasses import asdict
from .encoder import headline_ndi
from .scoring import COLUMNS, MANIFEST, features, market_series, resolve, score

STATE = Path(os.environ.get("NEWS_RADAR_DIR", "/app/radar-state"))
LOG = logging.getLogger("news-radar")


def save(path, data):
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(data, ensure_ascii=False, allow_nan=False))
    temp.replace(path)


def load(path, default):
    return json.loads(path.read_text()) if path.exists() else default


async def market(client, today):
    semaphore = asyncio.Semaphore(4)
    async def history(ticker, board):
        async with semaphore:
            url = f"https://iss.moex.com/iss/history/engines/stock/markets/bonds/boards/{board}/securities/{ticker}.json"
            raw = await read_public(client, url, {"from": str(today-timedelta(days=60)), "till": str(today-timedelta(days=1)),
                                                  "history.columns": COLUMNS, "iss.meta": "off", "limit": 100})
            table = json.loads(raw)["history"]
            rows = [dict(zip(table["columns"], values)) for values in table["data"]]
            for row in rows:
                row["TRADEDATE"] = date.fromisoformat(row["TRADEDATE"])
            return ticker, rows
    tasks = [history(t, board) for group, board in (("issues", "TQCB"), ("government", "TQOB")) for t in MANIFEST[group]]
    return market_series(dict(await asyncio.gather(*tasks)))


async def ratings(client, now):
    from bs4 import BeautifulSoup
    slugs = ("afk_sistema rzhd rus_gidro brusnika poliplast seligdar rostelekom gazprom_neft samolet "
             "kamaz novotrans apri segezha_group evrotrans uralskaya_stal m_video yandeks monopoliya").split()
    name = "Эксперт РА"
    semaphore = asyncio.Semaphore(3)
    async def mentions(slug):
        async with semaphore:
            url = f"https://raexpert.ru/database/companies/{slug}/mentions/"
            try:
                raw = await read_public(client, url)
            except httpx.HTTPStatusError as exc:
                if exc.response.status_code == 404:
                    return []
                raise
        articles = []
        for item in BeautifulSoup(raw, "html.parser").select(".b-rankings__item"):
            link = item.select_one('h3 a[href^="/releases/"]')
            stamp = item.select_one(".b-rankings__date")
            if not link or not stamp:
                continue
            day = datetime.strptime(stamp.get_text(strip=True), "%d.%m.%Y").replace(tzinfo=MOSCOW)
            if day.date() >= now.astimezone(MOSCOW).date():
                continue
            article = make_article(link.get_text(" ", strip=True), "Дата указана агентством без времени публикации.",
                                   "https://raexpert.ru" + link["href"], day.isoformat(), name, now)
            if article:
                articles.append(asdict(article))
        return articles
    results = await asyncio.gather(*(mentions(slug) for slug in slugs), return_exceptions=True)
    good = [part for part in results if isinstance(part, list)]
    return dict(source=name, available=bool(good), articles=[a for part in good for a in part],
                fetched_at=now.isoformat() if good else None,
                error=None if len(good) == len(results) else "Часть страниц эмитентов недоступна")


async def feeds(client, cache, now):
    async def finmarket():
        name = "Финмаркет"
        try:
            raw = await read_public(client, "https://www.finmarket.ru/rss/news.asp")
            articles = [asdict(a) for a in parse_rss(raw, now, name)]
            return dict(source=name, available=True, articles=articles, error=None, fetched_at=now.isoformat())
        except Exception as exc:
            LOG.warning("Finmarket unavailable: %s", type(exc).__name__)
            return dict(source=name, available=False, articles=[], error="Лента временно недоступна", fetched_at=None)
    return await asyncio.gather(finmarket(), ratings(client, now), *(source_news(client, cache, name, now)
                                 for name in ("Банк России", "Московская биржа")))


def collect_entries(previous, sources, now):
    entries = {e["article"]["id"]: e for e in previous
               if datetime.fromisoformat(e["article"]["published_at"]) >= now-timedelta(days=30)}
    for src in sources:
        for a in src["articles"]:
            age = now - datetime.fromisoformat(a["published_at"])
            if not timedelta(0) <= age <= timedelta(days=30):
                continue
            title = a["title"].lower().replace("ё", "е")
            body = title + " " + a["summary"].lower().replace("ё", "е")
            tickers = [t for t, issuer in MANIFEST["issues"].items()
                       if re.search(MANIFEST["patterns"][issuer], body) or t.lower() in body]
            entries[a["id"]] = {"article": a, "tickers": tickers}
    return sorted(entries.values(), key=lambda e: e["article"]["published_at"], reverse=True)


def update_shadow(path, entries, days, panel, now):
    ledger = load(path, {})
    session = days[-1]
    for record in ledger.values():
        if "outcome" not in record:
            resolve(record, days, panel[record["isin"]])
    save(path, ledger)
    local = now.astimezone(MOSCOW)
    if local.date() != session + timedelta(days=1) or local.hour >= 7:
        return
    recent = [e for e in entries if session-timedelta(days=3) <
              datetime.fromisoformat(e["article"]["published_at"]).astimezone(MOSCOW).date() <= session]
    cache_path = path.with_name("ndi-" + MANIFEST["version"] + ".json")
    scored_titles = load(cache_path, {})
    pending = {}
    for ticker in panel:
        key = f"{MANIFEST['version']}/{session}/{ticker}"
        if key in ledger:
            continue
        issuer = MANIFEST["issues"][ticker]
        articles = [e["article"] for e in recent if ticker in e["tickers"]
                    and re.search(MANIFEST["patterns"][issuer], e["article"]["title"].lower().replace("ё", "е"))]
        pending[(ticker, key)] = list({a["title"]: a for a in articles}.values())
    titles = list(dict.fromkeys(a["title"] for articles in pending.values() for a in articles
                               if a["title"] not in scored_titles))
    if titles:
        scored_titles.update(zip(titles, headline_ndi(titles), strict=True))
        save(cache_path, scored_titles)
    for (ticker, key), articles in pending.items():
        points = panel[ticker]
        cols = features(points, days, [{"ndi": scored_titles[a["title"]]} for a in articles])
        if cols:
            scores = score(cols)
            previous_keys = [f"{MANIFEST['version']}/{d}/{ticker}" for d in days[-5:-1]]
            signals = {name: value >= MANIFEST["thresholds"][name] and
                       not any(ledger.get(k, {}).get("signals", {}).get(name) for k in previous_keys)
                       for name, value in scores.items()}
            ledger[key] = dict(isin=ticker, session=str(session), issued_at=now.isoformat(), spread=cols["spread"],
                               scores=scores, signals=signals, article_ids=[a["id"] for a in articles])
    save(path, ledger)


async def once():
    STATE.mkdir(parents=True, exist_ok=True)
    now = datetime.now(timezone.utc)
    async with httpx.AsyncClient(verify=tls_context(), timeout=20) as client:
        sources, history = await asyncio.gather(feeds(client, SourceCache(STATE/"cache.sqlite3"), now),
                                                market(client, now.astimezone(MOSCOW).date()), return_exceptions=True)
    if isinstance(sources, BaseException):
        raise sources
    if not any(s["available"] for s in sources):
        raise RuntimeError("No fresh public news sources")
    path = STATE / "latest.json"
    entries = collect_entries(load(path, {}).get("entries", []), sources, now)
    facts = {}
    if isinstance(history, BaseException):
        LOG.warning("Market data unavailable: %s", type(history).__name__)
    elif history[0] and now.astimezone(MOSCOW).date()-history[0][-1] <= timedelta(days=5):
        days, panel = history
        for ticker, points in panel.items():
            cols = features(points, days, [])
            if cols:
                facts[ticker] = dict(session=str(days[-1]), spread=cols["spread"], d5=cols["d5"])
    save(path, dict(created_at=now.isoformat(), entries=entries, market=facts,
                    sources=[{k:v for k,v in s.items() if k!="articles"} for s in sources]))
    LOG.info("Published %s headlines with %s market observations", len(entries), len(facts))
    if facts and all(s["available"] and not s.get("error") for s in sources):
        update_shadow(STATE / "shadow.json", entries, days, panel, datetime.now(timezone.utc))


async def main(loop):
    while True:
        try:
            await once()
        except Exception:
            if not loop:
                raise
            LOG.exception("Radar cycle incomplete")
        if not loop:
            return
        await asyncio.sleep(1800)


def report():
    records = [r for k, r in load(STATE / "shadow.json", {}).items() if k.startswith(MANIFEST["version"] + "/")]
    result = {}
    for model in MANIFEST["thresholds"]:
        selected = [r for r in records if r.get("signals", {}).get(model)]
        result[model] = {name: sum(r.get("outcome") is value for r in selected)
                         for name, value in (("confirmed", True), ("false", False), ("pending", None))}
        result[model]["missing"] = sum(r.get("outcome") == "missing" for r in selected)
    return {"version": MANIFEST["version"], "issue_days": len(records), "alerts": result}


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--once", action="store_true")
    logging.basicConfig(level=logging.INFO)
    parser.add_argument("--report", action="store_true")
    args = parser.parse_args()
    if args.report:
        print(json.dumps(report(), indent=2))
    else:
        asyncio.run(main(not args.once))

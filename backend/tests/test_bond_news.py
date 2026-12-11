from dataclasses import asdict
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path

import httpx
import pytest

from bond_agent import bond_news as news
from bond_agent.config import Settings
from bond_agent.source_cache import SourceCache, index_namespace

NOW = datetime(2026, 11, 18, 12, tzinfo=timezone.utc)


def article(**kwargs):
    return news.Article(**{**dict(id="news-1", title="Банк России сохранил ключевую ставку", summary="Решение по ключевой ставке",
                                 url="https://www.cbr.ru/press/test", source="Банк России", published_at=NOW.isoformat(), topic="Ставка"), **kwargs})


def test_rss_parses_summaries_and_rejects_unrelated_unsafe_or_stale_articles():
    raw = b'''<rss><channel><item><title>Bond</title><description>unrelated</description></item></channel></rss>'''
    assert news.parse_rss(raw, NOW) == []
    raw = '''<rss><channel><item><title>Выпуск облигаций</title><description><![CDATA[<b>Новый выпуск</b><script>bad()</script>]]></description>
    <link>http://www.cbr.ru/press/test</link><pubDate>Wed, 18 Nov 2026 10:00:00 +0300</pubDate></item></channel></rss>'''.encode()
    result = news.parse_rss(raw, NOW)
    assert len(result) == 1
    assert result[0].summary == "Новый выпуск"
    assert result[0].url.startswith("https://www.cbr.ru/")
    for url, published in [("https://evil.test/", NOW.isoformat()), ("https://cbr.ru.evil.test/", NOW.isoformat()),
                           ("https://cbr.ru/", "2025-01-01"), ("https://cbr.ru/", "2026-11-19"),
                           ("https://cbr.ru/", "bad")]:
        assert news.make_article("Облигации", "", url, published, "Банк России", NOW) is None
    with pytest.raises(ValueError):
        news.parse_rss(b'<!DOCTYPE rss [<!ENTITY x "test">]><rss/>', NOW)


def test_moex_parser_uses_fixed_source_url_and_moscow_timezone():
    result = news.parse_moex({"sitenews": {"columns": ["id", "title", "published_at", "announce"],
                                         "data": [[123, "Облигации Газпром", "2026-11-18 10:00:00", "Размещение"],
                                                  ["../bad", "Облигации", "2026-11-18", ""]]}}, NOW)
    assert len(result) == 1
    assert result[0].url == "https://www.moex.com/n123"
    assert result[0].published_at == "2026-11-18T07:00:00+00:00"


def test_listing_summary_surfaces_issuer_and_issue_instead_of_legal_boilerplate():
    body = '''<p>В соответствии с Правилами листинга...</p><table>
    <tr><td>Наименование Эмитента</td><td>Публичное акционерное общество &quot;Газпром Капитал&quot;</td></tr>
    <tr><td>Наименование ценной бумаги</td><td>Облигации серии 001Р-01</td></tr></table>'''
    summary = news.moex_summary(body)
    assert summary.startswith("Эмитент: Газпром Капитал.")
    assert "001Р-01" in summary and "Правилами" not in summary


def test_linking_distinguishes_issuer_exact_issue_and_market_wide_news():
    bond = news.Bond("Газпром Капитал 001Р-01", "RU000A123456", "Газпром Капитал")
    assert "эмитент" in news.relation(article(title="Газпром Капитал: выплата купона", summary="", topic="Купоны и погашение"), bond)
    assert "выпуск" in news.relation(article(title="RU000A123456: погашение", summary="", topic="Купоны и погашение"), bond)
    assert news.relation(article(title="Газпром Капитализация", summary="", topic="Облигации"), bond) is None
    assert "Общерыночная" in news.relation(article(), bond)
    assert news.relation(article(title="Купон другой компании", summary="", topic="Купоны и погашение"), bond) is None
    assert news.relation(article(title="Облигации ПИК", summary="", topic="Облигации"), news.Bond("ПИК", "ABC", "ПИК")) is None


def histories(sign=1):
    bond, index = {}, {}
    a = b = 100.0
    for i in range(35):
        day = (NOW.date() - timedelta(days=40 - i)).isoformat()
        change = ((i % 7) - 3) / 1000
        a *= 1 + sign * change
        b *= 1 + change
        bond[day], index[day] = a, b
    return bond, index


@pytest.mark.parametrize("sign", [1, -1])
def test_correlation_is_calculated_on_returns_not_price_levels(sign):
    bond, index = histories(sign)
    result = news.market_metrics(bond, index, "2026-11-01T12:00:00Z")
    assert result["correlation"] == sign
    assert result["observations"] == 30
    assert result["reaction"] is not None
    if sign == 1:
        assert result["reaction"]["excess_change_pp"] == 0


def test_insufficient_flat_or_suspended_history_never_invents_correlation_or_reaction():
    bond, index = histories()
    assert news.market_metrics(dict(list(bond.items())[:10]), index, NOW.isoformat())["correlation"] is None
    assert news.market_metrics({d: 100 for d in bond}, index, NOW.isoformat())["correlation"] is None
    assert news.market_metrics({}, {}, NOW.isoformat())["reaction"] is None
    # Removing a bond day removes both adjacent daily intervals, rather than bridging the gap.
    removed = sorted(bond)[-3]
    bond.pop(removed)
    result = news.market_metrics(bond, index, removed + "T12:00:00Z")
    assert result["observations"] == 30
    # Missing the first post-publication close cannot be replaced by a later one.
    day = sorted(index)[-4]
    assert news.market_metrics(bond, index, day + "T12:00:00Z")["reaction"] is None


def test_reaction_excludes_publication_day_and_incomplete_current_session():
    prices = {"2026-11-13": 100, "2026-11-16": 105, "2026-11-17": 110}
    index = {"2026-11-13": 100, "2026-11-16": 101, "2026-11-17": 102}
    reaction = news.market_metrics(prices, index, "2026-11-15T22:00:00Z")["reaction"]  # Moscow: Monday
    assert reaction["from_date"] == "2026-11-13"
    assert reaction["to_date"] == "2026-11-17"
    assert reaction["price_change_pct"] == 10
    assert reaction["excess_change_pp"] == 8
    assert news.market_metrics(prices, index, NOW.isoformat())["reaction"] is None


@pytest.mark.asyncio
async def test_sources_are_cached_with_original_timestamp_and_report_partial_failure(tmp_path):
    count = 0
    def handle(request):
        nonlocal count
        count += 1
        if "moex" in request.url.host:
            return httpx.Response(503)
        return httpx.Response(200, content=b"<rss><channel/></rss>")
    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        cache = SourceCache(tmp_path / "source.sqlite3")
        first = await news.source_news(client, cache, "Банк России", NOW)
        again = await news.source_news(client, cache, "Банк России", NOW + timedelta(seconds=1))
        assert first == again and count == 2
        failed = await news.source_news(client, cache, "Московская биржа", NOW)
        assert not failed["available"] and failed["fetched_at"] is None


@pytest.mark.asyncio
async def test_moex_details_supply_issuer_when_headline_is_generic(tmp_path):
    def handle(request):
        if request.url.path.endswith("/sitenews.json"):
            return httpx.Response(200, json={"sitenews": {"columns": ["id", "title", "published_at"],
                                                       "data": [[123, "О регистрации выпуска облигаций", "2026-11-18 10:00:00"]]}})
        assert request.url.path == "/iss/sitenews/123.json"
        return httpx.Response(200, json={"content": {"columns": ["body"], "data": [["<p>Эмитент: Газпром Капитал</p>"]]}})
    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        result = await news.source_news(client, SourceCache(tmp_path / "cache.sqlite3"), "Московская биржа", NOW)
    assert result["available"]
    item = news.Article(**result["articles"][0])
    assert news.relation(item, news.Bond("Газпром Капитал 001Р-01", "RU123", "Газпром Капитал"))


@pytest.mark.asyncio
async def test_price_history_ignores_bad_prices_no_trades_and_today_and_never_fetches_arbitrary_url(tmp_path):
    def handle(request):
        assert request.url.host == "iss.moex.com"
        return httpx.Response(200, json={"candles": {"columns": ["begin", "close", "volume"], "data": [
            ["2026-11-17 00:00:00", 90, 20], ["2026-11-16", 0, 10], ["2026-11-15", 99, 0],
            ["2026-11-18", 100, 100], ["bad", 90, 10], ["2026-11-14", "NaN", 10]]}})
    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        cache = SourceCache(tmp_path / "source.sqlite3")
        assert await news.price_history(client, cache, "RU123", NOW) == {"2026-11-17": 90}
        assert await news.price_history(client, cache, "../../evil", NOW) == {}


@pytest.mark.asyncio
async def test_feed_is_personalized_but_rag_contains_only_public_news(tmp_path, monkeypatch):
    class FixedClock(datetime):
        @classmethod
        def now(cls, tz=None):
            return NOW.astimezone(tz)
    monkeypatch.setattr(news, "datetime", FixedClock)
    async def sources(client, cache, name, now):
        return {"articles": [asdict(article())] if name == "Банк России" else [], "source": name,
                "available": True, "fetched_at": NOW.isoformat(), "error": None}
    async def holdings(settings):
        return [news.Bond("Private holding", "ABC123", "Private")], ""
    async def prices(*args):
        return histories()[0]
    monkeypatch.setattr(news, "source_news", sources)
    monkeypatch.setattr(news, "portfolio_bonds", holdings)
    monkeypatch.setattr(news, "price_history", prices)
    index = type("Index", (), {"qdrant_url": "fake", "collection": "test", "embedding_model": "test"})()
    cache = SourceCache(tmp_path / "source.sqlite3")
    settings = Settings(openrouter_api_key="test", t_invest_token="secret-account-token")
    result = await news.bond_news(settings, cache=cache, index=index)
    assert len(result.articles) == 1
    assert result.articles[0]["bonds"][0]["name"] == "Private holding"
    job = cache.next_observation(index_namespace(index))
    assert job
    assert "Private" not in job["payload"] and "secret-account-token" not in job["payload"]
    assert "Дата публикации" in json.loads(job["payload"])["text"]


def test_news_reply_filters_issuer_and_does_not_invent_a_missing_result():
    feed = news.NewsFeed(articles=[{**asdict(article(title="Газпром Капитал: облигации")), "bonds": []}],
                         sources=[{"available": False}])
    assert "Источник" in news.news_answer(feed, "Новости Газпрома")
    assert "не найдено" in news.news_answer(feed, "Новости Самолета")
    assert "неполной" in news.news_answer(feed, "Новости")


def test_chat_news_bypasses_llm_and_returns_one_sourced_answer(monkeypatch):
    import asyncio
    from types import SimpleNamespace
    from bond_agent.agent import BondAgent
    instance = object.__new__(BondAgent)
    instance.settings = SimpleNamespace(max_history_chars=20000, sandbox_account_id="", is_sandbox=True)
    instance.local_tools = SimpleNamespace(store=SimpleNamespace(get=lambda: None), table_store=SimpleNamespace(latest=lambda: None))
    instance.knowledge_tools = SimpleNamespace(index=None)
    async def no_confirmation(*args): return None
    async def feed(*args, **kwargs):
        return news.NewsFeed(articles=[{**asdict(article()), "bonds": []}], sources=[{"available": True}])
    instance._handle_trade_confirmation = no_confirmation
    monkeypatch.setattr(news, "bond_news", feed)
    response = asyncio.run(instance.respond([{"role": "user", "content": "Покажи новости облигаций"}]))
    assert response.count("[Источник]") == 1
    assert "Банк России сохранил ключевую ставку" in response


@pytest.mark.parametrize(("title","days","visible","important"), [
    ("Купон облигации выплачен", 7, True, False),
    ("Купон облигации выплачен", 7.001, False, False),
    ("Банк России снизил ключевую ставку до 15%", 21, True, True),
    ("Эмитент не выплатил купон", 20, True, True),
    ("Эмитент допустил технический дефолт", 21.01, False, True),
    ("Аналитики ожидают, что Банк России снизит ключевую ставку", 10, False, False),
    ("Аналитик предложил Банку России снизить ключевую ставку", 10, False, False),
    ("Эмитент не допустил технического дефолта по облигациям", 10, False, False),
    ("Риск невыплаты купона вырос", 10, False, False),
    ("Банк России сохранил ключевую ставку", -1, False, True),
])
def test_news_windows_and_factual_importance(title, days, visible, important):
    a = article(title=title, summary="", published_at=(NOW - timedelta(days=days)).isoformat())
    assert news.in_news_window(a, NOW) is visible
    assert bool(news.importance_reason(a)) is important


def test_window_includes_all_recent_articles_and_archived_macro_without_a_held_ticker():
    recent = [asdict(article(id=str(i), title="Размещение облигаций")) for i in range(75)]
    decision = asdict(article(id="decision", published_at=(NOW - timedelta(days=20)).isoformat()))
    old = asdict(article(id="old", title="Размещение облигаций", summary="", published_at=(NOW - timedelta(days=10)).isoformat()))
    radar = {"entries": [{"article": a, "tickers": []} for a in [old, decision, recent[0]]]}
    values = news.window_articles(({"articles": recent},), radar, NOW)
    assert len(values) == 76 and "decision" in values and "old" not in values


def test_rate_decision_answer_excludes_trading_band_updates_and_portfolio_followup_keeps_matches():
    base = {**asdict(article()), "bonds": [], "importance_reason": "Решение по ключевой ставке"}
    technical = {**base, "title": "Изменены границы ценового коридора", "summary": "Решение биржи",
                 "importance_reason": None}
    feed = news.NewsFeed(articles=[technical, base], sources=[{"available": True}])
    reply = news.news_answer(feed, "Были ли новости о решении по ключевой ставке?")
    assert base["title"] in reply and technical["title"] not in reply
    assert "не найдено подтверждённых решений" in news.news_answer(
        news.NewsFeed(articles=[technical]), "Новости о решении по ключевой ставке")
    linked = {**technical, "bonds": [{"name": "Медскан", "relation": "эмитент", "market": {"correlation": None, "reaction": None}}]}
    assert technical["title"] in news.news_answer(news.NewsFeed(articles=[linked]), "А какие новости относятся к моему портфелю?")


def test_news_for_empty_portfolio_says_one_thing():
    """Ручной тест 3 декабря 2026: «…публикаций нет. В портфеле пока нет облигаций для сопоставления» без точки."""
    empty = news.NewsFeed(articles=[], sources=[{"available": True}], portfolio_note=news.NO_PORTFOLIO_BONDS)
    answer = news.news_answer(empty, "Новости по моим облигациям")
    assert answer.startswith("В портфеле пока нет облигаций") and "публикаций нет" not in answer
    held = news.NewsFeed(articles=[], sources=[{"available": True}], portfolio_note="Связи рассчитаны для 30 крупнейших позиций")
    assert news.news_answer(held, "Новости по моим облигациям").endswith("позиций.")

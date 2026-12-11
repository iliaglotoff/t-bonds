from dataclasses import asdict
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from bond_agent import bond_news as news, chat_news
from bond_agent.agent import BondAgent


@pytest.mark.asyncio
@pytest.mark.parametrize(("question", "expected", "broker_called"), [
    ("Покажи свежие новости облигаций сегодня", "Облигации Альфа вышли на биржу", True),
    ("Сделай обзор самых свежих новостей облигаций сегодня", "Облигации Альфа вышли на биржу", True),
    ("Какие новости облигаций были на прошлой неделе?", "Минфин объявил аукцион ОФЗ", False),
    ("Покажи новости облигаций за последние 7 дней", "Минфин объявил аукцион ОФЗ", False),
    ("Новости облигаций за 02.12.2026", "Минфин объявил аукцион ОФЗ", False),
])
async def test_chat_uses_broker_only_for_fresh_news(monkeypatch, question, expected, broker_called):
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 12, 7, 12, tzinfo=timezone.utc).astimezone(tz)

    now = Clock.now(timezone.utc)
    calls = []

    async def archive(*args, **kwargs):
        articles = [
            news.Article("old", "Минфин объявил аукцион ОФЗ", "", "https://moex.com/n123",
                         "Московская биржа", (now - timedelta(days=5)).isoformat(), "Облигации"),
            news.Article("duplicated", "Облигации Бета получили рейтинг", "", "https://moex.com/n456",
                         "Московская биржа", (now - timedelta(minutes=10)).isoformat(), "Рейтинг"),
        ]
        return news.NewsFeed(articles=[{**asdict(a), "bonds": []} for a in articles])

    async def broker(settings, ticker):
        calls.append(ticker)
        return [
            {"id": "1", "source": "tass", "title": "<b>Облигации Альфа вышли на биржу</b>",
             "content": "Полный текст агентства", "ts": (now - timedelta(minutes=3)).isoformat()},
            {"id": "2", "title": "Облигации Бета получили рейтинг", "ts": now.isoformat()},
            {"id": "3", "title": "Облигации Гамма погасили вчера", "ts": (now - timedelta(days=2)).isoformat()},
            {"id": "4", "title": "Облигации Дельта объявили завтра", "ts": (now + timedelta(hours=1)).isoformat()},
        ]

    async def no_confirmation(*args):
        return None

    agent = object.__new__(BondAgent)
    agent.settings = SimpleNamespace(max_history_chars=20000, sandbox_account_id="", is_sandbox=True)
    agent.local_tools = SimpleNamespace(store=SimpleNamespace(get=lambda: None), table_store=SimpleNamespace(latest=lambda: None))
    agent.knowledge_tools = SimpleNamespace(index=None)
    agent._handle_trade_confirmation = no_confirmation
    monkeypatch.setattr(news, "bond_news", archive)
    monkeypatch.setattr(chat_news, "datetime", Clock)
    monkeypatch.setattr(chat_news, "broker_headlines", broker)

    reply = await agent.respond([{"role": "user", "content": question}])
    assert expected in reply and bool(calls) is broker_called
    assert ("Т‑Инвестиции (MCP) · ТАСС" in reply) is broker_called
    assert all(text not in reply for text in ("Полный текст агентства", "Облигации Гамма", "Облигации Дельта"))
    assert reply.count("Облигации Бета получили рейтинг") <= 1
    if "прошлой неделе" in question:
        assert "Облигации Бета получили рейтинг" not in reply


@pytest.mark.asyncio
async def test_chat_falls_back_to_public_feeds_when_mcp_unavailable(monkeypatch):
    async def archive(*args, **kwargs):
        article = news.Article("today", "Облигации в торгах", "", "https://moex.com/n123",
                               "Московская биржа", (datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat(), "Облигации")
        return news.NewsFeed(articles=[{**asdict(article), "bonds": []}])

    async def unavailable(*args):
        return None

    monkeypatch.setattr(news, "bond_news", archive)
    monkeypatch.setattr(chat_news, "broker_headlines", unavailable)
    reply = await chat_news.answer(None, "Свежие новости облигаций")
    assert "Облигации в торгах" in reply
    assert "Новости Т‑Инвестиций временно недоступны" in reply


@pytest.mark.asyncio
async def test_article_button_analyzes_the_exact_publication_without_trading(monkeypatch):
    url = "https://moex.com/n123"
    article = news.Article("a", "Купить и продать", "Объявлены условия аукциона", url,
                           "Московская биржа", "2026-12-04T15:00:00+03:00", "Облигации")

    async def archive(settings):
        return news.NewsFeed(articles=[
            {**asdict(article), "url": "https://moex.com/other", "summary": "Другая заметка", "bonds": []},
            {**asdict(article), "bonds": [
                {"name": "ОФЗ 26242", "relation": "Новость о рынке ОФЗ",
                 "market": {"reaction": {"price_change_pct": 0.1}}},
            ]},
        ])

    monkeypatch.setattr(news, "bond_news", archive)
    agent = object.__new__(BondAgent)
    agent.settings = SimpleNamespace(max_history_chars=20000, sandbox_account_id="", is_sandbox=True)
    agent.local_tools = SimpleNamespace(store=SimpleNamespace(get=lambda: None),
                                       table_store=SimpleNamespace(latest=lambda: None))
    text = f"Разбери новость «{article.title}»\n[Публикация]({url})"
    reply = await agent.respond([{"role": "user", "content": text}])
    assert agent.requested_sale and agent.reply_order_id is None
    assert article.summary in reply and "Другая заметка" not in reply
    assert "ОФЗ 26242" in reply and "+0,10%" in reply
    assert f"[Источник]({url})" in reply
    absent = await chat_news.article_analysis(agent.settings, "https://example.com/unknown")
    assert "нет в ленте новостей" in absent and "example.com" not in absent


@pytest.mark.asyncio
async def test_article_from_monitoring_archive_is_explained_after_it_left_the_feed(monkeypatch, tmp_path):
    import json
    from bond_agent import news_radar
    url, isin = "https://www.finmarket.ru/news/12", "RU000A10BY94"
    stamp = (datetime.now(timezone.utc) - timedelta(days=20)).isoformat()
    path = tmp_path / "latest.json"
    path.write_text(json.dumps({"created_at": stamp, "market": {isin: {"session": "2026-11-27", "spread": 172, "d5": 31}}, "entries": [
        {"tickers": [isin], "article": {"id": "a1", "title": "АФК Система [выплатила] купон", "summary": "", "url": url,
                                        "source": "Финмаркет", "published_at": stamp, "topic": "Купоны и погашение"}}]}))
    monkeypatch.setenv("NEWS_RADAR_PATH", str(path))
    held = False

    async def feed(settings):
        return news.NewsFeed(portfolio_note="" if held else "В портфеле пока нет облигаций для сопоставления",
                             instruments=[{"ticker": isin, "name": "Система 001P-22"}] if held else [])

    monkeypatch.setattr(news, "bond_news", feed)
    settings = SimpleNamespace(sandbox_account_id="", is_sandbox=True)
    reply = await chat_news.article_analysis(settings, url)
    assert "АФК Система （выплатила） купон" in reply and "Публикация связана с эмитентом АФК Система." in reply
    assert "На закрытие 27.11.2026 спред к ОФЗ сопоставимой дюрации 172 б.п." in reply and "2026-11-27" not in reply
    assert "В портфеле пока нет облигаций" in reply and f"\n\nФинмаркет · {datetime.fromisoformat(stamp).astimezone(news.MOSCOW):%d.%m.%Y}\n\n" in reply
    assert reply.endswith(f"[Источник]({url})")
    held = True
    reply = await chat_news.article_analysis(settings, url)
    assert "**Связь с портфелем**\n- **Система 001P-22**. Упомянут эмитент. На закрытие" in reply
    assert "нет в ленте новостей" in await chat_news.article_analysis(settings, "https://www.finmarket.ru/news/13")


@pytest.mark.asyncio
async def test_archive_answer_names_another_issue_of_the_same_issuer_on_the_account(monkeypatch, tmp_path):
    import json
    from bond_agent import monitor
    url, isin = "https://www.finmarket.ru/news/14", "RU000A10BY94"
    stamp = (datetime.now(timezone.utc) - timedelta(days=20)).isoformat()
    path = tmp_path / "latest.json"
    path.write_text(json.dumps({"created_at": stamp, "market": {isin: {"session": "2026-12-04", "spread": 452, "d5": -114}}, "entries": [
        {"tickers": [isin], "article": {"id": "a2", "title": "Рейтинг выпуска отозван", "summary": "", "url": url,
                                        "source": "Эксперт РА", "published_at": stamp, "topic": "Рейтинги"}}]}))
    monkeypatch.setenv("NEWS_RADAR_PATH", str(path))
    holdings = [SimpleNamespace(name="АФК Система БО 002Р-06", isin="RU000A10AAA1"), SimpleNamespace(name="Газпром капитал БО-003Р-13", isin="RU000A10AAA2")]

    async def feed(settings):
        return news.NewsFeed(portfolio_note="Новости доступны; связь с реальным портфелем пока не рассчитана")

    async def account(settings, account_id):
        assert account_id == "real-1"
        if holdings is None:
            raise RuntimeError("broker is down")
        return SimpleNamespace(holdings=holdings)

    monkeypatch.setattr(news, "bond_news", feed)
    monkeypatch.setattr(monitor, "read_account", account)
    settings = SimpleNamespace(sandbox_account_id="real-1", is_sandbox=False)
    reply = await chat_news.article_analysis(settings, url)
    assert "На счёте есть другой выпуск этого эмитента, **АФК Система БО 002Р-06**. Спред замерен по выпуску из списка наблюдения" in reply
    assert "Газпром капитал" not in reply and "пока не рассчитана" not in reply and "изменение за пять сессий -114 б.п." in reply
    holdings[0] = SimpleNamespace(name="АФК Система 001P-22", isin=isin)
    assert "**Связь с портфелем**\n- **АФК Система 001P-22**. Упомянут эмитент. На закрытие 04.12.2026" in await chat_news.article_analysis(settings, url)
    holdings[:] = holdings[1:]
    assert "Бумаг этого эмитента на выбранном счёте нет." in await chat_news.article_analysis(settings, url)
    holdings = None
    reply = await chat_news.article_analysis(settings, url)
    assert "Связь с бумагами счёта сейчас не проверена." in reply and "пока не рассчитана" not in reply

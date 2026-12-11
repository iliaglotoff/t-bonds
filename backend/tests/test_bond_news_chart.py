import re
from dataclasses import asdict
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

from bond_agent import bond_news as news
from bond_agent import bond_news_chart as charts
from test_bond_news import NOW, article, histories

BOND = news.Bond('ОФЗ 26241', 'SU26241RMFS8', 'ОФЗ')
SOURCES = [{'source': 'Банк России', 'available': True, 'fetched_at': NOW.isoformat(), 'error': None}]


def sample():
    bond, index = histories()
    return charts.build_chart(BOND, bond, index, [article(published_at='2026-11-01T12:00:00Z')], SOURCES, NOW)


def test_chart_uses_common_closes_normalizes_same_base_and_marks_actual_publication_dates():
    prices, benchmark = histories()
    prices.pop(sorted(prices)[10])
    articles = [article(published_at='2026-11-01T22:00:00Z'),  # Moscow: November 2
                article(id='unrelated', title='Купон другой компании', summary='', topic='Купоны и погашение'),
                article(id='unfinished', published_at=NOW.isoformat()),
                article(id='stale', published_at=(NOW - timedelta(days=35)).isoformat())]
    chart = charts.build_chart(BOND, prices, benchmark, articles, SOURCES, NOW)
    assert len(chart.points) == 34
    assert chart.points[0]['price_change_pct'] == chart.points[0]['benchmark_change_pct'] == 0
    assert chart.points[-1]['price_change_pct'] == chart.points[-1]['benchmark_change_pct']
    assert len(chart.events) == 1
    assert chart.events[0]['date'] == '2026-11-02'
    assert chart.events[0]['reaction']['from_date'] < chart.events[0]['date'] < chart.events[0]['reaction']['to_date']
    assert chart.market['correlation'] == 1
    assert chart.market['reaction'] is None  # no fake single-news reaction attached to overall chart


def test_empty_missing_and_partial_data_are_explicit_without_zero_filled_prices():
    chart = charts.build_chart(BOND, {'2026-11-17': 90}, {}, [], SOURCES, NOW)
    assert chart.points == [] and chart.events == []
    assert 'Недостаточно' in chart.note and chart.market['correlation'] is None
    p, b = histories()
    partial = charts.build_chart(BOND, p, b, [], [{**SOURCES[0], 'available': False}], NOW)
    assert 'неполными' in partial.note
    assert 'не найдено' in charts.chart_summary(partial)
    assert 'r=1' in charts.chart_summary(partial)


def test_resolve_requires_an_unambiguous_owned_instrument():
    other = news.Bond('ОФЗ26242', 'SU26242RMFS6', 'ОФЗ')
    for query in ['график SU26241RMFS8', 'График ОФЗ 26241', 'График ОФЗ26241']:
        assert charts.resolve_bond([BOND, other], query) == BOND
    assert charts.resolve_bond([BOND, other], 'разбери график') is None
    assert charts.resolve_bond([BOND, other], 'SU26241RMFS8 и SU26242RMFS6') is None
    assert charts.resolve_bond([BOND], 'мой график') == BOND
    assert charts.resolve_bond([BOND], 'график SU26242RMFS6') is None
    assert charts.resolve_bond([BOND], 'график 26242') is None
    assert charts.resolve_bond([], 'SU26241RMFS8') is None
    q = 'Разбери график Медскан 001Р-02, его корреляцию с RGBI и новости.'
    assert charts.resolve_bond([BOND], q) is None
    assert charts.chart_issue_query(q) == 'Медскан 001Р-02'
    target = news.Bond('Медскан 001P-02', 'RU000A10EYY0', 'Медскан')
    assert charts.resolve_bond([other, target], q) == target


@pytest.mark.asyncio
async def test_chart_load_reuses_public_caches_and_does_not_require_llm_or_trade_tools(tmp_path, monkeypatch):
    from bond_agent.source_cache import SourceCache
    seen = []
    async def prices(client, cache, ticker, now):
        seen.append(ticker)
        return histories()[0]
    async def source(client, cache, name, now):
        return {**SOURCES[0], 'source': name, 'articles': [asdict(article(published_at='2026-11-01T12:00:00Z'))]}
    monkeypatch.setattr(news, 'price_history', prices)
    monkeypatch.setattr(news, 'source_news', source)
    class FixedClock(datetime):
        @classmethod
        def now(cls, tz=None):
            return NOW.astimezone(tz)
    monkeypatch.setattr(charts, 'datetime', FixedClock)
    chart = await charts.load_chart(SimpleNamespace(), BOND, cache=SourceCache(tmp_path / 'cache.sqlite3'))
    assert set(seen) == {BOND.ticker, 'RGBI'}
    assert len(chart.events) == 1  # source deduplication
    assert chart.points


@pytest.mark.asyncio
@pytest.mark.parametrize('provider_fails', [False, True])
@pytest.mark.parametrize('editorial', [
    '{"focus":"market","event_ids":[]}',
    '{"focus":"market","event_ids":[],"text":"Цена упала на 10% из-за новости"}',
    'Цена упала на 10% из-за новости',
])
async def test_chat_analysis_receives_same_chart_data_no_tools_and_preserves_streaming(monkeypatch, provider_fails, editorial):
    from bond_agent.agent import BondAgent
    instance = object.__new__(BondAgent)
    instance.settings = SimpleNamespace(max_history_chars=20000, sandbox_account_id='', is_sandbox=True,
                                        openrouter_model='openai/gpt-4o-mini', max_response_tokens=2000)
    instance.local_tools = SimpleNamespace(store=SimpleNamespace(get=lambda: None), table_store=SimpleNamespace(latest=lambda: None))
    async def confirmation(*args): return None
    async def holdings(*args): return [BOND], ''
    chart = sample()
    async def load(*args, **kwargs): return chart
    stream = []
    async def complete(request, model, text_sink=None):
        import json
        assert model == 'openai/gpt-4o-mini'
        assert 'tools' not in request
        context = json.loads(request['messages'][-1]['content'].split('\n', 1)[1])
        assert context == asdict(chart)
        assert request['response_format'] == {'type': 'json_object'}
        assert text_sink is None  # private JSON must never be streamed to the user
        if provider_fails: raise RuntimeError('provider unavailable')
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=editorial))]), model
    instance._handle_trade_confirmation = confirmation
    instance._completion_with_fallbacks = complete
    monkeypatch.setattr(news, 'portfolio_bonds', holdings)
    monkeypatch.setattr(charts, 'load_chart', load)
    answer = await instance.respond([{'role': 'user', 'content': 'Проанализируй график SU26241RMFS8 и новости'}], text_sink=stream.append)
    if provider_fails or editorial != '{"focus":"market","event_ids":[]}':
        assert 'r=1' in answer and 'не доказывает' in answer
        assert 'Цена упала на 10%' not in answer and len(stream) == 1
    else:
        assert 'Разница изменений' in answer and stream[-1] == answer
        assert len(stream) == 2 and 'Чистая цена' in stream[0]


def test_verified_summary_cannot_change_return_sign_or_relabel_publication():
    p = {'2026-11-01': 77.461, '2026-11-02': 77.515}
    b = {'2026-11-01': 112.93, '2026-11-02': 111.59}
    chart = charts.build_chart(BOND, p, b, [article(published_at='2026-11-01T12:00:00Z')], SOURCES, NOW)
    text = charts.chart_summary(chart, focus='market', event_ids=['invented-id'])
    assert '+0,07%' in text and '-1,19%' in text
    assert '77,461% → 77,515% номинала' in text and '112,93 → 111,59 пункта' in text
    assert not re.search(r'(?<![\d.])\d+\.\d+(?![\d.])', text.split('[')[0]), 'числа клиенту — с десятичной запятой'
    # Даты клиенту — дд.мм.гггг (ручной тест 3 декабря 2026: были «2026-11-05»).
    assert '01.11.2026 — 02.11.2026' in text and '01.11.2026 · [Банк России сохранил ключевую ставку]' in text
    assert 'не доказывает' in text and 'r=' not in text

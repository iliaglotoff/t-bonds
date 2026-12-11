import asyncio
import json
from types import SimpleNamespace

import pytest

from bond_agent.basket import BasketStore
from bond_agent.selection_explanation import is_selection_explanation
from test_trade_intent_routes import make_agent, saved_basket
from test_mobile_api import client


@pytest.mark.parametrize('text', ['Почему выбраны именно эти бумаги?', 'Почему эти бумаги?',
    'Объясни выбор облигаций', 'По каким критериям подобраны эти выпуски?', 'Поясни подбор'])
def test_explanation_intent(text):
    assert is_selection_explanation(text)


@pytest.mark.parametrize('text', ['Почему падает цена ОФЗ?', 'Купи эти бумаги и объясни почему',
    'Продай выбранные бумаги', 'Подбери другие облигации и объясни выбор', 'Что такое подбор облигаций?'])
def test_market_questions_and_new_trades_are_not_archived_explanations(text):
    assert not is_selection_explanation(text)


def setup_selection(tmp_path, monkeypatch):
    agent = make_agent(tmp_path)
    saved_basket(agent)
    basket = BasketStore(agent.settings.basket_path).get()
    basket.title = 'Все отрасли · от AA · баланс доходности и надёжности'
    basket.legs[0].name = 'РЕСО-Лизинг БО-П-08'
    basket.legs[0].rating = 'AA · Эксперт РА'
    basket.legs[0].yield_pct = 21.8
    BasketStore(agent.settings.basket_path).save(basket)
    def forbidden(*args, **kwargs):
        pytest.fail('An explanation must not connect to MCP, refresh holdings or prepare trades')
    monkeypatch.setattr('bond_agent.agent.TInvestMCPGateway', forbidden)
    monkeypatch.setattr('bond_agent.agent.account_snapshot', forbidden)
    monkeypatch.setattr(agent, '_handle_trade_confirmation', forbidden)
    return agent


def test_grounded_snapshot_reaches_model_without_external_reads(tmp_path, monkeypatch):
    agent = setup_selection(tmp_path, monkeypatch)
    before = agent.settings.basket_path.read_bytes()
    async def completion(request, model, text_sink):
        assert 'tools' not in request and 'tool_choice' not in request
        snapshot = json.loads(request['messages'][1]['content'])
        assert snapshot['bonds'][0]['name'] == 'РЕСО-Лизинг БО-П-08'
        assert snapshot['bonds'][0]['yield_pct'] == 21.8
        assert snapshot['selection'] == 'Все отрасли · от AA · баланс доходности и надёжности'
        if text_sink:
            text_sink('По сохранённому расчёту')
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content='Объяснение сохранённого подбора'))]), model
    monkeypatch.setattr(agent, '_completion_with_fallbacks', completion)
    chunks = []
    answer = asyncio.run(agent.respond([{'role': 'user', 'content': 'Почему выбраны именно эти бумаги?'}], text_sink=chunks.append))
    assert answer == 'Объяснение сохранённого подбора' and chunks
    assert agent.settings.basket_path.read_bytes() == before


def test_model_failure_still_returns_saved_facts_and_replaces_stream(tmp_path, monkeypatch):
    agent = setup_selection(tmp_path, monkeypatch)
    async def fail(*args):
        raise TimeoutError('provider unavailable')
    monkeypatch.setattr(agent, '_completion_with_fallbacks', fail)
    chunks = []
    answer = asyncio.run(agent.respond([{'role': 'user', 'content': 'Почему эти бумаги?'}], text_sink=chunks.append))
    assert 'РЕСО-Лизинг БО-П-08' in answer and '21.8%' in answer and 'AA' in answer
    assert 'не текущие котировки' in answer and 'причины ранжирования' in answer
    assert 'Источник данных сейчас недоступен' not in answer and chunks[-1] == answer


@pytest.mark.parametrize('scope', ['another-account', 'another-mode', 'empty', 'other-user'])
def test_selection_cannot_cross_account_environment_or_user(tmp_path, monkeypatch, scope):
    agent = setup_selection(tmp_path, monkeypatch)
    if scope == 'another-account':
        agent.settings.sandbox_account_id = 'different-account'
    elif scope == 'another-mode':
        agent.settings = agent.settings.model_copy(update={'t_invest_mcp_url': 'https://invest-public-api.tbank.ru/mcp'})
    elif scope == 'empty':
        agent.settings.basket_path.unlink()
    else:
        agent.settings = agent.settings.for_user('otheruser')
    async def forbidden(*args):
        pytest.fail('A missing selection must not be invented by the model')
    monkeypatch.setattr(agent, '_completion_with_fallbacks', forbidden)
    answer = asyncio.run(agent.respond([{'role': 'user', 'content': 'Почему выбраны именно эти бумаги?'}]))
    assert 'Не нашёл сохранённую подборку' in answer
    assert 'РЕСО' not in answer


@pytest.mark.parametrize('endpoint', ['/v1/chat', '/v1/chat/stream'])
def test_http_explanation_is_saved_once_even_when_provider_and_mcp_fail(client, monkeypatch, endpoint):
    import mobile_api
    from bond_agent.agent import BondAgent
    from test_mobile_api import _login
    headers = _login(client)
    context = mobile_api.ctx(headers['Authorization'])
    context.store.assign_sandbox_account(context.user.user_id, 'test-account')
    context.store.set_sandbox_account(context.user.user_id, 'test-account')
    scoped = mobile_api.ctx(headers['Authorization'])
    agent = make_agent(scoped.settings.basket_path.parent, scoped.settings)
    saved_basket(agent)
    def forbidden(*args, **kwargs):
        pytest.fail('Explanation tried to contact MCP')
    async def fail(*args, **kwargs):
        raise ConnectionError('provider unavailable')
    monkeypatch.setattr('bond_agent.agent.TInvestMCPGateway', forbidden)
    monkeypatch.setattr('bond_agent.agent.account_snapshot', forbidden)
    monkeypatch.setattr(BondAgent, '_completion_with_fallbacks', fail)
    async def no_brands(*args): return False
    monkeypatch.setattr(mobile_api, 'attach_basket_brands', no_brands)
    response = client.post(endpoint, headers=headers, json={'messages': [
        {'role': 'user', 'content': 'Почему выбраны именно эти бумаги?'}]})
    assert response.status_code == 200, response.text
    if endpoint.endswith('/stream'):
        events = [json.loads(line[6:]) for line in response.text.splitlines() if line.startswith('data: ')]
        done = [event for event in events if event['type'] == 'done']
        assert len(done) == 1
        result = done[0]['result']
        assert any(e['type'] == 'text' and 'Тест 001' in e['text'] for e in events)
    else:
        result = response.json()
    assert result['failed'] is False and 'Тест 001' in result['reply']
    assert result['basket'] is None and result['order'] is None
    history = client.get('/v1/chat/history', headers=headers).json()['messages']
    assert len(history) == 2
    assert history[-1]['text'] == result['reply']

def test_followup_risk_uses_the_selected_issues_and_their_published_grades():
    from bond_agent.selection_explanation import selection_table_reply
    table = SimpleNamespace(title="Подобранные облигации", columns=["Выпуск", "Рейтинг"],
        rows=[["Первый", "АКРА · A(RU)"], ["Второй", "Эксперт РА · ruBBB-"], ["Третий", "—"]])
    answer, attach = selection_table_reply("А какой риск у такого портфеля?", table)
    assert "BBB- у выпуска Второй" in answer and "нет подтверждённого рейтинга" in answer and not attach
    assert selection_table_reply("Превышен ли риск в моём портфеле?", table) is None

def test_newer_discovery_table_explains_its_own_issues_before_old_basket(tmp_path, monkeypatch):
    agent = setup_selection(tmp_path, monkeypatch)
    agent.local_tools.call("publish_table", {"title": "Подобранные облигации",
        "columns": ["Выпуск", "Рейтинг"], "rows": [["Новый выпуск", "АКРА · A(RU)"]], "notes": "рейтинг от A-"})
    answer = asyncio.run(agent.respond([{"role": "user", "content": "Почему выбраны именно эти бумаги?"}]))
    assert "рейтинг от A-" in answer and "Новый выпуск" in answer and "РЕСО" not in answer

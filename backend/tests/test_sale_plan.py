import asyncio
from decimal import Decimal

import pytest
import mobile_api
from bond_agent.basket import BasketStore
from bond_agent.monitor import Account, Holding
from bond_agent.monitor_store import MonitorStore
from bond_agent.sale_plan import is_all_bonds_sale, prepare_all_bonds_sale
from test_trade_intent_routes import make_agent, saved_basket
from test_mobile_api import client, _login

SALE = 'Подготовь лимитные заявки на продажу всех облигаций из моего портфеля по текущим ценам спроса. Перед отправкой покажи параметры каждой заявки'
UI_SALE = 'Подготовь лимитную продажу всех облигаций из портфеля по ценам спроса'

@pytest.mark.parametrize('text', [SALE, UI_SALE, 'Продай все облигации', 'Продайте все бумаги из моего портфеля по лучшей цене спроса',
    'Подготовь продажу всех облигаций по текущим ценам спроса', 'Sell all bonds in my portfolio', 'Продай весь портыель'])
def test_explicit_all_sale(text):
    assert is_all_bonds_sale(text)

@pytest.mark.parametrize('text', ['Стоит ли продать все облигации?', 'Не продавай все облигации',
    'Продай все облигации Новотранс', 'Продай все облигации кроме ОФЗ', 'Продай все облигации если цена вырастет',
    'Продай 2 облигации Новотранс', 'Подготовь продажу Газпрома', 'Купи все облигации',
    'Sell all bonds in my portfolio except OFZ', 'Do not sell all bonds', 'Sell all OFZ', 'Продай ОФЗ в портфеле'])
def test_never_expands_a_narrower_or_conditional_request(text):
    assert not is_all_bonds_sale(text)


def setup(agent, monkeypatch, count=2):
    holdings = [Holding(uid=f'u{i}', name=f'Компания {i}', instrument_id=f'TEST{i}_TQCB', quantity=4+i*2,
                        lot=2, nominal=Decimal(1000), unit=Decimal(980), accrued=Decimal('3.5')) for i in range(count)]
    account = Account(agent.settings.sandbox_account_id, Decimal(19), holdings)
    async def read(*args): return account
    async def price(*args): return Decimal('97.85')
    monkeypatch.setattr('bond_agent.sale_plan.read_account', read)
    monkeypatch.setattr('bond_agent.sale_plan.limit_price_for', price)
    def forbidden(*args, **kwargs): pytest.fail('No model or trade submission in sale preparation')
    monkeypatch.setattr(agent, '_completion_with_fallbacks', forbidden)
    monkeypatch.setattr(agent, '_handle_trade_confirmation', forbidden)
    return account


@pytest.mark.parametrize('request_text', [SALE, UI_SALE, 'Sell all bonds in my portfolio', 'Продай весь портыель'])
def test_exact_screenshot_request_prepares_plan_instead_of_pending_buy(tmp_path, monkeypatch, request_text):
    agent = make_agent(tmp_path)
    old = saved_basket(agent, status='pending')
    setup(agent, monkeypatch)
    reply = asyncio.run(agent.respond([{'role':'user', 'content':request_text}]))
    assert 'Подготовлен план продажи' in reply and 'покупк' not in reply.lower()
    assert agent.requested_sale is True
    event = MonitorStore(agent.settings.monitor_path).get(agent.settings.sandbox_account_id, agent.last_rebalance['event']['id'])
    assert len(event.actions) == 2 and event.status == 'new'
    assert all(a.side == 'sell' and a.limit_price_pct == Decimal('97.85') for a in event.actions)
    assert [a.lots for a in event.actions] == [2,3]
    assert event.before_max_issuer_pct > 0
    assert '97,85%' in event.actions[0].message
    # Выручка с НКД: 4 шт × (978,50 + 3,50) ₽ — ручной тест 3 декабря 2026 (в карточке была сумма без НКД).
    assert event.actions[0].amount_rub == 3928.0 and 'с НКД' in event.text
    assert 'limit_price_pct' not in event.public()['actions'][0]
    assert BasketStore(agent.settings.basket_path).get() == old


def test_sell_this_never_expands_to_the_previous_bulk_request(tmp_path, monkeypatch):
    agent = make_agent(tmp_path)
    setup(agent, monkeypatch)
    dialogue = [
        {'role': 'user', 'content': 'Sell all bonds in my portfolio'},
        {'role': 'assistant', 'content': 'Не удалось подготовить заявку на продажу ОФЗ 26252.'},
        {'role': 'user', 'content': 'Sell this'},
    ]
    answer = asyncio.run(agent.respond(dialogue))
    assert 'Какой именно выпуск' in answer
    assert agent.requested_sale and agent.last_rebalance is None
    assert agent.local_tools.order_store.get() is None


@pytest.mark.parametrize('endpoint', ['/v1/chat', '/v1/chat/stream'])
def test_sale_error_followup_uses_saved_fact_without_tools(client, monkeypatch, endpoint):
    import json
    headers = _login(client)
    scope = mobile_api.ctx(headers['Authorization'])
    scope.store.append_chat(scope.user.user_id, 'Sell this', {
        'reply': 'Не удалось подготовить продажу.',
        'events': [{'tool': 'prepare_trade_order', 'status': 'error',
                    'detail': '404 https://private.example/InstrumentsService/BondBy'}],
    }, [])

    def forbidden(*args, **kwargs):
        pytest.fail('A question about the previous error must not call the model or send a trade')

    monkeypatch.setattr(mobile_api, 'BondAgent', forbidden)
    monkeypatch.setattr(mobile_api, 'submit_confirmed_order', forbidden)
    response = client.post(endpoint, headers=headers, json={'messages': [{'role': 'user', 'content': 'Какой ошибки'}]})
    assert response.status_code == 200, response.text
    if endpoint.endswith('/stream'):
        result = next(item['result'] for item in
                      (json.loads(line[6:]) for line in response.text.splitlines() if line.startswith('data: '))
                      if item['type'] == 'done')
    else:
        result = response.json()
    assert 'не нашёл выпуск по идентификатору' in result['reply']
    assert 'private.example' not in result['reply']
    assert result['order'] is None and result['basket'] is None and result['rebalance'] is None


def test_missing_button_reattaches_same_plan_and_stale_plan_is_replaced(tmp_path, monkeypatch):
    agent = make_agent(tmp_path); account = setup(agent, monkeypatch)
    conversation = [{'role':'user','content':SALE}]
    asyncio.run(agent.respond(conversation)); first = agent.last_rebalance['event']['id']
    asyncio.run(agent.respond([*conversation,{'role':'assistant','content':'План подготовлен'},{'role':'user','content':'Нет кнопки'}]))
    assert agent.last_rebalance['event']['id'] == first
    account.cash += Decimal(1)
    asyncio.run(agent.respond(conversation))
    assert agent.last_rebalance['event']['id'] != first
    assert MonitorStore(agent.settings.monitor_path).get(account.account_id,first).status == 'dismissed'


def test_no_bid_does_not_publish_partial_plan(tmp_path,monkeypatch):
    agent=make_agent(tmp_path);setup(agent,monkeypatch)
    async def missing(*args): raise ValueError('no bid')
    monkeypatch.setattr('bond_agent.sale_plan.limit_price_for',missing)
    reply,plan=asyncio.run(prepare_all_bonds_sale(agent.settings))
    assert plan is None and 'не подготовлен' in reply
    assert not agent.settings.monitor_path.exists()


@pytest.mark.parametrize('endpoint',['/v1/chat','/v1/chat/stream'])
def test_api_returns_visible_sale_plan_and_confirmation_preserves_limits(client,monkeypatch,endpoint,tmp_path):
    import json
    headers=_login(client);context=mobile_api.ctx(headers['Authorization'])
    context.store.assign_sandbox_account(context.user.user_id,'test-account')
    context.store.set_sandbox_account(context.user.user_id,'test-account')
    scoped=mobile_api.ctx(headers['Authorization'])
    agent=make_agent(tmp_path,scoped.settings);setup(agent,monkeypatch);saved_basket(agent,status='pending')
    response=client.post(endpoint,headers=headers,json={'messages':[{'role':'user','content':SALE}]})
    assert response.status_code==200,response.text
    result=response.json() if endpoint.endswith('/chat') else next(json.loads(l[6:])['result'] for l in response.text.splitlines() if l.startswith('data: ') and json.loads(l[6:])['type']=='done')
    assert result['failed'] is False and result['rebalance'] and result['order'] is None and result['basket'] is None
    event_id=result['rebalance']['event']['id'];submitted=[]
    async def validate(*args): return None
    async def submit(settings,order):
        assert order.direction=='ORDER_DIRECTION_SELL' and order.order_type=='ORDER_TYPE_LIMIT'
        assert order.price==Decimal('97.85') and order.price_type=='PRICE_TYPE_POINT'
        submitted.append(order);return {'orderId':str(len(submitted))}
    async def finish(settings,event):event.text='Сводка продажи: отправлено 2 заявки.'
    monkeypatch.setattr('bond_agent.rebalance.validate_rebalance',validate)
    monkeypatch.setattr('bond_agent.rebalance.finish_rebalance',finish)
    monkeypatch.setattr(mobile_api,'submit_confirmed_order',submit)
    path=f'/v1/agent/events/{event_id}/confirm'
    assert client.post(path,headers=headers,json={'confirm':False}).status_code==400
    assert not submitted
    confirmed=client.post(path,headers=headers,json={'confirm':True})
    assert confirmed.status_code==200,confirmed.text
    assert len(submitted)==2 and confirmed.json()['event']['status']=='confirmed'
    assert client.post(path,headers=headers,json={'confirm':True}).status_code==409
    assert len(submitted)==2


def test_partial_and_foreign_holdings_are_never_mispriced_as_rubles(tmp_path,monkeypatch):
    agent=make_agent(tmp_path);account=setup(agent,monkeypatch)
    account.holdings[0].nominal_currency='usd'
    answer,plan=asyncio.run(prepare_all_bonds_sale(agent.settings))
    assert plan is None and 'валютным номиналом' in answer
    account.holdings[0].nominal_currency='rub';account.holdings[0].quantity=3
    answer,plan=asyncio.run(prepare_all_bonds_sale(agent.settings))
    assert plan is None and 'количество' in answer


RETRY = "Повтори получение котировок по выпускам моего портфеля и продолжи подготовку продажи"


def test_phone_retry_uses_held_ids_and_recovers_from_partial_quote_failure(tmp_path, monkeypatch):
    agent = make_agent(tmp_path)
    account = setup(agent, monkeypatch)
    ids = [h.instrument_id for h in account.holdings]
    attempted = []
    async def bid(settings, instrument_id, side):
        assert settings is agent.settings and side == "sell"
        attempted.append(instrument_id)
        if instrument_id == ids[1] and attempted.count(instrument_id) == 1:
            raise TimeoutError()
        return Decimal("97.85")
    monkeypatch.setattr("bond_agent.sale_plan.limit_price_for", bid)
    conversation = [{"role": "user", "content": SALE}]
    failure = asyncio.run(agent.respond(conversation))
    assert account.holdings[1].name in failure and account.holdings[0].name not in failure
    assert agent.last_rebalance is None
    conversation.extend([{"role": "assistant", "content": failure}, {"role": "user", "content": RETRY}])
    answer = asyncio.run(agent.respond(conversation))
    assert attempted == ids * 2
    assert "после подтверждения" in answer
    event = agent.last_rebalance["event"]
    assert event["status"] == "new" and len(event["actions"]) == 2
    assert agent.local_tools.order_store.get() is None


@pytest.mark.parametrize("previous", [[], [{"role": "assistant", "content": SALE}],
    [{"role": "user", "content": SALE}, {"role": "user", "content": "Остановись, ничего не готовь"}]])
def test_retry_without_current_user_sale_scope_shows_actual_bids_only(tmp_path, monkeypatch, previous):
    agent = make_agent(tmp_path)
    account = setup(agent, monkeypatch)
    async def bid(settings, instrument_id, side):
        if instrument_id == account.holdings[1].instrument_id:
            raise PermissionError()
        return Decimal("97.85")
    monkeypatch.setattr("bond_agent.sale_plan.limit_price_for", bid)
    answer = asyncio.run(agent.respond([*previous, {"role": "user", "content": RETRY}]))
    assert "Компания 0 — 4 шт., спрос 97.85%" in answer
    assert "Компания 1 — 6 шт., цена спроса недоступна" in answer
    assert agent.last_rebalance is None and agent.local_tools.order_store.get() is None


def test_retry_keeps_single_issue_and_quantity(tmp_path, monkeypatch):
    from unittest.mock import AsyncMock
    agent = make_agent(tmp_path)
    setup(agent, monkeypatch)
    command = "Продай 1 лот ОФЗ 26252"
    single = AsyncMock(return_value="По выпуску нет спроса.")
    monkeypatch.setattr("bond_agent.sale.prepare_simple_sale", single)
    answer = asyncio.run(agent.respond([{"role": "user", "content": command},
        {"role": "assistant", "content": "Не удалось подготовить продажу."}, {"role": "user", "content": RETRY}]))
    single.assert_awaited_once_with(agent.settings, agent.local_tools.order_store, command)
    assert answer == single.return_value and agent.last_rebalance is None


@pytest.mark.parametrize("endpoint", ["/v1/chat", "/v1/chat/stream"])
def test_mobile_retry_resumes_sale_from_server_chat_history(client, monkeypatch, tmp_path, endpoint):
    import json

    headers = _login(client)
    ctx = mobile_api.ctx(headers["Authorization"])
    ctx.store.assign_sandbox_account(ctx.user.user_id, "test-account")
    ctx.store.set_sandbox_account(ctx.user.user_id, "test-account")
    agent = make_agent(tmp_path, mobile_api.ctx(headers["Authorization"]).settings)
    account = setup(agent, monkeypatch)
    attempts = []
    async def bid(settings, instrument_id, side):
        attempts.append(instrument_id)
        if len(attempts) == 1:
            raise TimeoutError()
        return Decimal("97.85")
    monkeypatch.setattr("bond_agent.sale_plan.limit_price_for", bid)
    def send(text):
        response = client.post(endpoint, headers=headers, json={"messages": [{"role": "user", "content": text}]})
        assert response.status_code == 200
        if endpoint.endswith("/stream"):
            items = (json.loads(line[6:]) for line in response.text.splitlines() if line.startswith("data: "))
            return next(item["result"] for item in items if item["type"] == "done")
        return response.json()

    first = send(SALE)
    assert first["rebalance"] is None and account.holdings[0].name in first["reply"]
    second = send(RETRY)
    assert second["order"] is None and second["basket"] is None
    assert second["rebalance"]["event"]["status"] == "new"
    assert len(second["rebalance"]["event"]["actions"]) == 2

import asyncio
import json
from decimal import Decimal

import pytest
import mobile_api
from bond_agent import purchase
from bond_agent.basket import Basket, BasketLeg, BasketStore, prepare_execution
from bond_agent.buy_flow import purchase_plan
from test_mobile_api import client, _login


@pytest.mark.parametrize('text', ['Купи две облигации новотранс на 978 руб', 'Купи 2 облигации новотранс на 978 руб'])
def test_named_quantity_and_budget_are_independent(text):
    assert purchase.name_query(text) == 'новотранс'
    assert purchase._pieces(text) == 2
    assert purchase._amount(text) == (Decimal(978), None)
    assert purchase_plan([{'role':'user', 'content':text}]) is None


@pytest.mark.parametrize('text', ['купи 1 офз', 'Купи одну облигацию ОФЗ', '1 самую дешевую'])
def test_quantity_without_issue_asks_issue_instead_of_budget_or_mangled_name(text):
    plan = purchase_plan([{'role':'user', 'content':text}])
    assert plan and 'какой выпуск' in plan.question and 'на какую сумму' not in plan.question
    plan = purchase_plan([{'role':'user', 'content':text}, {'role':'assistant', 'content':plan.question},
                          {'role':'user', 'content':'ОФЗ 26241'}])
    assert plan.question is None and plan.text == 'Купи 1 штук ОФЗ 26241'


def test_relative_limit_asks_price_and_accepts_explicit_units_without_budget_question():
    text = 'купи по лимиту чуть выше рынка'
    question = purchase_plan([{'role':'user','content':text}]).question
    assert 'максимальную цену' in question and 'на какую сумму' not in question
    plan = purchase_plan([{'role':'user','content':text}, {'role':'assistant','content':question},
                          {'role':'user','content':'49,1%'}])
    assert plan.question is None and 'лимитная цена 49,1%' in plan.text


@pytest.mark.parametrize('budget,quantity,units,lot', [(978, 1, 'две облигации', 1),
    (1000, 2, 'две облигации', 1), (20000, 2, 'две облигации', 1), (20000, 20, '2 лота', 10)])
def test_quantity_never_spends_whole_budget_or_exceeds_explicit_budget(monkeypatch, budget, quantity, units, lot):
    row = {'ticker':'TEST', 'classCode':'TQCB', 'name':'ХК Новотранс 001Р-03', 'lot':lot,
           'nominal':{'value':'1000'}, 'aciValue':{'value':'0'}}
    async def find(*args): return [row]
    async def resolve(*args): return row
    async def closed(*args): return set()
    async def cash(*args): return Decimal(100000)
    monkeypatch.setattr(purchase, '_find_bonds', find)
    monkeypatch.setattr(purchase, '_resolve', resolve)
    monkeypatch.setattr(purchase, 'closed_for_trading', closed)
    monkeypatch.setattr(purchase, 'free_rubles', cash)
    class Gateway:
        async def call(self, name, args):
            assert name == 'invest_get_market_values'
            return json.dumps({'instruments':[{'ticker':'TEST','classCode':'TQCB','values':[
                {'type':'INSTRUMENT_VALUE_LAST_PRICE','value':{'value':'48.92'}}]}]})
    reply, basket = asyncio.run(purchase.build_purchase(gateway=Gateway(), account_id='qa',
        text=f'Купи {units} новотранс на {budget} руб', table=None, qualified=False, event_sink=None))
    assert basket.legs[0].quantity == quantity
    assert basket.total_rub <= budget
    if quantity < 2: assert 'Подготовлено меньше' in reply


def basket():
    return Basket(account_id='real-qa', title='Покупка', budget_rub=1000, cash_rub=1119,
                  total_rub=978.4, cash_left_rub=140.6,
                  legs=[BasketLeg(instrument_id='TEST_TQCB', name='Новотранс', quantity=2, lots=2,
                                  price_pct=48.92, amount_rub=978.4)])


@pytest.mark.parametrize('legacy', [False, True])
def test_production_basket_submits_the_shown_market_order_once_and_never_replays(client, monkeypatch, legacy):
    monkeypatch.setenv('ALLOW_PRODUCTION_MCP','true')
    monkeypatch.setenv('PRODUCTION_T_INVEST_TOKEN','prod-test')
    monkeypatch.setenv('PRODUCTION_OWNER_USERNAME','demo_user')
    mobile_api.base_settings.cache_clear()
    headers = _login(client)
    assert client.put('/v1/trading-mode',headers=headers,json={'mode':'production'}).status_code == 200
    c = mobile_api.ctx(headers['Authorization'])
    c.store.assign_production_account(c.user.user_id,'real-qa')
    c.store.set_production_account(c.user.user_id,'real-qa')
    c = mobile_api.ctx(headers['Authorization'])
    b = basket()
    prepare_execution(b, sandbox=False)
    assert b.order_type == 'ORDER_TYPE_MARKET'
    if legacy: b.order_type = None
    BasketStore(c.settings.basket_path).save(b)
    sent=[]
    async def submit(settings, order):
        sent.append(order)
        assert not settings.is_sandbox and order.order_type == 'ORDER_TYPE_MARKET' and order.price is None
        assert order.quantity == 2 and order.status == 'submitting'
        return {'orderId':'synthetic-order'}
    monkeypatch.setattr(mobile_api,'submit_confirmed_order',submit)
    path='/v1/basket/confirm'
    payload={'request_id':b.request_id,'confirm':True}
    assert client.post(path, headers=headers,json={**payload,'confirm':False}).status_code == 400
    response=client.post(path,headers=headers,json=payload)
    assert response.status_code == (409 if legacy else 200),response.text
    if legacy:
        assert not sent
    else:
        assert response.json()['basket']['status'] == 'submitted' and len(sent)==1
        assert client.post(path,headers=headers,json=payload).status_code==409
        assert len(sent)==1


@pytest.mark.parametrize('quantity', ['-2', '0', '1.5'])
def test_invalid_quantity_cannot_become_budget_purchase(quantity):
    reply, b = asyncio.run(purchase.build_purchase(gateway=object(), account_id='qa',
        text=f'Купи {quantity} облигации Новотранс на 1000 руб', table=None, qualified=False, event_sink=None))
    assert b is None and 'целое положительное количество' in reply


@pytest.mark.parametrize('price,unit', [('80','PRICE_TYPE_CURRENCY'),('77.6','PRICE_TYPE_POINT')])
def test_model_cannot_replace_customer_limit_or_unit(price, unit):
    from bond_agent.limit_purchase import validate_customer_limit
    with pytest.raises(ValueError):
        validate_customer_limit('Купи по лимиту чуть выше рынка лимитная цена 80%',
                                {'order_type':'ORDER_TYPE_LIMIT','price':price,'price_type':unit})


def test_limit_followup_prepares_exact_price_and_units_without_model(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from bond_agent import limit_purchase
    from bond_agent.orders import OrderProposalStore
    b=basket()
    b.environment='sandbox'
    async def estimate(settings, order):
        assert order.price == Decimal(80) and order.price_type=='PRICE_TYPE_POINT'
        return {'orderPrice':{'totalOrderAmount':{'units':'900','nano':0}}}
    monkeypatch.setattr(limit_purchase,'estimate_order',estimate)
    store=OrderProposalStore(tmp_path/'order.json')
    settings=SimpleNamespace(basket_path=tmp_path/'basket.json',order_audit_path=tmp_path/'audit.jsonl')
    reply=asyncio.run(limit_purchase.prepare_from_basket(settings,store,b,
                      'купи по лимиту чуть выше рынка лимитная цена 80%', confirmed_scope=True))
    assert '80% номинала' in reply
    assert store.get().price==80 and store.get().price_type=='PRICE_TYPE_POINT'
    assert store.get().quantity==2 and store.get().status=='pending'
    assert BasketStore(settings.basket_path).get().status=='cancelled'


def test_limit_followup_cannot_borrow_stale_purchase_from_another_discussion(tmp_path):
    from bond_agent.limit_purchase import prepare_from_basket
    from bond_agent.orders import OrderProposalStore
    store=OrderProposalStore(tmp_path/'order.json')
    reply=asyncio.run(prepare_from_basket(None,store,basket(),'Купи по лимиту лимитная цена 80%'))
    assert 'Уточните выпуск' in reply and store.get() is None


def test_agent_binds_question_to_current_issue_and_preserves_limit_in_next_turn(tmp_path, monkeypatch):
    from test_trade_intent_routes import make_agent
    from bond_agent import limit_purchase
    agent=make_agent(tmp_path)
    b=basket(); b.account_id=agent.settings.sandbox_account_id
    BasketStore(agent.settings.basket_path).save(b)
    history=[{'role':'assistant','content':'Готово к покупке: Новотранс — 2 шт.'},
             {'role':'user','content':'купи по лимиту чуть выше рынка'}]
    question=asyncio.run(agent.respond(history))
    assert 'Новотранс — 2 шт' in question and 'максимальную цену' in question
    calls=[]
    async def estimate(settings, order):
        calls.append(order)
        if len(calls)==1: raise TimeoutError('synthetic read timeout')
        return {'orderPrice':{'totalOrderAmount':{'units':'900','nano':0}}}
    monkeypatch.setattr(limit_purchase,'estimate_order',estimate)
    reply=asyncio.run(agent.respond(history+[{'role':'assistant','content':question}, {'role':'user','content':'80%'}]))
    assert '80% номинала' in reply and len(calls)==2
    order=agent.local_tools.order_store.get()
    assert order.price==80 and order.price_type=='PRICE_TYPE_POINT' and order.quantity==2

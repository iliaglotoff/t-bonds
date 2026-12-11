"""Guided editor uses verified read-only quotes, never fabricated defaults or writes."""
import asyncio
from copy import deepcopy

import pytest

import mobile_api
from bond_agent import order_form as editor
from bond_agent.config import Settings
from test_mobile_api import client, _login

BOND = {'ticker': 'SU26241RMFS8', 'classCode': 'TQOB', 'name': 'ОФЗ 26241', 'isin': 'RU000A105FZ9',
        'apiTradeAvailableFlag': True, 'currency': 'rub', 'lot': 10,
        'nominal': {'units': '1000'}, 'aciValue': {'units': '12', 'nano': 500000000},
        'minPriceIncrement': {'units': '0', 'nano': 10000000}}


def fake_read(calls, *, empty_book=False, unavailable_limits=False, bond=None):
    async def read(settings, service, method, payload):
        calls.append((service, method, payload))
        if method == 'FindInstrument':
            return {'instruments': [{**BOND, 'classCode': 'OTHER'}, BOND, {**BOND, 'ticker':'BAD', 'apiTradeAvailableFlag':False},
                                     {**BOND, 'ticker':'SHARE', 'instrumentType':'share'}]}
        if method == 'BondBy': return {'instrument': deepcopy(bond or BOND)}
        if method == 'GetOrderBook':
            return {} if empty_book else {'asks':[{'price': {'units':'82', 'nano':150000000}}],
                                         'bids':[{'price': {'units':'81', 'nano':700000000}}], 'orderbookTs':'2026-11-19T12:00:00Z'}
        if method == 'GetMaxLots':
            if unavailable_limits: raise TimeoutError('no limits')
            return {'buyLimits':{'buyMaxLots':'35'}, 'sellLimits':{'sellMaxLots':'2'}}
        pytest.fail(f'Unexpected operation {method}')
    return read


def test_search_deduplicates_board_and_only_returns_tradable_bonds(monkeypatch):
    calls=[]; monkeypatch.setattr(editor,'read',fake_read(calls))
    rows=asyncio.run(editor.search(Settings(openrouter_api_key="test", t_invest_token="test", _env_file=None), 'ОФЗ'))
    assert rows == [{'id':'SU26241RMFS8_TQOB','name':'ОФЗ 26241','isin':'RU000A105FZ9'}]
    assert calls[0][2]['instrumentKind']=='INSTRUMENT_TYPE_BOND'


@pytest.mark.parametrize('direction,price,available', [('ORDER_DIRECTION_BUY','82.15',35),('ORDER_DIRECTION_SELL','81.7',2)])
def test_side_quotes_and_available_lots_are_not_confused(monkeypatch,direction,price,available):
    calls=[]; monkeypatch.setattr(editor,'read',fake_read(calls))
    value=asyncio.run(editor.form(Settings(openrouter_api_key='test', t_invest_token='test', sandbox_account_id='owned', _env_file=None),'SU26241RMFS8_TQOB',direction))
    assert value['suggested_price']==price
    assert value['available_lots']==available
    assert value['lot_size']==10 and value['nominal_rub']==1000 and value['accrued_rub']==12.5
    assert value['account_id']=='owned' and value['price_step']=='0.01'
    assert {method for _,method,_ in calls}=={'BondBy','GetOrderBook','GetMaxLots'}


def test_no_quote_or_limits_remain_unknown_not_fake_100_or_zero(monkeypatch):
    monkeypatch.setattr(editor,'read',fake_read([],empty_book=True,unavailable_limits=True))
    value=asyncio.run(editor.form(Settings(openrouter_api_key="test", t_invest_token="test", _env_file=None),'SU26241RMFS8_TQOB','ORDER_DIRECTION_BUY'))
    assert value['suggested_price'] is None and value['available_lots'] is None
    assert 'нет цены' in value['note']


@pytest.mark.parametrize('changes',[{'currency':'usd'},{'lot':0},{'ticker':'OTHER'},{'apiTradeAvailableFlag':False}])
def test_invalid_provider_metadata_cannot_prepare_form(monkeypatch,changes):
    monkeypatch.setattr(editor,'read',fake_read([],bond={**BOND,**changes}))
    with pytest.raises(ValueError): asyncio.run(editor.form(Settings(openrouter_api_key="test", t_invest_token="test", _env_file=None),'SU26241RMFS8_TQOB','ORDER_DIRECTION_BUY'))


def test_routes_require_session_selected_and_owned_account(client, monkeypatch):
    calls=[]; monkeypatch.setattr(editor,'read',fake_read(calls))
    assert client.get('/v1/order/instruments?query=ОФЗ').status_code==401
    h=_login(client)
    assert client.get('/v1/order/instruments?query=ОФЗ',headers=h).status_code==409
    c=mobile_api.ctx(h['Authorization'])
    # A stale selection can outlive ownership. Exercise the persisted preference
    # through the normal request context rather than stubbing a particular getter.
    with c.store._connect() as db:
        db.execute("INSERT INTO user_preferences(user_id, sandbox_account_id, updated_at) VALUES (?, ?, 0) "
                   "ON CONFLICT(user_id) DO UPDATE SET sandbox_account_id=excluded.sandbox_account_id",
                   (c.user.user_id, "foreign"))
    assert client.get('/v1/order/instruments?query=ОФЗ',headers=h).status_code==403
    assert not calls
    c.store.assign_sandbox_account(c.user.user_id,'owned')
    c.store.set_sandbox_account(c.user.user_id,'owned')
    assert client.get('/v1/order/instruments?query=ОФЗ',headers=h).status_code==200
    response=client.get('/v1/order/form?instrument_id=SU26241RMFS8_TQOB&direction=ORDER_DIRECTION_SELL',headers=h)
    assert response.status_code==200 and response.json()['available_lots']==2
    assert client.get('/v1/order/form?instrument_id=invalid',headers=h).status_code==422
    assert client.get('/v1/order/form?instrument_id=SU26241RMFS8_TQOB&direction=bad',headers=h).status_code==422
    assert mobile_api._orders(mobile_api.ctx(h['Authorization'])).get() is None

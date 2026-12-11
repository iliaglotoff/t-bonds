import asyncio
import json
from decimal import Decimal

import pytest
import httpx

import mobile_api
from bond_agent import order_identity as identity, trading, sale
from bond_agent.config import Settings
from bond_agent.monitor import Account, Holding
from bond_agent.orders import SandboxBuyOrder
from test_mobile_api import client, _login, _pending_order


@pytest.fixture
def setup(monkeypatch):
    settings = Settings(_env_file=None, openrouter_api_key="test", t_invest_token="test", sandbox_account_id="owned")
    holding = Holding(uid="actual-uid", instrument_id="RU000REAL_TQCB", name="ХК Новотранс 001Р-03",
                      quantity=2, unit=Decimal("490.5"), nominal=Decimal(500))
    async def account(s, account_id):
        assert s is settings and account_id == "owned"
        return Account(account_id="owned", cash=Decimal(1000), holdings=[holding])
    monkeypatch.setattr(identity, "read_account", account)
    order = SandboxBuyOrder(account_id="owned", instrument_id="HKNOVOTRANS001P03_TQOB",
        instrument_name="ХК Новотранс 001P-03", quantity=2, direction="ORDER_DIRECTION_SELL",
        order_type="ORDER_TYPE_LIMIT", price="97.84", price_type="PRICE_TYPE_POINT", rationale="test")
    return settings, order, holding


def test_model_guessed_identifier_is_resolved_only_before_new_proposal(setup):
    settings, order, _ = setup
    resolved = asyncio.run(identity.verify_order(settings, order, allow_name_lookup=True))
    assert resolved.order.instrument_id == "RU000REAL_TQCB"
    assert resolved.order.instrument_name == "ХК Новотранс 001Р-03"
    assert resolved.provider_id == "actual-uid"
    assert order.instrument_id == "HKNOVOTRANS001P03_TQOB"  # caller must explicitly persist a new proposal
    with pytest.raises(identity.OrderIdentityError, match="Пересоздайте"):
        asyncio.run(identity.verify_order(settings, order))


def test_verified_identifier_with_another_issue_name_is_rejected(setup):
    settings, order, _ = setup
    other = order.model_copy(update={"instrument_id": "RU000REAL_TQCB", "instrument_name": "ХК Новотранс 001Р-06"})
    with pytest.raises(identity.OrderIdentityError, match="не совпадают"):
        asyncio.run(identity.verify_order(settings, other, allow_name_lookup=True))


def test_valid_figi_remains_accepted_for_a_sale(setup, monkeypatch):
    settings, order, _ = setup
    async def read(settings, service, method, args):
        assert args == {"idType": "INSTRUMENT_ID_TYPE_FIGI", "id": "BBGREALFIGI1"}
        return {"instrument": {"ticker": "RU000REAL", "classCode": "TQCB", "uid": "actual-uid"}}
    monkeypatch.setattr(identity, "read", read)
    verified = asyncio.run(identity.verify_order(settings, order.model_copy(update={"instrument_id": "BBGREALFIGI1"})))
    assert verified.provider_id == "actual-uid" and verified.order.instrument_id == "RU000REAL_TQCB"


def test_unknown_model_identifier_can_use_exact_current_holding_after_lookup_404(setup, monkeypatch):
    settings, order, holding = setup
    order = order.model_copy(update={"instrument_id": "26252", "instrument_name": "ОФЗ 26252"})
    holding.name = "ОФЗ 26252"
    holding.instrument_id = "SU26252RMFS5_TQOB"

    async def not_found(settings, service, method, args):
        assert args == {"idType": "INSTRUMENT_ID_TYPE_FIGI", "id": "26252"}
        httpx.Response(404, request=httpx.Request("POST", "https://fixture.invalid/BondBy")).raise_for_status()

    monkeypatch.setattr(identity, "read", not_found)
    verified = asyncio.run(identity.verify_order(settings, order, allow_name_lookup=True))
    assert verified.order.instrument_id == holding.instrument_id
    with pytest.raises(identity.OrderIdentityError):
        asyncio.run(identity.verify_order(settings, order))


def test_known_identifier_resolving_to_other_issue_is_not_replaced_with_name_match(setup, monkeypatch):
    settings, order, _ = setup
    order = order.model_copy(update={"instrument_id": "BBGOTHERFIGI1"})

    async def other(*args):
        return {"instrument": {"uid": "other-bond", "ticker": "OTHER", "classCode": "TQOB"}}

    monkeypatch.setattr(identity, "read", other)
    with pytest.raises(identity.OrderIdentityError):
        asyncio.run(identity.verify_order(settings, order, allow_name_lookup=True))


def test_wrong_account_and_excess_quantity_cannot_prepare_a_sale(setup):
    settings, order, _ = setup
    with pytest.raises(PermissionError):
        asyncio.run(identity.verify_order(settings, order.model_copy(update={"account_id": "other"}), allow_name_lookup=True))
    with pytest.raises(ValueError, match="Доступно к продаже 2"):
        asyncio.run(identity.verify_order(settings, order.model_copy(update={"quantity": 3}), allow_name_lookup=True))


@pytest.mark.parametrize("price_type,price,expected", [("PRICE_TYPE_POINT", "97.84", "489.20"),
                                                     ("PRICE_TYPE_CURRENCY", "981", "981")])
def test_estimate_uses_verified_uid_and_money_price_without_changing_order(setup, monkeypatch, price_type, price, expected):
    settings, order, _ = setup
    order = order.model_copy(update={"instrument_id": "RU000REAL_TQCB", "price_type": price_type, "price": Decimal(price)})
    calls = []
    class Gateway:
        def __init__(self, *args, **kwargs): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *args): pass
        async def call(self, name, args):
            calls.append((name, args))
            assert args["instrumentId"] == "actual-uid"
            assert args["price"] == {"value": expected}
            return json.dumps({"sellLimits": {"sellMaxLots": "2"}} if name == "invest_get_max_lots" else {"totalOrderAmount": {"value": "978.40"}})
    monkeypatch.setattr(trading, "TInvestMCPGateway", Gateway)
    result = asyncio.run(trading.estimate_order(settings, order))
    assert [c[0] for c in calls] == ["invest_get_max_lots", "invest_get_order_price"]
    assert trading.estimated_total_rub(result["orderPrice"]) == Decimal("978.40")
    assert order.price == Decimal(price) and order.price_type == price_type


def test_missing_nominal_and_blocked_lots_do_not_enable_confirmation(setup, monkeypatch):
    settings, order, holding = setup
    order = order.model_copy(update={"instrument_id": "RU000REAL_TQCB"})
    holding.nominal = None
    with pytest.raises(ValueError, match="номинал"):
        asyncio.run(trading.estimate_order(settings, order))
    holding.nominal = Decimal(500)
    class Gateway:
        def __init__(self, *args, **kwargs): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *args): pass
        async def call(self, name, args):
            assert name == "invest_get_max_lots"
            return '{"sellLimits":{"sellMaxLots":"0"}}'
    monkeypatch.setattr(trading, "TInvestMCPGateway", Gateway)
    with pytest.raises(ValueError, match="Доступно к продаже 0"):
        asyncio.run(trading.estimate_order(settings, order))


def test_estimate_endpoint_returns_friendly_error_without_changing_status_contract(client, monkeypatch):
    h = _login(client); order = _pending_order(client, h, monkeypatch, "ORDER_DIRECTION_SELL")
    async def estimate(*args):
        raise trading.TradeRejected("Проверка доступных лотов", "Instrument not found")
    monkeypatch.setattr(mobile_api, "estimate_order", estimate)
    response = client.post('/v1/order/estimate',headers=h,json={'request_id':order['request_id']})
    assert response.status_code == 502
    detail = response.json()['detail']
    assert 'Пересоздайте заявку' in detail
    assert 'TradeRejected' not in detail and 'Instrument not found' not in detail


def test_unknown_provider_exception_is_not_exposed_to_mobile(client, monkeypatch):
    h = _login(client); order = _pending_order(client, h, monkeypatch)
    async def estimate(*args):
        raise RuntimeError('internal URL and credentials test-secret')
    monkeypatch.setattr(mobile_api, "estimate_order", estimate)
    response = client.post('/v1/order/estimate',headers=h,json={'request_id':order['request_id']})
    assert response.status_code == 502
    assert response.json()['detail'].startswith('Не удалось проверить цену')
    assert 'test-secret' not in response.text and 'RuntimeError' not in response.text

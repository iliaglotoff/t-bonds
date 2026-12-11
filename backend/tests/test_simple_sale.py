import asyncio
import json
from decimal import Decimal

import pytest
import mobile_api

from bond_agent import sale
from bond_agent.config import Settings, PRODUCTION_MCP_URL
from bond_agent.orders import OrderProposalStore
from test_mobile_api import client, _login
from test_trade_intent_routes import make_agent


@pytest.fixture
def setup(tmp_path, monkeypatch):
    settings = Settings(_env_file=None, openrouter_api_key="test", t_invest_token="test", sandbox_account_id="qa")
    store = OrderProposalStore(tmp_path / "order.json", tmp_path / "audit.jsonl")
    positions = [{"instrumentType": "bond", "instrumentUid": "uid-26241", "quantity": {"units": "3", "nano": 0}}]
    card = {"name": "ОФЗ 26241", "ticker": "SU26241RMFS8", "classCode": "TQOB", "lot": 1}
    async def account(config, method, payload):
        assert config is settings and payload == {"accountId": "qa"}
        return {"positions": positions}
    async def bond(config, uid):
        assert uid == "uid-26241"
        return card
    monkeypatch.setattr(sale, "_account_read", account)
    monkeypatch.setattr(sale, "_bond", bond)
    return settings, store, positions, card


@pytest.mark.parametrize("text,pieces", [("Продай 1 штуку ОФЗ 26241", 1),
    ("Продай две облигации ОФЗ 26241 по рыночной цене", 2), ("Продайте все ОФЗ 26241", 3),
    ("Продай ОФЗ в портфеле", 3), ("Продай ОФЗ 26241", 3)])
def test_sale_uses_verified_holding_and_never_invents_a_price(setup, text, pieces):
    settings, store, _, _ = setup
    answer = asyncio.run(sale.prepare_simple_sale(settings, store, text))
    order = store.get()
    assert "Подготовлена продажа" in answer and "Подтвердить продажу" in answer
    assert order.instrument_id == "SU26241RMFS8_TQOB" and order.instrument_name == "ОФЗ 26241"
    assert order.quantity == pieces and order.direction == "ORDER_DIRECTION_SELL"
    assert order.order_type == "ORDER_TYPE_MARKET" and order.price is None and order.status == "pending"


@pytest.mark.parametrize("text", ["Продай 4 штуки ОФЗ 26241", "Продай 0 штук ОФЗ 26241",
    "Продай -2 штуки ОФЗ 26241", "Продай 1.5 штуки ОФЗ 26241", "Продай 1 штуку ОФЗ 2624",
    "Продай 1 штуку ОФЗ 26236"])
def test_sale_does_not_prepare_unavailable_or_invalid_quantity_or_issue(setup, text):
    settings, store, _, _ = setup
    assert asyncio.run(sale.prepare_simple_sale(settings, store, text))
    assert store.get() is None


def test_lot_size_is_respected_instead_of_rounding_quantity_up(setup):
    settings, store, positions, card = setup
    positions[0]["quantity"]["units"] = "30"; card["lot"] = 10
    assert "кратное" in asyncio.run(sale.prepare_simple_sale(settings, store, "Продай 3 штуки ОФЗ 26241"))
    assert store.get() is None
    asyncio.run(sale.prepare_simple_sale(settings, store, "Продай 2 лота ОФЗ 26241"))
    assert store.get().quantity == 2


def test_all_bonds_with_multiple_positions_requires_issue_choice(setup):
    settings, store, positions, _ = setup
    positions.append(dict(positions[0]))
    assert "Какой выпуск" in asyncio.run(sale.prepare_simple_sale(settings, store, "Продай все облигации"))
    assert store.get() is None


def test_multiple_ofz_without_issue_selection_ask_instead_of_drafting(setup, monkeypatch):
    settings, store, positions, card = setup
    positions.append({**positions[0], "instrumentUid": "uid-26252"})
    async def bond(config, uid):
        return card if uid == "uid-26241" else {**card, "name": "ОФЗ 26252", "ticker": "SU26252RMFS5"}
    monkeypatch.setattr(sale, "_bond", bond)
    reply = asyncio.run(sale.prepare_simple_sale(settings, store, "Продай ОФЗ в портфеле"))
    assert "Какой выпуск" in reply and "26241" in reply and "26252" in reply
    assert store.get() is None


@pytest.mark.parametrize("text", ["Стоит ли продать ОФЗ?", "Продай 1 штуку ОФЗ 26241 лимитной заявкой",
                                 "Продай ОФЗ 26241, затем купи другую бумагу", "Продай ОФЗ 26241, если цена вырастет"])
def test_advice_and_explicit_limit_or_conditional_requests_keep_the_general_flow(setup, text):
    settings, store, _, _ = setup
    assert asyncio.run(sale.prepare_simple_sale(settings, store, text)) is None
    assert store.get() is None


def test_production_sale_is_a_market_order_like_the_sandbox(setup):
    settings, store, _, _ = setup
    settings.t_invest_mcp_url = PRODUCTION_MCP_URL
    for text in ("Продай 1 штуку ОФЗ 26241 по рыночной цене", "Продай 1 штуку ОФЗ 26241"):
        answer = asyncio.run(sale.prepare_simple_sale(settings, store, text))
        order = store.get()
        assert "Подготовлена продажа" in answer
        assert order.order_type == "ORDER_TYPE_MARKET" and order.price is None and order.environment == "production"


def test_rebuilt_limit_sale_uses_holding_identity_and_new_bid(setup, monkeypatch):
    settings, store, _, card = setup
    card.update(name="ХК Новотранс 001Р-03", ticker="RU000REAL", classCode="TQCB")
    class Gateway:
        def __init__(self, *args): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *args): pass
        async def call(self, name, args):
            assert args["instrumentId"] == "RU000REAL_TQCB"
            return '{"bids":[{"price":{"value":"97.84"}}]}'
    monkeypatch.setattr(sale, "TInvestMCPGateway", Gateway)
    result = asyncio.run(sale.prepare_simple_sale(settings, store,
        "Продай 2 лотов ХК Новотранс 001P-03 лимитной заявкой по текущей цене спроса"))
    assert 'Подтвердить продажу' in result
    order = store.get()
    assert order.instrument_id == "RU000REAL_TQCB" and order.quantity == 2
    assert order.price == Decimal("97.84") and order.price_type == "PRICE_TYPE_POINT"


@pytest.mark.parametrize("stream", [False, True])
@pytest.mark.parametrize("request_text", ["Продай 1 штуку ОФЗ 26241", "Продай офз в портфеле"])
def test_sale_answer_returns_matching_pending_card_over_http_and_sse(client, monkeypatch, tmp_path, stream, request_text):
    headers = _login(client)
    ctx = mobile_api.ctx(headers["Authorization"])
    ctx.store.assign_sandbox_account(ctx.user.user_id, "sale-qa")
    ctx.store.set_sandbox_account(ctx.user.user_id, "sale-qa")
    def agent(settings):
        value = make_agent(tmp_path, settings)
        def forbidden(*args, **kwargs):
            pytest.fail("Verified portfolio sale preparation must not use the model or submit an order")
        monkeypatch.setattr(value, "_completion_with_fallbacks", forbidden)
        return value
    monkeypatch.setattr(mobile_api, "BondAgent", agent)

    async def portfolio(settings, method, payload):
        return {"positions": [{"instrumentType": "bond", "instrumentUid": "ofz", "quantity": {"units": "1"}}]}

    async def bond(settings, uid):
        return {"name": "ОФЗ 26241", "ticker": "SU26241RMFS8", "classCode": "TQOB", "lot": 1}

    monkeypatch.setattr(sale, "_account_read", portfolio)
    monkeypatch.setattr(sale, "_bond", bond)
    def no_trade(*args, **kwargs):
        pytest.fail("Preparing a sale must not submit an order")
    monkeypatch.setattr(mobile_api, "submit_confirmed_order", no_trade)
    response = client.post("/v1/chat/stream" if stream else "/v1/chat", headers=headers,
                           json={"messages": [{"role": "user", "content": request_text}]})
    assert response.status_code == 200, response.text
    if stream:
        frames = [json.loads(line[6:]) for line in response.text.splitlines() if line.startswith("data: ")]
        result = next(f["result"] for f in frames if f["type"] == "done")
    else:
        result = response.json()
    assert "Подтвердить продажу" in result["reply"]
    order = result["order"]
    assert order["status"] == "pending" and order["direction"] == "ORDER_DIRECTION_SELL"
    assert order["instrument_name"] == "ОФЗ 26241" and order["quantity"] == 1
    assert order["order_type"] == "ORDER_TYPE_MARKET" and order["price"] is None
    # Preparing text must create the same proposal the mobile app can retrieve.
    assert client.get("/v1/order", headers=headers).json()["order"]["request_id"] == order["request_id"]

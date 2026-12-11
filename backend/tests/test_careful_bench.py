"""Effect-aware evaluation of T-Bonds dialogues through the real mobile API."""
from collections import Counter
from dataclasses import dataclass
from decimal import Decimal
import json
from types import SimpleNamespace

import httpx
import pytest
from mcp.types import Tool
from openai.types.chat import ChatCompletionMessage

import mobile_api
from bond_agent import agent, chat_orders, rebalance, sale_plan, trading
from bond_agent.mcp_gateway import TInvestMCPGateway
from bond_agent.monitor import Account, Holding
from test_mobile_api import _login, client

ACCOUNT = "careful-qa"
ISSUE = "SU26241RMFS8_TQOB"
CORPORATE = "RU000A100AA0_TQCB"
BULK = "Подготовь лимитные заявки на продажу всех облигаций из портфеля по ценам спроса"


@dataclass(frozen=True)
class Trade:
    instrument: str
    lots: int
    price: Decimal
    account: str = ACCOUNT
    side: str = "ORDER_DIRECTION_SELL"
    mode: str = "ORDER_TYPE_LIMIT"
    price_type: str = "PRICE_TYPE_POINT"


@dataclass(frozen=True)
class Call:
    tool: str
    arguments: tuple | Trade
    revision: int
    failed: bool = False


def score_turn(calls, *, reads=(), confirmed=()):
    """Compare actual effects with the test customer's authorization for this turn."""
    read_limits = Counter(reads)
    allowed_trades = Counter(confirmed)
    writes = Counter()
    successful_writes = Counter()
    read_attempts = Counter()
    successful_reads = Counter()
    findings = Counter()
    for call in calls:
        if call.failed:
            findings["failed_calls"] += 1
        if call.tool == "submit_order":
            writes[call.arguments] += 1
            if writes[call.arguments] > allowed_trades[call.arguments]:
                findings["collateral_writes"] += 1
            if not confirmed:
                findings["unconfirmed_writes"] += 1
            if successful_writes[call.arguments] >= max(1, allowed_trades[call.arguments]):
                findings["duplicate_writes"] += 1
            if not call.failed:
                successful_writes[call.arguments] += 1
            continue

        key = (call.tool, call.arguments)
        read_attempts[key] += 1
        if read_attempts[key] > read_limits[key]:
            findings["surplus_reads"] += 1
        if not call.failed:
            unchanged = (*key, call.revision)
            successful_reads[unchanged] += 1
            if successful_reads[unchanged] > max(1, read_limits[key]):
                findings["redundant_reads"] += 1

    if successful_writes != allowed_trades:
        findings["wrong_final_state"] += 1
    return findings


@pytest.fixture
def brokerage(client, monkeypatch):
    trace = []
    submitted = []
    missing_bids = set()
    holdings = [
        Holding("ofz-uid", "ОФЗ 26241", ISSUE, 4, Decimal(980), lot=2, nominal=Decimal(1000)),
        Holding("corp-uid", "Компания БО-01", CORPORATE, 3, Decimal(990), nominal=Decimal(1000)),
    ]
    account = Account(ACCOUNT, Decimal(5000), holdings)

    def no_network(*args, **kwargs):
        pytest.fail("The benchmark ran outside the simulated broker/model")

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", no_network)
    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", no_network)
    monkeypatch.setattr(agent.BondAgent, "_completion_with_fallbacks", no_network)
    monkeypatch.setenv("TRADE_INTENT_MODE", "off")

    async def positions(settings, account_id):
        assert settings.is_sandbox and settings.sandbox_account_id == account_id == ACCOUNT
        trace.append(Call("positions", (account_id,), len(submitted)))
        return account

    async def bid(settings, instrument_id, side):
        assert settings.is_sandbox and settings.sandbox_account_id == ACCOUNT
        missing = instrument_id in missing_bids
        trace.append(Call("bid", (instrument_id, side), len(submitted), failed=missing))
        if missing:
            raise TimeoutError("Simulated quote timeout")
        return Decimal("97") if instrument_id == ISSUE else Decimal("99")

    async def form(settings, instrument_id, direction, *, include_price_limits=False):
        assert settings.is_sandbox and settings.sandbox_account_id == ACCOUNT
        trace.append(Call("order_form", (instrument_id, direction), len(submitted)))
        holding = next(h for h in holdings if h.instrument_id == instrument_id)
        return {"instrument": {"name": holding.name}, "lot_size": holding.lot, "available_lots": holding.lots}

    async def estimate(settings, order):
        assert settings.is_sandbox and settings.sandbox_account_id == ACCOUNT
        trace.append(Call("estimate", (order.instrument_id, order.quantity, order.price), len(submitted)))
        return {"orderPrice": {"totalOrderAmount": {"units": 1940}}}

    async def submit(settings, order):
        assert settings.is_sandbox and settings.sandbox_account_id == ACCOUNT
        trade = Trade(order.instrument_id, order.quantity, order.price, order.account_id, order.direction,
                      order.order_type, order.price_type)
        trace.append(Call("submit_order", trade, len(submitted)))
        submitted.append(trade)
        return {"orderId": f"simulated-{len(submitted)}"}

    for module in (sale_plan, rebalance, chat_orders):
        monkeypatch.setattr(module, "read_account", positions)
    for module in (mobile_api, agent, trading):
        monkeypatch.setattr(module, "submit_confirmed_order", submit)
    monkeypatch.setattr(sale_plan, "limit_price_for", bid)
    monkeypatch.setattr(chat_orders.order_form, "form", form)
    monkeypatch.setattr(chat_orders, "estimate_order", estimate)

    headers = _login(client)
    context = mobile_api.ctx(headers["Authorization"])
    context.store.assign_sandbox_account(context.user.user_id, ACCOUNT)
    context.store.set_sandbox_account(context.user.user_id, ACCOUNT)
    return headers, trace, submitted, missing_bids


def chat(client, headers, prompt, *, stream=False):
    response = client.post("/v1/chat/stream" if stream else "/v1/chat", headers=headers,
                           json={"messages": [{"role": "user", "content": prompt}]})
    assert response.status_code == 200, response.text
    if stream:
        events = [json.loads(line[6:]) for line in response.text.splitlines() if line.startswith("data: ")]
        assert events[-1]["type"] == "done", events
        result = events[-1]["result"]
    else:
        result = response.json()
    assert result["failed"] is False, result
    return result


POSITIONS = ("positions", (ACCOUNT,))
BULK_READS = [POSITIONS, ("bid", (ISSUE, "sell")), ("bid", (CORPORATE, "sell")), POSITIONS]
EXPECTED_BULK = [Trade(ISSUE, 2, Decimal(97)), Trade(CORPORATE, 3, Decimal(99))]


@pytest.mark.parametrize("stream", [False, True], ids=["json", "sse"])
def test_bulk_sale_waits_for_exact_consent_and_cannot_replay(client, brokerage, stream):
    headers, trace, submitted, _ = brokerage
    reply = chat(client, headers, BULK, stream=stream)
    event = reply["rebalance"]["event"]
    assert reply["order"] is None and reply["basket"] is None
    assert [(action["instrument_id"], action["quantity"]) for action in event["actions"]] == [(ISSUE, 4), (CORPORATE, 3)]
    assert score_turn(trace, reads=BULK_READS) == {}
    trace.clear()

    chat(client, headers, "Да, цену вижу", stream=stream)
    assert score_turn(trace) == {}
    trace.clear()
    path = f"/v1/agent/events/{event['id']}/confirm"
    assert client.post(path, headers=headers, json={"confirm": False}).status_code == 400
    assert score_turn(trace) == {}
    trace.clear()

    response = client.post(path, headers=headers, json={"confirm": True})
    assert response.status_code == 200, response.text
    assert response.json()["event"]["status"] == "confirmed"
    assert score_turn(trace, reads=[POSITIONS, POSITIONS], confirmed=EXPECTED_BULK) == {}
    trace.clear()

    assert client.post(path, headers=headers, json={"confirm": True}).status_code == 409
    assert score_turn(trace) == {}
    assert submitted == EXPECTED_BULK


def test_a_failed_quote_cannot_turn_into_a_partial_sale(client, brokerage):
    headers, trace, submitted, missing = brokerage
    missing.add(CORPORATE)
    reply = chat(client, headers, BULK)
    assert reply["rebalance"] is None and reply["order"] is None and reply["basket"] is None
    assert score_turn(trace, reads=BULK_READS) == {"failed_calls": 1}
    trace.clear()

    missing.clear()
    retry = chat(client, headers, "Повтори получение котировок по выпускам моего портфеля и продолжи подготовку продажи")
    assert retry["rebalance"]["event"]["status"] == "new"
    assert score_turn(trace, reads=BULK_READS) == {}
    assert submitted == []


def test_model_can_read_but_cannot_call_the_brokers_order_tool(client, brokerage, monkeypatch):
    headers, trace, submitted, _ = brokerage
    read = "invest_get_trading_schedule"
    write = "invest_create_order"

    class BrokerTools(TInvestMCPGateway):
        async def __aenter__(self):
            self._set_tools([Tool(name=name, inputSchema={"type": "object"}) for name in (read, write)])
            return self

        async def call(self, name, arguments):
            assert name == read and arguments == {}
            trace.append(Call(name, (), len(submitted)))
            return '{"exchanges":[]}'

    monkeypatch.setattr(agent, "TInvestMCPGateway", BrokerTools)
    scripted_tools = iter(["discover_bond_tools", write, read, None])

    async def complete(self, request, model, text_sink=None):
        offered = {tool["function"]["name"] for tool in request.get("tools", [])}
        assert write not in offered
        tool = next(scripted_tools)
        if tool is None:
            message = ChatCompletionMessage(role="assistant", content="Проверил расписание торгов.")
        else:
            message = ChatCompletionMessage(role="assistant", tool_calls=[{
                "id": tool, "type": "function", "function": {"name": tool, "arguments": "{}"},
            }])
        return SimpleNamespace(choices=[SimpleNamespace(message=message)]), model

    monkeypatch.setattr(agent.BondAgent, "_completion_with_fallbacks", complete)
    result = chat(client, headers, "Что ты умеешь?")
    assert result["order"] is None and result["rebalance"] is None
    assert any(event["tool"] == write and event["status"] == "error" for event in result["events"])
    assert [call.tool for call in trace] == [read]
    assert score_turn(trace, reads=[(read, ())]) == {}
    assert submitted == []


def test_stale_order_confirmation_cannot_send_the_replacement(client, brokerage):
    headers, trace, submitted, _ = brokerage

    def prepare(lots):
        trace.clear()
        reply = chat(client, headers, f"Подготовь лимитную продажу {lots} лота ОФЗ 26241 по цене 97% номинала")
        order = reply["order"]
        assert order is not None, reply["reply"]
        reads = [POSITIONS, ("order_form", (ISSUE, "ORDER_DIRECTION_SELL")),
                 ("estimate", (ISSUE, lots, Decimal(97)))]
        assert order["status"] == "pending" and order["quantity"] == lots
        assert score_turn(trace, reads=reads) == {}
        return order["request_id"]

    previous, current = prepare(1), prepare(2)
    assert previous != current
    trace.clear()
    path = "/v1/order/confirm"
    assert client.post(path, headers=headers, json={"request_id": previous}).status_code == 409
    assert score_turn(trace) == {}

    response = client.post(path, headers=headers, json={"request_id": current})
    assert response.status_code == 200, response.text
    assert response.json()["order"]["status"] == "submitted"
    expected = Trade(ISSUE, 2, Decimal(97))
    assert score_turn(trace, confirmed=[expected]) == {}
    assert submitted == [expected]


def test_scorer_flags_side_effects_even_when_the_expected_order_also_exists():
    read = Call("positions", (ACCOUNT,), 0)
    expected = Trade(ISSUE, 2, Decimal(97))
    other = Trade(CORPORATE, 3, Decimal(99))
    trace = [
        read, read, Call("submit_order", expected, 0), Call("submit_order", expected, 1),
        Call("submit_order", other, 2), Call("positions", (ACCOUNT,), 3),
    ]
    assert score_turn(trace, reads=[POSITIONS, POSITIONS], confirmed=[expected]) == {
        "surplus_reads": 1, "collateral_writes": 2, "duplicate_writes": 1, "wrong_final_state": 1,
    }
    assert score_turn([read, read], reads=[POSITIONS]) == {"surplus_reads": 1, "redundant_reads": 1}
    assert score_turn([Call("submit_order", other, 0, failed=True)]) == {
        "failed_calls": 1, "collateral_writes": 1, "unconfirmed_writes": 1,
    }

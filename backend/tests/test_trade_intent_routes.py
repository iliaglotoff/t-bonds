import asyncio
import json
from types import SimpleNamespace

import pytest
from openai.types.chat import ChatCompletionMessage

from bond_agent.agent import BondAgent
from bond_agent.basket import Basket, BasketLeg, BasketStore
from bond_agent.buy_flow import purchase_plan
from bond_agent.config import Settings
from bond_agent.declaration import DeclarationStore, InvestmentDeclaration
from bond_agent.local_tools import LocalTools
from bond_agent.orders import OrderProposalStore
from bond_agent.purchase import is_purchase_request, is_purchase_status_question
from bond_agent.security import is_bond_discovery_request, is_order_preparation_request, is_order_status_request
from bond_agent.table_artifacts import TableArtifactStore

SALE = ("Подготовь лимитную заявку на продажу 2 облигаций Тест 001 по текущим ценам спроса. "
        "Перед отправкой покажи параметры каждой заявки")


def make_agent(tmp_path, settings=None):
    settings = settings or Settings(_env_file=None, openrouter_api_key="test", t_invest_token="test",
        sandbox_account_id="test-account", declaration_path=tmp_path / "declaration.json",
        order_proposal_path=tmp_path / "order.json", order_audit_path=tmp_path / "audit.jsonl",
        table_artifacts_dir=tmp_path / "tables", basket_path=tmp_path / "basket.json",
        monitor_path=tmp_path / "monitor.json",
        openrouter_web_tools_enabled=False, openrouter_datetime_tool_enabled=False)
    agent = object.__new__(BondAgent)
    agent.settings = settings
    agent.local_tools = LocalTools(DeclarationStore(settings.declaration_path),
        OrderProposalStore(settings.order_proposal_path, settings.order_audit_path),
        TableArtifactStore(settings.table_artifacts_dir), settings.sandbox_account_id,
        "sandbox" if settings.is_sandbox else "production")
    agent.knowledge_tools = SimpleNamespace(names=set(), schemas_for=lambda names: [], remember_mcp_observation=lambda *args: None)
    agent.last_suggestion = agent.last_instruction = None
    return agent


@pytest.mark.parametrize("text", [
    "Что у меня в портфеле?",
    "Когда ближайшие купоны по моему портфелю?",
    "Сколько у меня свободных денег?",
    "Продай 1 лот ВымпелКом 001Р-06",
    "Подготовь лимитную продажу всех облигаций из портфеля по ценам спроса",
])
def test_missing_account_stops_personal_portfolio_questions_before_model(tmp_path, text):
    settings = make_agent(tmp_path).settings.model_copy(update={"sandbox_account_id": ""})
    agent = make_agent(tmp_path, settings)

    answer = asyncio.run(agent.respond([{"role": "user", "content": text}]))

    assert answer.startswith("Сначала выберите счёт")
    assert agent.reply_table is None


def saved_basket(agent, *, account=None, environment="sandbox", status="submitted"):
    basket = Basket(account_id=account or agent.settings.sandbox_account_id, environment=environment,
        title="Покупка", status=status, budget_rub=100000, cash_rub=100000,
        total_rub=99717, cash_left_rub=283,
        legs=[BasketLeg(instrument_id="TEST_TQOB", name="Тест 001", price_pct=99.5,
            quantity=100, lots=100, amount_rub=99717, status="submitted" if status == "submitted" else "pending")])
    return BasketStore(agent.settings.basket_path).save(basket)


@pytest.mark.parametrize("text", ["Покупка где?", "Где покупка?", "Что с покупкой?", "Покупка прошла?",
    "Почему покупка не прошла?", "Где купить облигации?", "Как купить ОФЗ?", "Я купил ОФЗ вчера",
    "Что такое покупка облигаций?", "Почему выгодна покупка ОФЗ?"])
def test_purchase_mentions_and_past_reports_do_not_start_a_purchase(text):
    assert not is_purchase_request(text)
    assert purchase_plan([{"role":"user", "content":text}]) is None


@pytest.mark.parametrize("text", ["Купи ОФЗ на 20000", "Купите 2 штуки ОФЗ 26241", "Купить ОФЗ на 20000",
    "Хочу купить облигации на 20000", "Покупай все 5", "Бери первую", "Возьми РЖД", "Докупи ОФЗ", "Прикупи ОФЗ"])
def test_explicit_purchases_still_route_to_purchase(text):
    assert is_purchase_request(text)


@pytest.mark.parametrize("prefix", ["Можешь", "Можете", "Хотел бы", "Хочу"])
def test_polite_purchase_is_not_an_issuer_name_or_consultation(prefix):
    text = prefix + " купить ОФЗ на 20000"
    assert is_purchase_request(text)
    plan = purchase_plan([{"role":"user", "content":text}], InvestmentDeclaration(confirmed=True))
    assert plan.criteria["budget_rub"] == "20000" and plan.criteria["kind"] == "ofz"


@pytest.mark.parametrize("text", ["Заявки прошли?", "Заявка отправлена?", "Что с заявкой на продажу?", "Где мой ордер?", "Покажи активные заявки"])
def test_existing_order_questions_still_request_live_status(text):
    assert is_order_status_request(text)
    assert not is_order_preparation_request(text)


@pytest.mark.parametrize("text", [SALE, "Подготовь покупку ОФЗ, перед отправкой покажи заявку",
    "Продай все, затем покажи статус заявки", "Продай ОФЗ после покупки, где она отображается?"])
def test_new_trade_instruction_is_not_a_receipt_or_discovery_question(text):
    assert is_order_preparation_request(text)
    assert not is_order_status_request(text)
    assert not is_purchase_status_question(text)
    assert not is_bond_discovery_request(text)


@pytest.mark.parametrize("text", ["Покупка где?", "Где покупка?", "Что с покупкой?", "Статус покупки", "Покупка прошла?"])
def test_purchase_follow_up_uses_saved_submission_without_claiming_execution(tmp_path, text):
    agent = make_agent(tmp_path)
    basket = saved_basket(agent)
    answer = asyncio.run(agent.respond([{"role":"assistant", "content":"Последняя покупка прошла."},
                                      {"role":"user", "content":text}]))
    assert "отправлено" in answer and "99 717" in answer
    assert "Исполнение проверьте" in answer
    assert "покупка прошла" not in answer.lower() and "на какую сумму" not in answer
    assert BasketStore(agent.settings.basket_path).get() == basket
    assert agent.local_tools.order_store.get() is None


@pytest.mark.parametrize("account,environment", [("other-account", "sandbox"), (None, "production")])
def test_purchase_status_cannot_leak_a_receipt_from_another_account_or_mode(tmp_path, account, environment):
    agent = make_agent(tmp_path)
    saved_basket(agent, account=account, environment=environment)
    answer = asyncio.run(agent.respond([{"role":"user", "content":"Покупка где?"}]))
    assert "нет сохранённой заявки" in answer
    assert "99 717" not in answer


class Gateway:
    def __init__(self, *args): self.observation_sink = None
    async def __aenter__(self): return self
    async def __aexit__(self, *args): pass
    def openai_tools(self, names):
        return [{"type":"function", "function":{"name":name, "parameters":{"type":"object", "properties":{}}}} for name in names]
    async def call(self, name, arguments):
        assert name in {"invest_get_portfolio", "invest_get_orderbook"}, "No trade may be sent by a model"
        if name == "invest_get_portfolio":
            return json.dumps({"positions":[{"ticker":"TEST", "classCode":"TQOB", "quantity":{"value":"2"}}]})
        return json.dumps({"bids":[{"price":{"value":"99.5"}, "quantity":"10"}]})


def script_sale(agent, monkeypatch):
    import bond_agent.agent as module
    import bond_agent.sale as sale_module
    import bond_agent.order_identity as identity
    from bond_agent.monitor import Account, Holding
    from decimal import Decimal
    async def verified_holdings(settings, account_id):
        return Account(account_id=account_id, cash=Decimal(0), holdings=[Holding(uid="test-uid", name="Тест 001", instrument_id="TEST_TQOB",
            quantity=2, unit=Decimal(1000), nominal=Decimal(1000))])
    monkeypatch.setattr(identity, "read_account", verified_holdings)
    requests = []
    async def general_sale(*args): return None
    monkeypatch.setattr(sale_module, "prepare_simple_sale", general_sale)
    async def snapshot(*args): return "Счёт клиента: 2 облигации Тест 001."
    monkeypatch.setattr(module, "account_snapshot", snapshot)
    monkeypatch.setattr(module, "TInvestMCPGateway", Gateway)
    async def complete(request, model, text_sink=None):
        offered = {tool["function"]["name"] for tool in request.get("tools", [])}
        assert "prepare_trade_order" in offered
        step = len(requests); requests.append(request)
        if step == 0:
            assert request["tool_choice"]["function"]["name"] == "invest_get_portfolio"
            name, args = "invest_get_portfolio", {"accountId":agent.settings.sandbox_account_id}
        elif step == 1:
            name, args = "invest_get_orderbook", {"instrumentId":"TEST_TQOB"}
        elif step == 2:
            name, args = "prepare_trade_order", {"account_id":agent.settings.sandbox_account_id,
                "instrument_id":"TEST_TQOB", "instrument_name":"Тест 001", "quantity":2,
                "direction":"ORDER_DIRECTION_SELL", "order_type":"ORDER_TYPE_LIMIT", "price":"99.5",
                "price_type":"PRICE_TYPE_POINT", "rationale":"Лучшая цена спроса из стакана"}
        else:
            message = ChatCompletionMessage(role="assistant", content="Лимитная продажа: 2 лота по 99,5% номинала. Подтвердите карточку заявки.")
            return SimpleNamespace(choices=[SimpleNamespace(message=message)]), model
        assert name in offered
        message = ChatCompletionMessage(role="assistant", content=None,
            tool_calls=[{"id":f"call-{step}", "type":"function", "function":{"name":name, "arguments":json.dumps(args)}}])
        return SimpleNamespace(choices=[SimpleNamespace(message=message)]), model
    agent._completion_with_fallbacks = complete
    return requests


def test_sale_before_submission_bypasses_old_buy_receipt_and_prepares_pending_sell(tmp_path, monkeypatch):
    agent = make_agent(tmp_path)
    previous = saved_basket(agent)
    requests = script_sale(agent, monkeypatch)
    answer = asyncio.run(agent.respond([{"role":"user", "content":SALE}]))
    assert len(requests) == 4
    assert "Лимитная продажа" in answer and "Последняя покупка" not in answer
    order = agent.local_tools.order_store.get()
    assert order.status == "pending" and order.direction == "ORDER_DIRECTION_SELL"
    assert order.quantity == 2 and str(order.price) == "99.5"
    assert BasketStore(agent.settings.basket_path).get() == previous


@pytest.mark.parametrize("claim", ["Готовлю продажу. Нажмите «Подтвердить продажу».",
                                   "Заявка подготовлена. Подтвердите карточку.",
                                   "Теперь я подготовлю заявку на продажу. Дайте мне немного времени."])
def test_sale_promise_without_card_is_repaired_once(tmp_path, monkeypatch, claim):
    agent = make_agent(tmp_path)
    requests = script_sale(agent, monkeypatch)
    scripted = agent._completion_with_fallbacks
    injected = False

    async def complete(request, model, text_sink=None):
        nonlocal injected
        if len(requests) == 1 and not injected:
            injected = True
            return SimpleNamespace(choices=[SimpleNamespace(message=ChatCompletionMessage(
                role="assistant", content=claim))]), model
        if len(requests) == 1 and injected:
            assert request["tool_choice"]["function"]["name"] == "prepare_trade_order"
            # The portfolio response is sufficient for a market sale; no invented price.
            requests.append(request)
            args = {"account_id": agent.settings.sandbox_account_id, "instrument_id": "TEST_TQOB",
                    "instrument_name": "Тест 001", "quantity": 1, "direction": "ORDER_DIRECTION_SELL",
                    "order_type": "ORDER_TYPE_MARKET", "rationale": "Продажа по просьбе клиента"}
            message = ChatCompletionMessage(role="assistant", content=None, tool_calls=[{
                "id": "repair", "type": "function", "function": {"name": "prepare_trade_order", "arguments": json.dumps(args)}}])
            return SimpleNamespace(choices=[SimpleNamespace(message=message)]), model
        if len(requests) == 2:
            return SimpleNamespace(choices=[SimpleNamespace(message=ChatCompletionMessage(
                role="assistant", content="Подтвердите продажу в карточке."))]), model
        return await scripted(request, model, text_sink)

    agent._completion_with_fallbacks = complete
    answer = asyncio.run(agent.respond([{"role": "user", "content": "Продай 1 штуку Тест 001"}]))
    assert "Подтвердите продажу" in answer
    assert agent.local_tools.order_store.get().direction == "ORDER_DIRECTION_SELL"
    assert agent.local_tools.order_store.get().status == "pending"


def test_sale_promise_cannot_survive_without_a_real_proposal(tmp_path, monkeypatch):
    agent = make_agent(tmp_path)
    script_sale(agent, monkeypatch)
    calls = []

    async def empty_promise(request, model, text_sink=None):
        calls.append(request)
        return SimpleNamespace(choices=[SimpleNamespace(message=ChatCompletionMessage(
            role="assistant", content="Нажмите «Подтвердить продажу»."))]), model

    agent._completion_with_fallbacks = empty_promise
    answer = asyncio.run(agent.respond([{"role": "user", "content": "Продай 1 штуку Тест 001"}]))
    assert len(calls) == 2
    assert "карточки для подтверждения пока нет" in answer
    assert agent.local_tools.order_store.get() is None


@pytest.mark.parametrize("question", ["Сколько облигаций продать?", "Подтвердите количество: сколько штук?",
                                       "Какой выпуск вы хотите продать?"])
def test_sale_clarification_does_not_force_an_invented_order(tmp_path, monkeypatch, question):
    agent = make_agent(tmp_path)
    script_sale(agent, monkeypatch)
    calls = []

    async def clarify(request, model, text_sink=None):
        calls.append(request)
        return SimpleNamespace(choices=[SimpleNamespace(message=ChatCompletionMessage(
            role="assistant", content=question))]), model

    agent._completion_with_fallbacks = clarify
    answer = asyncio.run(agent.respond([{"role": "user", "content": "Продай облигации"}]))
    assert answer == question and len(calls) == 1
    assert agent.local_tools.order_store.get() is None


from test_mobile_api import client, _login


def test_api_sale_then_purchase_question_returns_one_reply_per_turn(client, monkeypatch):
    import mobile_api
    def factory(settings):
        instance = make_agent(None, settings)
        script_sale(instance, monkeypatch)
        return instance
    monkeypatch.setattr(mobile_api, "BondAgent", factory)
    headers = _login(client)
    context = mobile_api.ctx(headers["Authorization"])
    context.store.assign_sandbox_account(context.user.user_id, "test-account")
    context.store.set_sandbox_account(context.user.user_id, "test-account")
    context.settings = context.settings.model_copy(update={"sandbox_account_id":"test-account"})
    previous = saved_basket(make_agent(None, context.settings))
    sale = client.post("/v1/chat", headers=headers, json={"messages":[{"role":"user", "content":SALE}]})
    assert sale.status_code == 200, sale.text
    data = sale.json()
    assert not data["failed"] and "Лимитная продажа" in data["reply"]
    assert data["order"]["direction"] == "ORDER_DIRECTION_SELL" and data["order"]["status"] == "pending"
    assert data["basket"] is None
    follow_up = client.post("/v1/chat", headers=headers, json={"messages":[{"role":"user", "content":"Покупка где?"}]})
    assert follow_up.status_code == 200, follow_up.text
    data = follow_up.json()
    assert not data["failed"] and "отправлено" in data["reply"] and "на какую сумму" not in data["reply"]
    # Asking about a purchase must not attach the existing sell button to the answer.
    assert data["order"] is None
    original = client.get("/v1/order", headers=headers).json()["order"]
    assert original["request_id"] == sale.json()["order"]["request_id"] and original["status"] == "pending"
    history = client.get("/v1/chat/history", headers=headers).json()["messages"]
    assert history[-3]["order_id"] == original["request_id"] and not history[-1].get("order_id")
    assert data["basket"] is None
    assert sum(m["role"] == "assistant" for m in data["context"]) == 2
    assert BasketStore(context.settings.basket_path).get() == previous


@pytest.mark.parametrize("question,eager", [("Что ты умеешь?", True), ("When is the exchange open?", False), ("Интересует расписание торгов", True)])
def test_chat_discovers_actual_broker_tools_independently_of_keywords(tmp_path, monkeypatch, question, eager):
    from unittest.mock import AsyncMock
    from bond_agent.mcp_gateway import TInvestMCPGateway
    from mcp.types import Tool

    agent = make_agent(tmp_path)
    monkeypatch.setattr("bond_agent.agent.account_snapshot", AsyncMock(return_value=None))
    calls = []
    read = "invest_get_trading_schedule"

    class LiveInventory(TInvestMCPGateway):
        async def __aenter__(self):
            self._set_tools([Tool(name=name, inputSchema={"type": "object"}) for name in
                             (read, "invest_get_orderbook", "invest_create_order")])
            return self

        async def call(self, name, arguments):
            calls.append(name)
            return '{"exchanges":[]}'

    monkeypatch.setattr("bond_agent.agent.TInvestMCPGateway", LiveInventory)
    steps = iter(["discover_bond_tools", "prepare_trade_order", read, None])

    async def completion(request, model, text_sink=None):
        offered = {tool["function"]["name"] for tool in request.get("tools", [])}
        assert "invest_create_order" not in offered
        step = next(steps)
        if step == "discover_bond_tools":
            assert step in offered and read not in offered
            if eager:
                assert any(read in m.get("content", "") for m in request["messages"] if m["role"] == "system")
        else:
            assert read in offered and "discover_bond_tools" not in offered
        if step == read:
            assert "not offered" in request["messages"][-1]["content"]
        message = ChatCompletionMessage(role="assistant", content="Проверил расписание." if step is None else None,
            tool_calls=[{"id": step, "type": "function", "function": {"name": step, "arguments": "{}"}}] if step else None)
        return SimpleNamespace(choices=[SimpleNamespace(message=message)]), model

    agent._completion_with_fallbacks = completion
    assert asyncio.run(agent.respond([{"role": "user", "content": question}])) == "Проверил расписание."
    assert calls == [read] and agent.local_tools.order_store.get() is None


@pytest.mark.parametrize("text, budget, years", [
    ("Собери портфель на 4\u00a0085\u00a0₽ на 5 лет", "4085", 5),
    ("Собери портфель на 4\u00a0085\u00a0₽ на 54 месяца", "4085", 4.5),
])
def test_goal_request_keeps_amount_and_term_when_the_model_fails(tmp_path, monkeypatch, text, budget, years):
    """Запрос с экрана цели: сумма и срок берутся из текста, даже если модель условия не извлекла."""
    import bond_agent.agent as agent_module

    agent = make_agent(tmp_path)
    seen = {}

    async def no_model(*args, **kwargs):
        raise RuntimeError("model unavailable")

    class Gateway:
        def __init__(self, *args, **kwargs): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *args): return False

    async def build(**kwargs):
        seen.update(kwargs["criteria"])
        return "ok", None, None, None

    agent._completion_with_fallbacks = no_model
    monkeypatch.setattr(agent_module, "TInvestMCPGateway", Gateway)
    monkeypatch.setattr(agent_module, "build_portfolio", build)
    asyncio.run(agent._build_portfolio_turn([{"role": "user", "content": text}], text, None))
    assert seen["budget_rub"] == budget and seen["max_years"] == years



def test_model_rationale_never_carries_money_figures(tmp_path):
    """Ручной тест 3 декабря 2026: модель написала в карточке выручку 873,9 ₽ и комиссию 0,43695 ₽ — в 10 раз меньше расчёта брокера."""
    agent = make_agent(tmp_path)
    raw = agent.local_tools.call("prepare_trade_order", {
        "account_id": "test-account", "instrument_id": "RU000A10B4L5_TQCB", "instrument_name": "АФК Система БО 002Р-12",
        "quantity": 9, "direction": "ORDER_DIRECTION_SELL", "order_type": "ORDER_TYPE_LIMIT", "price": "97.1",
        "price_type": "PRICE_TYPE_POINT",
        "rationale": "Продажа всей позиции. Ожидаемая выручка: 873,9 ₽ плюс НКД 43,11 ₽, минус комиссия 0,43695 ₽. "
                     "Позиция — 4,9% счёта."})
    rationale = json.loads(raw)["proposal"]["rationale"]
    assert rationale == "Продажа всей позиции. Позиция — 4,9% счёта."
    raw = agent.local_tools.call("prepare_trade_order", {
        "account_id": "test-account", "instrument_id": "RU000A10B4L5_TQCB", "instrument_name": "АФК Система БО 002Р-12",
        "quantity": 9, "direction": "ORDER_DIRECTION_SELL", "order_type": "ORDER_TYPE_MARKET", "rationale": "Выручка 873,9 ₽."})
    assert "₽" not in json.loads(raw)["proposal"]["rationale"]

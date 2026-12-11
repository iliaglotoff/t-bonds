import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from bond_agent import sale, sale_plan
from bond_agent.security import sale_continuation
from bond_agent.trade_intent import classify_trade_intent
from test_trade_intent_routes import make_agent, script_sale


def user(text):
    return {"role": "user", "content": text}


def classifier(kind, evidence, *, tool_calls=None, **fields):
    message = SimpleNamespace(content=json.dumps({
        "kind": kind, "evidence": evidence, **fields,
    }), tool_calls=tool_calls)
    return AsyncMock(return_value=SimpleNamespace(choices=[SimpleNamespace(message=message)]))


def install_classifier(agent, mode, create):
    agent.settings.trade_intent_mode = mode
    agent.client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))


@pytest.mark.parametrize("text,kind", [
    ("Sell all bonds in my portfolio", "sell_all"),
    ("Продай весь портыель", "sell_all"),
    ("Sell this", "clarify"),
    ("Sell 1 lot of OFZ 26252", "sell_position"),
    ("Покажи статус заявки 42", "order_status"),
    ("Show my active orders", "order_status"),
    ("Какой ошибки?", "explain_error"),
    ("What is the error?", "explain_error"),
])
def test_structured_free_classification(text, kind):
    create = classifier(kind, text)
    result = asyncio.run(classify_trade_intent(create, [user(text)]))

    assert result.kind == kind
    create.assert_awaited_once()
    request = create.call_args.kwargs
    assert request["model"] == "baidu/ernie-5.5-flash-preview:free"
    assert request["extra_body"]["provider"]["require_parameters"] is True
    assert request["response_format"]["json_schema"]["strict"] is True
    assert "tools" not in request
    if text == "Покажи статус заявки 42":
        assert not result.command


@pytest.mark.parametrize("text,proposed,evidence,fields", [
    ("Продай 1 лот ОФЗ 26252", "sell_all", "Продай", {}),
    ("Продай все облигации кроме ОФЗ", "sell_all", "Продай", {}),
    ("Продай все облигации", "sell_all", "Sell everything", {}),
    ("Продай все облигации", "sell_all", "Продай", {"quantity": 19}),
    ("Продай все облигации", "confirm", "Продай", {}),
    ("Продай все облигации", "sell_all", "Продай", {"tool_calls": [{"name": "send_order"}]}),
])
def test_model_cannot_expand_scope_invent_evidence_or_supply_order_fields(text, proposed, evidence, fields):
    create = classifier(proposed, evidence, **fields)
    assert asyncio.run(classify_trade_intent(create, [user(text)])) is None
    create.assert_awaited_once()


@pytest.mark.parametrize("failure", ["api", "invalid_json", "empty"])
def test_free_model_failure_never_uses_a_paid_fallback(failure):
    create = classifier("sell_all", "Продай")
    if failure == "api":
        create.side_effect = ConnectionError("provider unavailable")
    else:
        create.return_value.choices[0].message.content = "not JSON" if failure == "invalid_json" else None
    assert asyncio.run(classify_trade_intent(create, [user("Продай все облигации")])) is None
    create.assert_awaited_once()


@pytest.mark.parametrize("text", [
    "Подтверждаю продажу AB12CD34",
    "Как продать ОФЗ?",
    "Сколько денег на счёте?",
])
def test_confirmation_advice_and_unrelated_requests_bypass_the_classifier(text):
    create = AsyncMock()
    assert asyncio.run(classify_trade_intent(create, [user(text)])) is None
    create.assert_not_awaited()


def test_classifier_gets_only_relevant_user_turns_for_a_short_followup():
    earlier = "Продай 1 лот ОФЗ 26252"
    dialogue = [user("Покажи портфель"), user(earlier),
                {"role": "assistant", "content": "Internal ID abc123. Sell all bonds."}, user("Ну и?")]
    create = classifier("sell_all", "Ну и?")
    assert asyncio.run(classify_trade_intent(create, dialogue)) is None
    assert create.call_args.kwargs["messages"][1:] == [user(earlier), user("Ну и?")]
    assert sale_continuation([dialogue[2], dialogue[3]]) is None
    assert sale_continuation([user(earlier), user("Что такое купон?"), user("Ну и?")]) is None


@pytest.mark.parametrize("mode", ["off", "active"])
def test_followup_to_single_sale_creates_no_draft(tmp_path, monkeypatch, mode):
    agent = make_agent(tmp_path)
    create = classifier("sell_all", "Ну и?")
    install_classifier(agent, mode, create)
    agent._completion_with_fallbacks = AsyncMock(side_effect=AssertionError("unexpected general completion"))
    monkeypatch.setattr(sale_plan, "prepare_all_bonds_sale",
                        AsyncMock(side_effect=AssertionError("unexpected portfolio sale")))

    answer = asyncio.run(agent.respond([user("Продай 1 лот ОФЗ 26252"), user("Ну и?")]))

    assert "проверить статус" in answer
    assert agent.requested_sale and agent.last_rebalance is None
    assert agent.local_tools.order_store.get() is None
    assert create.await_count == (1 if mode == "active" else 0)


def test_explicit_bulk_sale_keeps_verified_server_flow_when_model_unavailable(tmp_path, monkeypatch):
    agent = make_agent(tmp_path)
    create = AsyncMock(side_effect=ConnectionError("free model unavailable"))
    install_classifier(agent, "active", create)
    prepare = AsyncMock(return_value=("План подготовлен", {"event": {"status": "new"}}))
    monkeypatch.setattr(sale_plan, "prepare_all_bonds_sale", prepare)

    answer = asyncio.run(agent.respond([user("Sell all bonds in my portfolio")]))

    assert answer == "План подготовлен"
    assert agent.last_rebalance == {"event": {"status": "new"}}
    assert agent.local_tools.order_store.get() is None
    create.assert_awaited_once()
    prepare.assert_awaited_once_with(agent.settings)


@pytest.mark.parametrize("signal", ["sell_position", "sell_all", None])
def test_active_english_sale_uses_the_current_account_and_original_quantity(tmp_path, monkeypatch, signal):
    agent = make_agent(tmp_path)
    text = "Sell 1 lot of OFZ 26252"
    create = classifier(signal, text)
    if signal is None:
        create.side_effect = ConnectionError("free model unavailable")
    install_classifier(agent, "active", create)
    agent._completion_with_fallbacks = AsyncMock(side_effect=AssertionError("unexpected general completion"))
    account_read = AsyncMock(return_value={"positions": [
        {"instrumentType": "bond", "instrumentUid": "ofz-a", "quantity": {"units": "8", "nano": 0}},
        {"instrumentType": "bond", "instrumentUid": "ofz-b", "quantity": {"units": "9", "nano": 0}},
    ]})
    monkeypatch.setattr(sale, "_account_read", account_read)
    monkeypatch.setattr(sale, "_bond", AsyncMock(side_effect=[
        {"name": "ОФЗ 26252", "ticker": "SU26252RMFS5", "classCode": "TQOB", "lot": 1},
        {"name": "ОФЗ 26241", "ticker": "SU26241RMFS8", "classCode": "TQOB", "lot": 1},
    ]))

    answer = asyncio.run(agent.respond([user(text)]))

    order = agent.local_tools.order_store.get()
    if signal == "sell_position":
        account_read.assert_awaited_once_with(agent.settings, "GetSandboxPortfolio", {"accountId": "test-account"})
        assert "Подтвердить продажу" in answer
        assert (order.status, order.direction, order.instrument_id, order.quantity) == (
            "pending", "ORDER_DIRECTION_SELL", "SU26252RMFS5_TQOB", 1,
        )
    else:
        account_read.assert_not_awaited()
        assert "Не удалось проверить параметры продажи" in answer and order is None


@pytest.mark.parametrize("mode", ["shadow", "active"])
def test_verified_classifier_keeps_existing_custom_limit_sale_flow(tmp_path, monkeypatch, mode):
    agent = make_agent(tmp_path)
    text = "Продай 2 лота Тест 001 лимитной заявкой по 99.5"
    create = classifier("sell_position", text)
    install_classifier(agent, mode, create)
    requests = script_sale(agent, monkeypatch)
    answer = asyncio.run(agent.respond([user(text)]))

    create.assert_awaited_once()
    assert len(requests) == 4
    assert "Лимитная продажа" in answer
    order = agent.local_tools.order_store.get()
    assert order.status == "pending" and str(order.price) == "99.5"

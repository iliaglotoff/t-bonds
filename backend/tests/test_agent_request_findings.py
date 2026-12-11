"""Regressions from the second round of manual chat tests (agent tasks, requests, model errors)."""
import asyncio
import json
from decimal import Decimal
from types import SimpleNamespace

import pytest
from openai.types.chat import ChatCompletionMessage

from bond_agent import agent as agent_module
from bond_agent import purchase
from bond_agent.chat_orders import matches_chat_order, order_reference
from bond_agent.limit_purchase import explicit_limit
from bond_agent.presentation import contains_tool_protocol
from bond_agent.sale_plan import is_all_bonds_sale
from bond_agent.trade_intent import expected_trade_route


@pytest.mark.parametrize("text,price,unit", [
    ("Купи 2 лота ОФЗ 26238 лимит по 50 процентов", "50", "PRICE_TYPE_POINT"),
    ("Купи 2 лота ОФЗ 26238 по лимиту 50 процентов", "50", "PRICE_TYPE_POINT"),
    ("Купи 2 лота ОФЗ 26238 лимитной заявкой по 50%", "50", "PRICE_TYPE_POINT"),
    ("Купи 2 лота ОФЗ 26238 по цене 50 процентов от номинала", "50", "PRICE_TYPE_POINT"),
    ("Купи 2 лота ОФЗ 26238 лимит 101,5%", "101.5", "PRICE_TYPE_POINT"),
    ("Купи 2 лота ОФЗ 26238 лимит по 950 руб", "950", "PRICE_TYPE_CURRENCY"),
])
def test_customer_limit_is_read_in_every_phrasing(text, price, unit):
    assert explicit_limit(text) == (Decimal(price), unit)
    assert matches_chat_order(text)
    assert order_reference(text.split(" ", 1)[1]).strip() == "2 лота ОФЗ 26238"


@pytest.mark.parametrize("text", ["Купи ОФЗ 26238 по 5000 рублей", "Купи ОФЗ 26238 на 5000 рублей"])
def test_amount_without_price_words_is_not_a_limit(text):
    assert explicit_limit(text) is None


@pytest.mark.parametrize("text", ["Продай все", "продай всё!", "Продай все облигации"])
def test_bare_sell_all_prepares_the_whole_bond_sale(text):
    assert is_all_bonds_sale(text)
    assert expected_trade_route([{"role": "user", "content": text}]).kind == "sell_all"


@pytest.mark.parametrize("text", ["Продай все ОФЗ 26238", "Продай всё кроме ОФЗ", "Не продавай все"])
def test_named_or_negated_sale_never_widens_to_all(text):
    assert not is_all_bonds_sale(text)


def test_short_all_still_continues_an_earlier_sale_question():
    route = expected_trade_route([{"role": "user", "content": "Продай ОФЗ 26238"},
                                  {"role": "assistant", "content": "Сколько?"}, {"role": "user", "content": "все"}])
    assert route.kind == "clarify"


@pytest.mark.parametrize("raw", [
    '{"tool": "каталог T-Invest", "params": {"currency": "RUB", "responseView": "FULL"}}',
    '{"name": "invest_get_portfolio", "arguments": {}}',
    '{"проверки": "рыночные данные", "params": {"instruments": []}}',
])
def test_json_pseudo_tool_call_is_protocol_not_an_answer(raw):
    assert contains_tool_protocol(raw)


@pytest.mark.parametrize("text", ["Доходность 16%, рейтинг AA {в скобках}", 'Выпуск {"name": "ОФЗ 26238", "price": 60}'])
def test_ordinary_text_is_not_protocol(text):
    assert not contains_tool_protocol(text)


def _buy(monkeypatch, *, held, total, text="Купи облигации Новотранс на 500000"):
    row = {"ticker": "TEST", "classCode": "TQCB", "name": "ХК Новотранс 001Р-03", "lot": 1,
           "nominal": {"value": "1000"}, "aciValue": {"value": "0"}}
    async def find(*args): return [row]
    async def resolve(*args): return row
    async def closed(*args): return set()
    async def cash(*args): return Decimal(180000)
    monkeypatch.setattr(purchase, "_find_bonds", find)
    monkeypatch.setattr(purchase, "_resolve", resolve)
    monkeypatch.setattr(purchase, "closed_for_trading", closed)
    monkeypatch.setattr(purchase, "free_rubles", cash)

    class Gateway:
        async def call(self, name, args):
            return json.dumps({"instruments": [{"ticker": "TEST", "classCode": "TQCB", "values": [
                {"type": "INSTRUMENT_VALUE_LAST_PRICE", "value": {"value": "100"}}]}]})
    return asyncio.run(purchase.build_purchase(
        gateway=Gateway(), account_id="qa", text=text, table=None, qualified=False, event_sink=None,
        issuer_cap_pct=10, account_total=Decimal(total), held_by_issuer=held))


def test_chat_purchase_keeps_the_profile_issuer_limit(monkeypatch):
    reply, basket = _buy(monkeypatch, held={}, total=180000)
    assert basket is not None and basket.total_rub <= 18000
    assert "не больше 10% счёта" in reply and "Свободно только" not in reply


def test_chat_purchase_counts_what_the_account_already_holds(monkeypatch):
    reply, basket = _buy(monkeypatch, held={"хк новотранс": Decimal(18000)}, total=180000)
    assert basket is None and "лимит уже выбран" in reply


def test_government_bonds_are_not_capped_as_one_company(monkeypatch):
    row_name = "ОФЗ 26238"
    monkeypatch.setattr(purchase, "_issuer", lambda name: "ОФЗ")
    reply, basket = _buy(monkeypatch, held={}, total=180000, text=f"Купи {row_name} на 50000")
    assert basket is not None and basket.total_rub > 18000


def test_repeated_identical_tool_calls_are_not_rerun_and_the_loop_ends(tmp_path, monkeypatch):
    from test_trade_intent_routes import Gateway, make_agent, script_sale
    agent = make_agent(tmp_path)
    script_sale(agent, monkeypatch)
    reads = []

    class CountingGateway(Gateway):
        async def call(self, name, arguments):
            reads.append(name)
            return await super().call(name, arguments)
    monkeypatch.setattr(agent_module, "TInvestMCPGateway", CountingGateway)
    requests = []

    async def looping(request, model, text_sink=None):
        requests.append(request)
        if request.get("tool_choice") == "none":
            return SimpleNamespace(choices=[SimpleNamespace(message=ChatCompletionMessage(
                role="assistant", content="Портфель прочитан, заявку не готовил."))]), model
        message = ChatCompletionMessage(role="assistant", content=None, tool_calls=[{
            "id": f"c{len(requests)}-{i}", "type": "function",
            "function": {"name": "invest_get_portfolio", "arguments": json.dumps({"accountId": "test-account"})}}
            for i in range(5)])
        return SimpleNamespace(choices=[SimpleNamespace(message=message)]), model
    agent._completion_with_fallbacks = looping

    answer = asyncio.run(agent.respond([{"role": "user", "content": "Продай 1 штуку Тест 001"}]))
    assert reads.count("invest_get_portfolio") == 1
    assert len(requests) == 4  # read, one reminder, stop, answer from collected data
    assert "Портфель прочитан" in answer
    assert agent.local_tools.order_store.get() is None


def test_turn_deadline_skips_slow_fallback_models(monkeypatch):
    import time
    from test_agent_failover import make_agent as failover_agent
    agent, completions = failover_agent({"model/primary": TimeoutError()})
    agent._turn_deadline = time.monotonic() - 1
    with pytest.raises(Exception):
        asyncio.run(agent._completion_with_fallbacks({"messages": []}, "model/primary"))
    assert completions.calls == ["model/primary"]


def test_typo_buy_with_slang_thousands_is_a_purchase():
    text = "куп облигаци газпрома на 10 тыщ"
    assert purchase.is_purchase_request(text)
    assert purchase._amount(text) == (Decimal(10000), None)
    assert purchase.name_query(text) == "газпрома"
    assert not purchase.is_purchase_request("Купон когда?")


@pytest.mark.parametrize("text", [
    "Подготовил заявку: покупка Газпром нефть 001P-12, 1 шт. Нажмите «Подтвердить» в карточке.",
    "Заявка готова к отправке.",
])
def test_model_cannot_claim_a_draft_that_code_did_not_create(text):
    answer = agent_module.grounded_model_reply(text, tool_error_observed=False)
    assert answer.startswith("Заявку не подготовил")


def test_model_may_offer_to_prepare_later():
    text = "Чтобы купить, напишите сумму — подготовлю корзину."
    assert agent_module.grounded_model_reply(text, tool_error_observed=False) == text

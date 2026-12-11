"""Открытые находки трёх раундов ручных тестов в песочнице (03.12.2026)."""
from __future__ import annotations

import asyncio
import json
from decimal import Decimal

from bond_agent import order_identity as identity, portfolio_view, trading
from bond_agent.agent import is_cash_question
from bond_agent.config import Settings
from bond_agent.monitor import Account, Holding
from bond_agent.orders import OrderProposalStore, SandboxBuyOrder


class _Gateway:
    """MCP-шлюз с заранее заданными ответами по имени инструмента."""

    answers: dict = {}
    calls: list = []

    def __init__(self, *args, **kwargs):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        pass

    async def call(self, name, args):
        type(self).calls.append((name, args))
        answer = type(self).answers.get(name, {})
        return json.dumps(answer(args) if callable(answer) else answer)


def test_short_cash_question_is_answered_from_the_account():
    # «Сколько свободно» уходило модели, и та придумала «рейтинг от AA‑» при профиле BB‑.
    assert is_cash_question("Сколько свободно")
    assert is_cash_question("сколько у меня сейчас свободно на счёте?")
    assert not is_cash_question("Сколько свободно, вложи по профилю")


def test_market_order_gets_broker_estimate_at_best_book_price(monkeypatch):
    settings = Settings(_env_file=None, openrouter_api_key="test", t_invest_token="test", sandbox_account_id="owned")
    holding = Holding(uid="uid-1", instrument_id="SU26238RMFS4_TQOB", name="ОФЗ 26238",
                      quantity=2, unit=Decimal("490"), nominal=Decimal(1000))

    async def account(s, account_id):
        return Account(account_id="owned", cash=Decimal(1000), holdings=[holding])

    monkeypatch.setattr(identity, "read_account", account)
    _Gateway.calls = []
    _Gateway.answers = {
        "invest_get_max_lots": {"sellLimits": {"sellMaxLots": "2"}},
        "invest_get_orderbook": {"bids": [{"price": {"units": "49", "nano": 500_000_000}}], "asks": []},
        "invest_get_order_price": {"totalOrderAmount": {"value": "988.10"}},
    }
    monkeypatch.setattr(trading, "TInvestMCPGateway", _Gateway)
    order = SandboxBuyOrder(account_id="owned", instrument_id="SU26238RMFS4_TQOB", instrument_name="ОФЗ 26238",
                            quantity=2, direction="ORDER_DIRECTION_SELL", order_type="ORDER_TYPE_MARKET", rationale="test")
    result = asyncio.run(trading.estimate_order(settings, order))
    price_call = next(args for name, args in _Gateway.calls if name == "invest_get_order_price")
    assert price_call["price"] == {"value": "495.0"}  # 49,5% от номинала 1000 ₽
    assert trading.estimated_total_rub(result["orderPrice"]) == Decimal("988.10")
    assert result["warning"].startswith("Итоговая цена заранее не фиксируется")


def test_all_operations_are_read_page_by_page():
    # GetOperations отдаёт только 100 последних операций: пропадали ранние покупки и пополнения.
    pages = [
        {"items": [{"cursor": "c1", "id": "t1", "type": "OPERATION_TYPE_BUY", "description": "Покупка ценных бумаг",
                    "payment": {"currency": "rub", "units": "-500"}, "date": "2026-01-02T10:00:00Z",
                    "tradesInfo": {"trades": [{"num": "n1", "date": "2026-01-02T10:00:00Z", "quantity": "1"}]}}],
         "hasNext": True, "nextCursor": "next"},
        {"items": [{"cursor": "c2", "id": "f1", "parentOperationId": "t1", "type": "OPERATION_TYPE_BROKER_FEE",
                    "payment": {"currency": "rub", "nano": -250_000_000}, "date": "2026-01-02T10:00:01Z"}],
         "hasNext": False, "nextCursor": ""},
    ]
    seen = []

    async def read(settings, method, payload):
        seen.append((method, payload.get("cursor")))
        return pages[len(seen) - 1]

    rows = asyncio.run(portfolio_view.executed_operations(Settings(_env_file=None, openrouter_api_key="x", t_invest_token="t"), "acc", "2020-01-01T00:00:00Z",
                                                          "2026-12-03T00:00:00Z", read))
    assert seen == [("GetSandboxOperationsByCursor", None), ("GetSandboxOperationsByCursor", "next")]
    assert [r["operationType"] for r in rows] == ["OPERATION_TYPE_BUY", "OPERATION_TYPE_BROKER_FEE"]
    assert rows[0]["type"] == "Покупка ценных бумаг" and rows[0]["trades"][0]["tradeId"] == "n1"
    assert rows[1]["parentOperationId"] == rows[0]["id"]  # комиссия по-прежнему связана со своей сделкой


def test_order_withdrawn_on_orders_screen_is_marked_in_chat(tmp_path):
    store = OrderProposalStore(tmp_path / "order.json", tmp_path / "audit.jsonl")
    order = store.save_pending({"account_id": "a", "instrument_id": "SU26238RMFS4_TQOB", "instrument_name": "ОФЗ 26238",
                                "quantity": 1, "direction": "ORDER_DIRECTION_BUY", "order_type": "ORDER_TYPE_LIMIT",
                                "price": "50", "price_type": "PRICE_TYPE_POINT", "rationale": "test"})
    store.transition(order.request_id, "submitting")
    store.transition(order.request_id, "submitted", {"orderId": "exchange-1"})
    assert store.mark_withdrawn("other") is None
    marked = store.mark_withdrawn("exchange-1")
    assert marked.status == "submitted" and marked.result == {"orderId": "exchange-1", "withdrawn": True}
    assert store.get().result["withdrawn"] is True


def test_name_with_and_inside_is_searched_whole():
    from bond_agent import purchase

    class Gateway:
        async def call(self, name, args):
            assert name == "invest_find_instrument"
            return json.dumps({"instruments": []})

    answer, basket = asyncio.run(purchase.build_purchase(
        gateway=Gateway(), account_id="a", text="Купи облигации Рога и копыта на 5000", table=None,
        qualified=False, event_sink=None))
    assert basket is None and "«Рога и копыта»" in answer


def test_compare_asks_which_issue_when_company_has_several(monkeypatch):
    from bond_agent import chat_answers

    class Gateway:
        async def call(self, name, args):
            rows = {"Селигдар": [{"ticker": "SELGOLD02", "classCode": "TQCB", "name": "Селигдар GOLD02"},
                                 {"ticker": "SELG1P5", "classCode": "TQCB", "name": "Селигдар 001P-05"}],
                    "Азот": [{"ticker": "AZOT1", "classCode": "TQCB", "name": "ГК Азот 001P-01"}]}
            return json.dumps({"instruments": next((v for k, v in rows.items() if args["query"].startswith(k[:4])), [])})

    answer, table = asyncio.run(chat_answers.compare_bonds(Settings(_env_file=None, openrouter_api_key="x", t_invest_token="t"), Gateway(), "Сравни Азот и Селигдар"))
    assert table is None
    assert "Селигдар 001P-05" in answer and "Селигдар GOLD02" in answer
    assert "«Сравни ГК Азот 001P-01 и Селигдар GOLD02»" in answer  # пример из найденных выпусков, а не зашитый


def test_price_answer_in_words_resumes_limit_purchase():
    # «49 процентов номинала» не проходило шаблон, уходило модели и падало на 429 бесплатных моделей.
    from bond_agent.buy_flow import purchase_plan
    from bond_agent.limit_purchase import explicit_limit

    first = "Купи 1 лот ОФЗ 26238 лимитной заявкой"
    question = purchase_plan([{"role": "user", "content": first}]).question
    for answer, price, unit in [("49 процентов номинала", "49", "PRICE_TYPE_POINT"),
                                ("по 49,5 % от номинала", "49.5", "PRICE_TYPE_POINT"),
                                ("505 рублей за облигацию", "505", "PRICE_TYPE_CURRENCY")]:
        plan = purchase_plan([{"role": "user", "content": first}, {"role": "assistant", "content": question},
                              {"role": "user", "content": answer}])
        assert plan is not None and plan.question is None
        assert explicit_limit(plan.text) == (Decimal(price), unit)
    other = purchase_plan([{"role": "user", "content": first}, {"role": "assistant", "content": question},
                           {"role": "user", "content": "давай подороже"}])
    assert other is None


def test_composed_limit_request_keeps_clean_issue_reference():
    # После уточнения цены текст «…лимитной заявкой лимитная цена 49 процентов номинала»
    # оставлял в названии «заявкой цена»: бумага не находилась, запрос уходил модели.
    from bond_agent.chat_orders import _COMMAND, matches_chat_order, order_reference
    text = "Купи 1 лот ОФЗ 26238 лимитной заявкой лимитная цена 49 процентов номинала"
    assert matches_chat_order(text)
    assert order_reference(_COMMAND.fullmatch(text)["body"]).strip() == "1 лот ОФЗ 26238"


def test_price_answer_prepares_draft_without_model(tmp_path, monkeypatch):
    # Проверка явной заявки шла раньше подстановки составного текста и видела только «49 процентов номинала».
    from test_trade_intent_routes import make_agent
    from bond_agent import chat_orders

    seen = []

    async def prepare(settings, store, declaration, text):
        seen.append(text)
        return "Черновик готов"

    async def no_model(*args, **kwargs):
        raise AssertionError("модель не нужна")

    monkeypatch.setattr(chat_orders, "prepare_chat_order", prepare)
    agent = make_agent(tmp_path)
    agent._completion_with_fallbacks = no_model
    question = ("Для покупки облигаций: какую максимальную цену за облигацию поставить? Укажите число и единицу: "
                "% номинала или ₽. «Чуть выше рынка» не задаёт точную цену.")
    answer = asyncio.run(agent.respond([
        {"role": "user", "content": "Купи 1 лот ОФЗ 26238 лимитной заявкой"},
        {"role": "assistant", "content": question},
        {"role": "user", "content": "49 процентов номинала"}]))
    assert answer == "Черновик готов"
    assert seen == ["Купи 1 лот ОФЗ 26238 лимитной заявкой лимитная цена 49 процентов номинала"]


def test_active_orders_in_chat_show_bond_names(monkeypatch):
    # Компактный ответ MCP без идентификатора бумаги давал «• облигация · покупка».
    from bond_agent import chat_order_history, portfolio_view, trading

    async def rest(settings):
        return {"orders": [{"orderId": "o1", "instrumentUid": "uid-26238", "direction": "ORDER_DIRECTION_BUY",
                            "executionReportStatus": "EXECUTION_REPORT_STATUS_NEW", "lotsRequested": "1"}]}

    async def bond(settings, uid):
        return {"name": "ОФЗ 26238"} if uid == "uid-26238" else {}

    class Gateway:
        async def call(self, name, args):
            raise AssertionError("MCP не нужен, когда REST ответил")

    monkeypatch.setattr(trading, "list_active_orders", rest)
    monkeypatch.setattr(portfolio_view, "_bond", bond)
    answer = asyncio.run(chat_order_history.active_orders(Gateway(), Settings(_env_file=None, openrouter_api_key="x", t_invest_token="t")))
    assert "• ОФЗ 26238 · покупка · лотов: 1" in answer

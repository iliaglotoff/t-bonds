from datetime import date, datetime, timezone
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from bond_agent import chat_orders
from bond_agent.chat_answers import is_account_overview_request, order_modes_answer
from bond_agent.chat_market import _schedule_rows, requested_reads
from bond_agent.monitor import Account, Holding
from bond_agent.orders import OrderProposalStore
from bond_agent.portfolio_builder import is_portfolio_request
from bond_agent.sale_plan import is_ambiguous_sale_reference


@pytest.mark.asyncio
@pytest.mark.parametrize(("text", "direction", "mode", "limit"), [
    ("Подготовь лимитную покупку 1 лота ОФЗ 26241 по цене 77,778% от номинала.",
     "BUY", "LIMIT", Decimal("77.778")),
    ("Купи 1 лот ОФЗ 26241 по текущей цене предложения лимитной заявкой. Покажи карточку до отправки.",
     "BUY", "LIMIT", Decimal("76.945")),
    ("Продай 1 лот ОФЗ 26241 лимитной заявкой по текущей цене спроса",
     "SELL", "LIMIT", Decimal("76.945")),
    ("Куппи 1 лот ОФЗ 26241 по рыночнои цене.", "BUY", "MARKET", None),
    ("Подготовь покупку одного лота ОФЗ 26241 по лучшей цене.", "BUY", "BESTPRICE", None),
    ("Подготовь продажу одного лота ОФЗ 26241 по рыночной цене.", "SELL", "MARKET", None),
    ("Продай 1 лот ОФЗ 26241 лимитной заявкой по цене 100% номинала", "SELL", "LIMIT", Decimal(100)),
])
async def test_chat_order_preserves_mode_side_quantity_and_customer_price(tmp_path, monkeypatch, text, direction, mode, limit):
    assert chat_orders.matches_chat_order(text)
    settings = SimpleNamespace(sandbox_account_id="sandbox-account", is_sandbox=True)
    spec = {"id": "SU26241RMFS8_TQOB", "name": "ОФЗ 26241", "isin": "RU000A105FZ9"}
    holding = Holding("uid", spec["name"], spec["id"], 2, Decimal(774), isin=spec["isin"])
    monkeypatch.setattr(chat_orders, "read_account", AsyncMock(return_value=Account("sandbox-account", Decimal(5000), [holding])))
    monkeypatch.setattr(chat_orders.order_form, "search", AsyncMock(return_value=[spec]))
    monkeypatch.setattr(chat_orders.order_form, "form", AsyncMock(return_value={
        "instrument": spec, "lot_size": 1, "available_lots": 2, "suggested_price": "76.945", "quoted_at": datetime.now(timezone.utc).isoformat(),
    }))
    estimate = AsyncMock(return_value={"orderPrice": {"totalOrderAmount": {"units": 779, "nano": 990_000_000}}})
    monkeypatch.setattr(chat_orders, "estimate_order", estimate)
    store = OrderProposalStore(tmp_path / "order.json")
    reply = await chat_orders.prepare_chat_order(settings, store, None, text)
    order = store.get()
    assert "Подтвердить" in reply
    assert (order.direction, order.order_type, order.quantity, order.price, order.status) == (
        f"ORDER_DIRECTION_{direction}", f"ORDER_TYPE_{mode}", 1, limit, "pending",
    )
    assert "779,99 ₽" in reply
    estimate.assert_awaited_once()
    if limit is None:
        # Рыночная и «по лучшей цене»: сумма — ориентир брокера по стакану, точная станет известна при исполнении.
        assert "Ориентир" in reply and "при исполнении" in reply


@pytest.mark.parametrize(("price", "unit", "result"), [
    ("82", "PRICE_TYPE_POINT", "выше максимума"), ("700", "PRICE_TYPE_CURRENCY", "ниже минимума"),
    ("80.766", "PRICE_TYPE_POINT", None), ("737.17", "PRICE_TYPE_CURRENCY", None),
])
def test_review_checks_exchange_limits_in_nominal_points(price, unit, result):
    form = {"minimum_points": "73.717", "maximum_points": "80.766", "nominal_rub": 1000}
    reason = chat_orders._exchange_price_error(form, Decimal(price), unit)
    assert (reason is None) if result is None else result in reason
    assert chat_orders._exchange_price_error({}, Decimal(price), unit) is None


def test_requests_for_data_and_advice_do_not_offer_an_order():
    assert is_account_overview_request("Что входит в стоимость моего портфеля? Покажи отдельно бумаги и деньги.")
    assert is_account_overview_request("Сколько сейчас у меня ОФЗ 26241 и сколько денег осталось на моём счёте?")
    assert is_account_overview_request("Что у меня на счёте? Покажи состав портфеля.")
    assert is_account_overview_request("Что у меня в портфеле сейчас? Покажи отдельно облигации и свободные деньги.")
    assert not is_account_overview_request("Что у меня в портфеле погашается в январе?")
    assert not is_portfolio_request("Что у меня на счёте? Покажи состав портфеля.")
    assert is_portfolio_request("Составь портфель из ОФЗ.")
    assert is_ambiguous_sale_reference("Продай облигацию из моего портфеля.")
    assert not chat_orders.matches_chat_order("Как продать облигацию по рыночной цене?")
    assert "защитный предел" in order_modes_answer("Чем отличается лучшая цена от рыночной заявки?")


def test_market_topics_and_schedule_use_provider_time():
    assert requested_reads("Покажи дневные свечи и три обезличенных сделки") == {"candles", "last_trades"}
    assert requested_reads("Расписание торгов сегодня и новости ОФЗ 26241") == {"news", "trading_schedule"}
    result = _schedule_rows([{"exchange": "MOEX", "days": [{
        "date": "2026-12-01",
        "isTradingDay": True,
        "intervals": [{"type": "regular_trading_session_main", "interval": {
            "startTs": "2026-12-01T06:10:00Z", "endTs": "2026-12-01T15:54:59Z",
        }}],
    }]}], date(2026, 12, 1), date(2026, 12, 1))
    assert result == ["• 2026-12-01 — основная сессия 09:10–18:54 МСК"]


@pytest.mark.asyncio
async def test_sale_refusal_cancels_only_sale_draft(tmp_path):
    from bond_agent.basket import BasketStore
    from test_trade_intent_routes import make_agent, saved_basket

    agent = make_agent(tmp_path)
    basket = saved_basket(agent, status="pending")
    store = agent.local_tools.order_store
    store.save_pending({
        "account_id": agent.settings.sandbox_account_id, "instrument_id": "TEST_TQOB",
        "instrument_name": "Тест", "quantity": 1, "direction": "ORDER_DIRECTION_SELL",
        "order_type": "ORDER_TYPE_MARKET", "rationale": "Черновик продажи",
    })
    reply = await agent.respond([{"role": "user", "content": "Нет, ничего не продавай."}])
    assert "Отменил продажу" in reply
    assert store.get().status == "cancelled"
    assert BasketStore(agent.settings.basket_path).get() == basket


def test_last_trades_keep_latest_rows_and_remove_the_full_duplicate():
    import json
    from bond_agent.mcp_gateway import compact_mcp_payload

    trades = [{"time": f"2026-12-01T10:{i:02d}:00Z", "quantity": "10"} for i in range(60)]
    data = {"trades": list(reversed(trades)), "priceCurrency": "pt."}
    raw = {"content": [{"type": "text", "text": json.dumps(data)}], "structuredContent": data}
    response = compact_mcp_payload("invest_get_last_trades", raw, {})
    assert "structuredContent" not in response
    result = json.loads(response["content"][0]["text"])
    assert result["totalTrades"] == 60 and result["tradesTruncated"]
    assert result["trades"] == trades[-50:]


@pytest.mark.asyncio
async def test_retired_isin_uses_exchange_issuer_and_checks_registry_identity(monkeypatch):
    import json
    from bond_agent import chat_answers

    directory = AsyncMock(return_value=('Акционерное общество "Башкирская содовая компания"', "0268008010"))
    monkeypatch.setattr(chat_answers, "_exchange_issuer", directory)
    knowledge = SimpleNamespace(call=AsyncMock(side_effect=[
        json.dumps({"content": [{"type": "text", "text": '{"matches": []}'}]}),
        json.dumps({"content": [{"type": "text", "text": json.dumps({"matches": [
            {"inn": "0268008010", "agency": "Эксперт РА", "rating": "ruBBB-", "date": "16.09.2026",
             "object_name": "АО Башкирская содовая компания", "url": "https://raexpert.ru/releases/2026/sep16"},
            {"inn": "0000000000", "agency": "Другое агентство", "rating": "ruAAA", "date": "01.10.2026",
             "object_name": "АО Башкирская содовая компания", "url": "https://example.test/other"},
        ]})}]}),
    ]))
    gateway = SimpleNamespace(call=AsyncMock())
    reply = await chat_answers.issuer_rating(
        "Какой кредитный рейтинг у эмитента облигации RU000A106JZ9?", gateway, knowledge,
    )
    directory.assert_awaited_once_with("RU000A106JZ9")
    gateway.call.assert_not_awaited()
    assert "ruBBB-" in reply and "16.09.2026" in reply and "ruAAA" not in reply
    assert "https://raexpert.ru/releases/2026/sep16" in reply


@pytest.mark.asyncio
async def test_chat_declines_all_drafts_before_trade_router(tmp_path):
    from bond_agent.basket import BasketStore
    from bond_agent.monitor_store import EventAction, MonitorEvent, MonitorStore
    from test_trade_intent_routes import make_agent, saved_basket

    agent = make_agent(tmp_path)
    settings = agent.settings
    basket = saved_basket(agent, status="pending")
    plans = MonitorStore(settings.monitor_path)
    plan = MonitorEvent(kind="rebalance", title="План продажи облигаций", text="Черновик", status="new",
                        account_id=settings.sandbox_account_id, environment="sandbox", subject="sale_all",
                        actions=[EventAction(side="sell", name="ОФЗ 26241", instrument_id="SU26241RMFS8_TQOB",
                                             quantity=1, lots=1, amount_rub=780)])
    other_scope = plan.model_copy(update={"id": "other", "account_id": "another-account", "environment": "production"})
    plans.group_rebalance(plan)
    plans.group_rebalance(other_scope)

    user = {"role": "user", "content": "Окей, тогда на сегодня всё. Ничего не покупай и не продавай."}
    answer = await agent.respond([user])
    assert "Отменил" in answer and "план продажи" in answer
    assert plans.get(settings.sandbox_account_id, plan.id).status == "dismissed"
    assert plans.get(other_scope.account_id, other_scope.id).status == "new"
    assert [event["id"] for event in agent.closed_plans] == [plan.id]
    stored = BasketStore(settings.basket_path).get()
    assert stored.request_id == basket.request_id and stored.status == "cancelled"


@pytest.mark.asyncio
async def test_chat_ack_and_status_use_only_the_saved_draft_in_scope(tmp_path):
    from bond_agent.chat_focus import ChatFocus
    from test_trade_intent_routes import make_agent

    agent = make_agent(tmp_path)
    orders = agent.local_tools.order_store
    order = orders.save_pending({
        "account_id": agent.settings.sandbox_account_id, "instrument_id": "SU26241RMFS8_TQOB",
        "instrument_name": "ОФЗ 26241", "quantity": 1, "direction": "ORDER_DIRECTION_SELL",
        "order_type": "ORDER_TYPE_MARKET", "rationale": "Черновик продажи",
    })
    agent.chat_focus = ChatFocus.load(agent.settings)
    agent.chat_focus.remember_draft("order", order.request_id)
    ack = await agent.respond([{"role": "user", "content": "Да, цену увидел."}])
    assert "черновик" in ack and "Подтвердить" in ack
    assert orders.get().status == "pending"

    previous = vars(agent.chat_focus)
    agent.settings = agent.settings.model_copy(update={"sandbox_account_id": "another-account"})
    agent.chat_focus = ChatFocus.load(agent.settings, previous)
    status = await agent.respond([{"role": "user", "content": "Она уже отправлена или пока только черновик?"}])
    assert agent.chat_focus.draft_id is None and "нет связанной заявки" in status
    await agent.respond([{"role": "user", "content": "Нет, ничего не продавай."}])
    assert orders.get().status == "pending"


def test_read_requests_distinguish_inclusive_quote_from_dated_accruals():
    assert not requested_reads("Покажи котировку ОФЗ 26241 и сколько она стоит с НКД.")
    assert requested_reads("А НКД по ней на сегодня какой? Нужна цифра для 1 декабря 2026 года.") == {"bond_accrued"}


@pytest.mark.asyncio
async def test_active_orders_empty_list_does_not_claim_historical_order_state():
    import json
    from bond_agent.chat_order_history import active_orders

    gateway = SimpleNamespace(call=AsyncMock(return_value=json.dumps({
        "content": [{"type": "text", "text": '{"orders": []}'}],
    })))
    assert await active_orders(gateway) == "По данным T‑Invest, на выбранном счёте сейчас нет активных заявок."
    gateway.call.assert_awaited_once_with("invest_get_orders", {})

@pytest.mark.parametrize(("question", "expected"), [
    ("У меня всего 19 рублей. Получится что-нибудь купить?", Decimal("19")),
    ("Хватит ли 2,5 тысячи рублей, чтобы купить что-нибудь?", Decimal("2500")),
    ("Купи что-то на 19 рублей", None),
    ("Можно ли купить ОФЗ 26241 на 19 рублей?", None),
])
def test_affordability_question_is_separate_from_order(question, expected):
    from bond_agent.chat_answers import affordability_budget
    assert affordability_budget(question) == expected

@pytest.mark.asyncio
async def test_feasibility_answer_cannot_write_or_replace_a_pending_basket(tmp_path, monkeypatch):
    from bond_agent.declaration import InvestmentDeclaration
    from test_trade_intent_routes import Gateway, make_agent, saved_basket
    from bond_agent import agent as agent_module

    agent = make_agent(tmp_path)
    basket = saved_basket(agent, status="pending")
    before = agent.settings.basket_path.read_bytes()
    agent.local_tools.store._write(InvestmentDeclaration(confirmed=True, max_issuer_share_pct=100))
    monkeypatch.setattr(agent_module, "TInvestMCPGateway", Gateway)
    calculate = AsyncMock(return_value=("result", basket, {"title": "test"}, "next"))
    monkeypatch.setattr(agent_module, "build_portfolio", calculate)
    answer = await agent.respond([{"role": "user", "content": "У меня 100000 рублей. Получится что-нибудь купить?"}])
    assert "можно купить" in answer and calculate.await_args.kwargs["criteria"]["budget_rub"] == "100000"
    assert agent.settings.basket_path.read_bytes() == before and agent.last_suggestion is None


@pytest.mark.asyncio
async def test_account_overview_answers_in_one_line_and_lists_holdings_like_the_home_card(monkeypatch):
    from bond_agent import monitor
    from bond_agent.chat_answers import account_overview

    assert is_account_overview_request("Что у меня в портфеле?")
    holdings = [
        Holding("u1", "А101 БО-001Р-02", "RU000A10DZU7_TQCB", 1, Decimal("1009.15"), accrued=Decimal("7.45"),
                gain=Decimal("-0.2"), cost=Decimal("1001.9")),
        Holding("u2", "Авто Финанс Банк БО-001Р-19", "", 2, Decimal("959.51"), accrued=Decimal("6.61")),
    ]
    monkeypatch.setattr(monitor, "read_account", AsyncMock(return_value=Account("account", Decimal("35.46"), holdings)))
    answer, table = await account_overview(SimpleNamespace(sandbox_account_id="account"))

    assert answer == "В портфеле 2 выпуска на 2 928,17 ₽ с накопленным купоном. Свободно 35,46 ₽."
    assert "\n" not in answer
    assert table["columns"] == ["Выпуск", "Штук", "Цена за штуку, ₽", "Стоимость с НКД", "Доход, ₽", "Доход, %"]
    # Крупнейшая позиция первой; у бумаги без данных о доходе ячейки дохода пустые, а не ноль.
    assert table["rows"] == [
        ["Авто Финанс Банк БО-001Р-19", "2", "952.90", "1 919,02 ₽", "", ""],
        ["А101 БО-001Р-02", "1", "1001.70", "1 009,15 ₽", "-0.20", "-0.02"],
    ]
    assert table["instrument_ids"] == [None, "RU000A10DZU7_TQCB"]


@pytest.mark.asyncio
async def test_account_overview_without_bonds_has_no_table(monkeypatch):
    from bond_agent import monitor
    from bond_agent.chat_answers import account_overview

    monkeypatch.setattr(monitor, "read_account", AsyncMock(return_value=Account("account", Decimal("100000.87"), [])))
    answer, table = await account_overview(SimpleNamespace(sandbox_account_id="account"))
    assert answer == "Облигаций на счёте нет. Свободно 100 000,87 ₽."
    assert table is None


def test_portfolio_coupon_questions_are_answered_by_code_not_by_the_model():
    from bond_agent.chat_answers import is_payout_calendar_request

    for text in ("Когда придут купоны", "Когда придут купоны?", "Ближайшие выплаты", "Когда мне придёт купон по моим облигациям?",
                 "Покажи календарь купонов", "График выплат по портфелю", "Какие купоны меня ждут?"):
        assert is_payout_calendar_request(text), text
    # Один выпуск, налог и НКД — другие ответы.
    for text in ("Когда придёт купон по ОФЗ 26238?", "Когда придут купоны по Селигдару?", "Какой налог удержат с купонов?",
                 "Какой накопленный купон у моих облигаций?", "Что у меня в портфеле?", "Купи облигации с ежемесячным купоном"):
        assert not is_payout_calendar_request(text), text


@pytest.mark.asyncio
async def test_payout_overview_answers_in_one_line_and_lists_coupons_by_date(monkeypatch):
    from bond_agent import monitor, portfolio_commands
    from bond_agent.chat_answers import payout_overview

    holdings = [
        Holding("u1", "Селигдар 001Р-03", "RU000A10B933_TQCB", 2, Decimal("1031.2")),
        Holding("u2", "ОФЗ 26242", "SU26242RMFS6_TQOB", 1, Decimal("905")),
        Holding("u3", "ВИС ФИНАНС БО П09", "", 1, Decimal("1004")),
    ]
    monkeypatch.setattr(monitor, "read_account", AsyncMock(return_value=Account("account", Decimal("99"), holdings)))
    asked = []

    async def schedule(settings, service, method, payload):
        asked.append((service, method, payload["instrumentId"], payload["from"], payload["to"]))
        if payload["instrumentId"] == "u1":
            return {"events": [
                {"couponDate": "2026-12-20T00:00:00Z", "couponNumber": 7, "payOneBond": {"units": "17", "nano": 260000000, "currency": "rub"}},
                {"couponDate": "2027-01-19T00:00:00Z", "couponNumber": 8, "payOneBond": {"units": "17", "nano": 260000000, "currency": "rub"}},
                {"couponDate": "2027-06-01T00:00:00Z", "couponNumber": 12, "payOneBond": {"units": "17", "currency": "rub"}},
            ]}
        if payload["instrumentId"] == "u2":
            return {"events": [{"couponDate": "2026-12-09T00:00:00Z", "couponNumber": 3, "payOneBond": {"units": "44", "nano": 880000000, "currency": "rub"}}]}
        raise RuntimeError("broker timeout")

    monkeypatch.setattr(portfolio_commands, "read", schedule)
    answer, table = await payout_overview(SimpleNamespace(sandbox_account_id="account"), today=date(2026, 12, 4))

    assert answer == ("За 90 дней — 3 купона на 113,92 ₽ до налога. Ближайший — 09.12.2026. "
                      "График недоступен для: ВИС ФИНАНС БО П09.")
    assert {row[2] for row in asked} == {"u1", "u2", "u3"}
    assert asked[0][3:] == ("2026-12-04T00:00:00Z", "2027-03-03T23:59:59Z")
    assert table["title"] == "Ближайшие купоны"
    assert table["columns"] == ["Выпуск", "Дата выплаты", "Штук", "Сумма, ₽"]
    # Сумма — по текущему количеству бумаг; выплата за горизонтом в список не попадает.
    assert table["rows"] == [
        ["ОФЗ 26242", "09.12.2026", "1", "44.88"],
        ["Селигдар 001Р-03", "20.12.2026", "2", "34.52"],
        ["Селигдар 001Р-03", "19.01.2027", "2", "34.52"],
    ]
    assert table["instrument_ids"] == ["SU26242RMFS6_TQOB", "RU000A10B933_TQCB", "RU000A10B933_TQCB"]


@pytest.mark.asyncio
async def test_payout_overview_without_bonds_or_coupons_has_no_table(monkeypatch):
    from bond_agent import monitor, portfolio_commands
    from bond_agent.chat_answers import payout_overview

    settings = SimpleNamespace(sandbox_account_id="account")
    monkeypatch.setattr(monitor, "read_account", AsyncMock(return_value=Account("account", Decimal("100"), [])))
    assert await payout_overview(settings) == ("Облигаций на счёте нет, поэтому купонов пока не будет.", None)

    holding = Holding("u1", "ОФЗ 26242", "SU26242RMFS6_TQOB", 1, Decimal("905"))
    monkeypatch.setattr(monitor, "read_account", AsyncMock(return_value=Account("account", Decimal("100"), [holding])))
    monkeypatch.setattr(portfolio_commands, "read", AsyncMock(return_value={"events": []}))
    assert await payout_overview(settings, today=date(2026, 12, 4)) == (
        "В ближайшие 90 дней купонов по вашим облигациям нет.", None)
    monkeypatch.setattr(portfolio_commands, "read", AsyncMock(side_effect=RuntimeError("down")))
    assert await payout_overview(settings, today=date(2026, 12, 4)) == (
        "Не удалось получить графики купонов. Повторите запрос позже.", None)


@pytest.mark.asyncio
@pytest.mark.parametrize("question", ["Когда придут купоны", "Ближайшие выплаты"])
async def test_agent_answers_coupon_question_with_a_table_and_without_the_model(tmp_path, monkeypatch, question):
    from test_trade_intent_routes import make_agent
    from bond_agent import chat_answers

    agent = make_agent(tmp_path)
    table = {"title": "Ближайшие купоны", "columns": ["Выпуск", "Дата выплаты", "Штук", "Сумма, ₽"],
             "rows": [["ОФЗ 26242", "09.12.2026", "1", "44.88"]], "instrument_ids": ["SU26242RMFS6_TQOB"]}
    monkeypatch.setattr(chat_answers, "payout_overview", AsyncMock(return_value=("За 90 дней — 1 купон.", table)))
    monkeypatch.setattr(agent, "_completion_with_fallbacks", AsyncMock(side_effect=AssertionError("model was called")))
    published = []
    call = agent.local_tools.call
    monkeypatch.setattr(agent.local_tools, "call", lambda name, args: (published.append((name, args)), call(name, args))[1])

    assert await agent.respond([{"role": "user", "content": question}]) == "За 90 дней — 1 купон."
    assert [(name, args["title"]) for name, args in published] == [("publish_table", "Ближайшие купоны")]

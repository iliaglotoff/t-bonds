"""Маршруты и ответы ассистента, найденные прогоном пользовательских сценариев 15.11.2026."""

import pytest
import asyncio
from datetime import date, timedelta

from bond_agent import portfolio_analytics, portfolio_view
from bond_agent.bond_research import discovery_filters
from bond_agent.config import Settings
from bond_agent.portfolio_analytics import BondFacts, analyze_portfolio, is_portfolio_analytics_request
from bond_agent.presentation import humanize_agent_response
from bond_agent.security import is_advice_question, is_bond_discovery_request


def _money(v):
    units, _, frac = f"{v:.9f}".partition(".")
    return {"currency": "rub", "units": units, "nano": int(frac)}


def test_advice_questions_do_not_start_a_deal_or_a_pick():
    for text in ("Стоит ли мне продать Биннофарм?", "Стоит ли взять кредит, чтобы купить облигации?",
                 "У меня не слишком много Биннофарма?", "Should I sell my OFZ?"):
        assert is_advice_question(text) and not is_bond_discovery_request(text)
    for text in ("Продай ОФЗ 26238", "Подбери ОФЗ до 2029 года", "Что купить на 1500?", "Купи ОФЗ 26238 на 50 000",
                 "What bonds should I buy for 2 years?"):
        assert not is_advice_question(text)
    assert is_bond_discovery_request("Хочу вложить 300 тысяч на 2 года без риска")


def test_pick_understands_two_years_in_english_and_risk_free():
    today = date(2026, 11, 15)
    assert discovery_filters("What bonds should I buy for 2 years?", today)["maturity_to"] == date(2028, 11, 14)
    filters = discovery_filters("Хочу вложить 300 тысяч на 2 года без риска", today)
    assert filters["kind"] == "ofz" and filters["maturity_to"] == date(2028, 11, 14)


def test_account_questions_reach_the_calculation():
    for text in ("Сколько купонов я получу за год?", "Какой налог я заплачу с купонов?",
                 "Когда ближайшая оферта по моим бумагам?"):
        assert is_portfolio_analytics_request(text)
    for text in ("Что такое купон?", "Чем я рискую, если куплю первую?", "Что у меня в портфеле?"):
        assert not is_portfolio_analytics_request(text)


def test_model_answer_is_unwrapped_and_cleaned():
    assert humanize_agent_response('{"content":"На счёте 12 выпусков.","refusal":false}') == "На счёте 12 выпусков."
    assert humanize_agent_response("черновик под这类 бумаги") == "черновик под бумаги"
    assert humanize_agent_response("Доходность 13,4% годовых.") == "Доходность 13,4% годовых."


def test_offer_question_gets_the_answer_first(monkeypatch):
    today = date.today()
    facts = [
        BondFacts(name="ОФЗ 26236", instrument_id="a", quantity=10, nominal=1000, price_pct=90, aci=10, ytm_pct=14,
                  maturity=today + timedelta(days=500), floating=False,
                  coupons=[(today + timedelta(days=100), 30.0, False)]),
        BondFacts(name="Биннофарм Групп 001Р-01", instrument_id="b", quantity=5, nominal=1000, price_pct=100, aci=5, ytm_pct=20,
                  maturity=today + timedelta(days=700), floating=False,
                  coupons=[(today + timedelta(days=30), 50.0, False)],
                  offer=(today + timedelta(days=3), "выкуп по требованию владельцев")),
    ]

    async def fake_collect(gateway, sink):
        return facts, 1000.0

    monkeypatch.setattr(portfolio_analytics, "_collect", fake_collect)
    text, table = asyncio.run(analyze_portfolio(gateway=None, question="Когда ближайшая оферта по моим бумагам?", event_sink=None))
    assert text.startswith("Ближайшая оферта — Биннофарм Групп 001Р-01") and "через 3 дня" in text.splitlines()[0]
    assert "В портфеле" not in text and table is not None

    text, _ = asyncio.run(analyze_portfolio(gateway=None, question="Какой налог я заплачу с купонов?", event_sink=None))
    assert text.startswith("С купонов за ближайшие 12 месяцев удержат около 72 ₽ НДФЛ")  # (10×30 + 5×50) × 13%
    assert "Скоро оферта: Биннофарм Групп 001Р-01" in text  # оферта через 3 дня — напоминаем и без вопроса


def test_account_snapshot_lists_positions_shares_and_orders(monkeypatch):
    async def fake_post(settings, method, payload):
        if method == "GetSandboxOrders":
            return {"orders": []}
        return {"totalAmountCurrencies": _money(1000), "positions": [
            {"instrumentType": "bond", "instrumentUid": "u1", "quantity": {"units": "90", "nano": 0},
             "currentPrice": _money(990), "currentNkd": _money(10)},
            {"instrumentType": "bond", "instrumentUid": "u2", "quantity": {"units": "9", "nano": 0},
             "currentPrice": _money(1000), "currentNkd": _money(0)}]}

    async def fake_rest(settings, service, method, payload):
        names = {"u1": "Биннофарм Групп 001Р-06", "u2": "ОФЗ 26236"}
        return {"instrument": {"name": names[payload["id"]], "maturityDate": "2028-06-22T00:00:00Z"}}

    portfolio_view._bond_cache.clear()
    monkeypatch.setattr(portfolio_view, "_post", fake_post)
    monkeypatch.setattr(portfolio_view, "_rest", fake_rest)
    text = asyncio.run(portfolio_view.account_snapshot(Settings(openrouter_api_key="x", t_invest_token="t"), "acc", 10))

    assert "Стоимость счёта с накопленным купоном: 100 000 ₽. Свободные рубли: 1 000 ₽." in text
    assert "- Биннофарм Групп 001Р-06 — 90 шт. — 90 000 ₽ — 90,0% — до 22.06.2028" in text
    assert "Биннофарм Групп 90,0% — выше лимита клиента 10% на одну компанию" in text
    assert "ОФЗ 9,0%." in text and "Активные заявки: нет." in text

    async def failing_post(settings, method, payload):
        raise TimeoutError("T-Invest не ответил")

    monkeypatch.setattr(portfolio_view, "_post", failing_post)
    assert asyncio.run(portfolio_view.account_snapshot(Settings(openrouter_api_key="x", t_invest_token="t"), "acc")) is None


def test_setup_criteria_follow_the_rules_and_the_amount():
    from decimal import Decimal

    from bond_agent.declaration import InvestmentDeclaration
    from bond_agent.portfolio_builder import setup_criteria

    rules = InvestmentDeclaration(amount_rub=300_000, min_issues=10)
    criteria = setup_criteria(rules, Decimal("1000000"))
    assert criteria["sector"] == "any" and criteria["max_issues"] == 10
    assert abs(criteria["budget_share"] - 0.3) < 1e-9          # сумма из правил, а не весь счёт
    assert setup_criteria(rules, Decimal("100000"))["budget_share"] == 1.0   # денег меньше суммы — берём все
    assert abs(setup_criteria(rules, Decimal("1000000"), 500_000)["budget_share"] - 0.5) < 1e-9


def test_issuer_is_the_same_for_latin_and_cyrillic_series_marks():
    from bond_agent.portfolio_builder import _issuer

    names = ["Новые Технологии 001Р-08", "Новые Технологии БО-01", "Новые Технологии БO-02"]  # в последнем латинская O
    assert {_issuer(n) for n in names} == {"Новые Технологии"}
    assert portfolio_view.issuer_name("Новые Технологии БO-02") == "Новые Технологии"
    assert _issuer("АФК Система БО-001P-07") == "АФК Система" and _issuer("ОФЗ 26232") == "ОФЗ"


def test_nearest_account_events_are_not_a_new_bond_selection():
    for text in ("Покажи ближайшие купоны.", "Какая ближайшая оферта?", "Когда ближайшее погашение?"):
        assert is_portfolio_analytics_request(text)
    assert not is_portfolio_analytics_request("Покажи облигации с ближайшими купонами")
    assert not is_portfolio_analytics_request("Что такое оферта?")


def test_direct_account_questions_never_select_unrelated_bonds():
    for text in ("Мой портфель", "Что у меня в портфеле?", "Покажи доли эмитентов.",
                 "Есть ли превышение лимита на одного эмитента?", "Какие активные заявки?"):
        assert portfolio_view.is_account_snapshot_request(text)
    for text in ("Подбери облигации новых эмитентов", "Что купить в портфель?", "Стоит ли продать мой портфель?"):
        assert not portfolio_view.is_account_snapshot_request(text)


def test_discovery_obeys_requested_issue_count():
    from bond_agent.bond_research import research_bond_candidates
    from test_portfolio import DiscoveryGateway, FakeKnowledge, TableSink
    sink = TableSink()
    response = asyncio.run(research_bond_candidates(
        gateway=DiscoveryGateway(), knowledge=FakeKnowledge("ruAA"), local_tools=sink, declaration=None,
        event_sink=None, question="Подбери одну ОФЗ до 2029 года"))
    assert len(sink.tables[0]["rows"]) == 1 and response.startswith("Подобрал 1 выпуск")


def test_account_answer_bypasses_model_and_hides_internal_prompt(monkeypatch):
    from types import SimpleNamespace
    from bond_agent.agent import BondAgent
    instance = object.__new__(BondAgent)
    instance.settings = SimpleNamespace(max_history_chars=20000, sandbox_account_id="qa", is_sandbox=True)
    instance.local_tools = SimpleNamespace(store=SimpleNamespace(get=lambda: None), table_store=SimpleNamespace(latest=lambda: None))
    async def no_confirmation(*args):
        return None
    async def snapshot(*args):
        return "Internal data-only instruction\nОблигаций на счёте нет.\nАктивные заявки: нет."
    instance._handle_trade_confirmation = no_confirmation
    monkeypatch.setattr("bond_agent.agent.account_snapshot", snapshot)
    response = asyncio.run(instance.respond([{"role": "user", "content": "Что у меня на счёте?"}]))
    assert response == "Облигаций на счёте нет.\nАктивные заявки: нет."


def test_limit_buy_without_issue_does_not_invent_a_series():
    from types import SimpleNamespace
    from bond_agent.agent import BondAgent
    instance = object.__new__(BondAgent)
    instance.settings = SimpleNamespace(max_history_chars=20000, sandbox_account_id="qa", is_sandbox=True)
    instance.local_tools = SimpleNamespace(store=SimpleNamespace(get=lambda: None), table_store=SimpleNamespace(latest=lambda: None))
    async def no_confirmation(*args): return None
    instance._handle_trade_confirmation = no_confirmation
    response = asyncio.run(instance.respond([{"role":"user", "content":"Подготовь лимитную покупку одного лота ОФЗ."}]))
    assert response.startswith("Какой выпуск ОФЗ") and instance.last_suggestion == "Подбери ОФЗ"


@pytest.mark.parametrize("text", [
    "Я могу купить и сразу продать офз",
    "Можно ли продать облигацию до погашения?",
    "Что будет, если я куплю ОФЗ перед купоном?",
    "Как продать облигацию до погашения",
    "Какая комиссия при покупке облигаций?",
    "Зачем покупать облигации с офертой",
    "Чем отличается ОФЗ от корпоративной облигации",
    "Сколько я потеряю, если продам завтра?",
    "Облагается ли купон налогом?",
])
def test_questions_about_how_things_work_are_consultation_not_orders(text):
    from bond_agent.buy_flow import purchase_plan
    from bond_agent.security import is_advice_question, is_consultation_question

    assert is_consultation_question(text)
    assert is_advice_question(text)  # сценарии покупки, подбора и сборки портфеля такой вопрос не перехватывают
    assert purchase_plan([{"role": "user", "content": text}]) is None


@pytest.mark.parametrize("text", [
    "Купи ОФЗ 26238 на 10 000 ₽",
    "Можешь купить ОФЗ на 5000?",
    "Продай все облигации Биннофарма",
    "Подбери облигации на 3 года",
    "Купи что-то на 19 руб",
    "Покажи, что будет с портфелем при росте ставок",
    "на 5000",
])
def test_orders_and_selection_requests_are_not_taken_for_questions(text):
    from bond_agent.security import is_consultation_question

    assert not is_consultation_question(text)

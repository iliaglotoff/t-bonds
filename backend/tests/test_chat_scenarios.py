"""Регрессии из прогона 40 чат-сценариев: роутинг, расчёты по счёту, поручения и суммы."""
import asyncio
from datetime import date, timedelta
from decimal import Decimal

import pytest

from bond_agent import portfolio_analytics as pa
from bond_agent.bond_card import ytm
from bond_agent.buy_flow import purchase_plan
from bond_agent.chat_answers import _targets, is_compare_request, is_quote_request
from bond_agent.instructions import parse_instruction
from bond_agent.portfolio_analytics import BondFacts, is_issuer_share_request, is_portfolio_analytics_request
from bond_agent.purchase import _amount
from bond_agent.security import is_yield_ranking_request

TODAY = date.today()


@pytest.mark.parametrize("text", ["Покажи текущие котировки по моим облигациям", "Какая цена ОФЗ 26238 сейчас?",
                                  "Сколько стоит ХК Новотранс 001P-03?", "Покажи стакан по ОФЗ 26254"])
def test_quote_questions_go_to_quotes(text):
    assert is_quote_request(text)


@pytest.mark.parametrize("text", ["Почему падает цена облигаций?", "Купи ОФЗ 26238 по текущей цене", "Сколько стоит мой портфель?",
                                  "Продай по цене 98%", "От чего зависит цена облигации?"])
def test_quote_does_not_steal_other_questions(text):
    assert not is_quote_request(text)


def test_compare_finds_both_issues():
    assert is_compare_request("Сравни ОФЗ 26238 и ОФЗ 26254")
    assert _targets("Сравни ОФЗ 26238 и ОФЗ 26254") == ["ОФЗ 26238", "ОФЗ 26254"]
    assert not is_compare_request("Сравни доходность и риск")


@pytest.mark.parametrize("text,expected", [
    ("Покажи доли эмитентов", True), ("Есть ли у меня превышение лимита на одного эмитента?", True),
    ("Поменяй максимальную долю на эмитента на 5%", False), ("Покажи котировки", False)])
def test_issuer_share_questions(text, expected):
    assert is_issuer_share_request(text) is expected


@pytest.mark.parametrize("text", ["Какие ОФЗ сейчас самые доходные?", "Покажи топ-5 облигаций по доходности"])
def test_yield_ranking_intent(text):
    assert is_yield_ranking_request(text)


def test_ranking_is_not_a_purchase_or_own_portfolio():
    assert not is_yield_ranking_request("Купи 1 облигацию самой доходной ОФЗ")
    assert not is_yield_ranking_request("Какая самая доходная бумага в моём портфеле?")


def bond(name, value_pct, ytm_pct, maturity_days, offer_days=None, issuer_call=True):
    b = BondFacts(name=name, instrument_id=name, quantity=10, nominal=1000, price_pct=value_pct, aci=0,
                  ytm_pct=ytm_pct, maturity=TODAY + timedelta(days=maturity_days), floating=False)
    if offer_days:
        b.offer = (TODAY + timedelta(days=offer_days), "досрочное погашение по решению эмитента")
        b.issuer_call = issuer_call
    return b


@pytest.fixture
def facts(monkeypatch):
    items = [bond("ОФЗ 26207", 100, 15.0, 75), bond("Автодор ГК БО-005Р-16", 100, 17.0, 122),
             bond("РЕСО-Лизинг БО-П-08", 100, 18.0, 1500, offer_days=24), bond("ХК Новотранс 001P-03", 50, 22.0, 340)]

    async def collect(gateway, sink):
        return items, 1000.0

    monkeypatch.setattr(pa, "_collect", collect)
    return items


def ask(question):
    text, _ = asyncio.run(pa.analyze_portfolio(gateway=None, question=question, event_sink=None))
    return text


def test_nearest_maturity_is_the_earliest_redemption(facts):
    text = ask("Когда ближайшее погашение?")
    assert text.startswith("Ближайшее погашение — ОФЗ 26207")


def test_portfolio_yield_is_weighted_ytm(facts):
    assert is_portfolio_analytics_request("Какая доходность у моего портфеля?")
    assert "Доходность портфеля к погашению — 17,4% годовых" in ask("Какая доходность у моего портфеля?")


def test_riskiest_bond_is_widest_spread_to_ofz(facts):
    text = ask("Какая бумага в портфеле самая рискованная?")
    assert text.startswith("Самая рискованная по оценке рынка — ХК Новотранс 001P-03") and "7,0 п.п. выше ОФЗ" in text


def test_issuer_shares_respect_limit_and_skip_ofz(facts):
    text, table = asyncio.run(pa.issuer_shares(gateway=None, limit_pct=10, event_sink=None))
    assert text.startswith("Лимит 10% на одну компанию превышен")
    assert "ОФЗ — " in text and table["rows"][0][0] in {"ОФЗ (государство)", "Автодор ГК", "РЕСО-Лизинг"}


def test_reminder_and_issuer_limit_instructions():
    reminder = parse_instruction("Напомни 25 декабря пополнить счёт на 20 000 ₽", today=date(2026, 11, 20))
    assert (reminder.kind, reminder.due_date, reminder.amount_rub) == ("deadline", "2026-12-25", 20000.0)
    assert reminder.text == "25.12.2026: пополнить счёт на 20 000 ₽"
    limit = parse_instruction("Поменяй максимальную долю на эмитента на 5%")
    assert (limit.kind, limit.raw) == ("issuer_limit", "5")


def test_millions_are_parsed():
    assert _amount("купи облигации на 10 миллионов") == (Decimal(10_000_000), None)
    assert _amount("на 2 млрд") == (Decimal(2_000_000_000), None)


def test_all_free_money_needs_no_amount_question():
    profile = type("P", (), {"confirmed": True})()
    plan = purchase_plan([{"role": "user", "content": "Купи облигации на все свободные деньги"}], profile)
    assert plan.question is None and plan.criteria["budget_share"] == 1.0 and "budget_rub" not in plan.criteria


def test_computed_ytm_matches_par_bond():
    flows = [(TODAY + timedelta(days=365 * k), 100.0) for k in (1, 2, 3)] + [(TODAY + timedelta(days=365 * 3), 1000.0)]
    assert ytm(1000.0, flows, TODAY) == pytest.approx(10.0, abs=0.05)


def test_rate_question_is_not_a_quote():
    assert not is_quote_request("Как ключевая ставка влияет на цену облигаций?")


def test_reminder_reply_reads_as_reminder():
    from bond_agent.instructions import reply_text
    draft = parse_instruction("Напомни 25 декабря пополнить счёт на 20 000 ₽", today=date(2026, 11, 20))
    assert reply_text(draft).startswith("Поставлю напоминание на 25.12.2026: пополнить счёт на 20 000 ₽.")


def test_million_amount_is_not_a_bond_name():
    from bond_agent.purchase import name_query
    assert "миллион" not in name_query("купи облигации на 10 миллионов")


@pytest.mark.parametrize("text", ["Какой налог удержат с купонов?", "Какая ставка НДФЛ по облигациям?", "Налог с купонов ОФЗ такой же, как у компаний?"])
def test_general_tax_question_gets_both_rates(text):
    from bond_agent.chat_answers import TAX_ANSWER, is_tax_question
    assert is_tax_question(text)
    assert "13%" in TAX_ANSWER and "15%" in TAX_ANSWER and "2,4 млн ₽" in TAX_ANSWER


@pytest.mark.parametrize("text", ["Какой налог я заплачу с купонов?", "Сколько налога удержат по моему портфелю?",
                                  "Как уменьшить налог на купоны через ИИС?"])
def test_personal_or_other_tax_questions_go_elsewhere(text):
    from bond_agent.chat_answers import is_tax_question
    assert not is_tax_question(text)


def test_upcoming_coupon_dates_and_totals_are_different_questions(facts):
    date1 = TODAY + timedelta(days=12)
    date2 = TODAY + timedelta(days=20)
    facts[0].coupons = [(date2, 35.0, False)]
    facts[1].unknown_coupon_dates = [date1]
    calendar = ask("Покажи ближайшие купоны.")
    assert calendar.index(date1.strftime("%d.%m.%Y")) < calendar.index(date2.strftime("%d.%m.%Y"))
    assert "сумма пока неизвестна" in calendar and "350 ₽ до налога" in calendar
    assert "Ближайшие купоны:" not in ask("Сколько купонов за ближайшие 12 месяцев?")


def test_account_calendar_answers_both_questions(facts):
    calendar = ask("Какие оферты и погашения ближайшие в моём портфеле?")
    assert "Ближайшее погашение" in calendar and "Ближайшая оферта" in calendar


def test_growth_of_rates_routes_to_computed_sensitivity(facts):
    question = "Что будет с портфелем при росте ставок на 1 п.п.?"
    assert pa.ANALYTICS_TOPIC.search(question)
    assert "при росте на 1 п.п." in ask(question)

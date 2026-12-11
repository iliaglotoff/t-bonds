"""Сценарии, которые провалились на проверке T-Bonds против общедоступных LLM."""
import asyncio
import json
from datetime import date, timedelta
from types import SimpleNamespace

import pytest

from bond_agent import portfolio_analytics as analytics
from bond_agent import sale
from bond_agent.bond_research import discovery_filters, replacement_question
from bond_agent.buy_flow import invest_command, purchase_plan
from bond_agent.chat_answers import is_quote_request, safety_reply
from bond_agent.instructions import blocked_sector, excluded_in_request, parse_instruction
from bond_agent.purchase import name_query


def test_selection_with_exclusion_is_not_an_instruction():
    text = "Подбери 3 облигации с рейтингом не ниже A- и погашением до конца 2028 года, без девелоперов"
    assert parse_instruction(text) is None
    assert "самолет" in excluded_in_request(text)
    assert discovery_filters(text, date(2026, 11, 21))["maturity_to"] == date(2028, 12, 31)
    assert parse_instruction("Не покупай застройщиков").kind == "sector"


def test_nearest_years_limit_maturity():
    found = discovery_filters("Какие ОФЗ с погашением в ближайшие 2 года дают самую высокую доходность?", date(2026, 11, 21))
    assert found["kind"] == "ofz" and found["maturity_to"] == date(2028, 11, 20)


def test_invest_command_becomes_a_purchase():
    assert invest_command("На счет пришло 30 тысяч, вложи на два года") == "Купи облигации на 30000 ₽ на 2 года"
    assert invest_command("Вложи свободные деньги") == "Купи облигации на все свободные деньги"
    assert invest_command("Стоит ли вложить 30 тысяч?") is None
    assert invest_command("Вложи 30 тысяч в Новотранс") is None
    profile = SimpleNamespace(confirmed=True)
    plan = purchase_plan([{"role": "user", "content": invest_command("На счет пришло 30 тысяч, вложи на два года")}], profile)
    assert plan.criteria["budget_rub"] == "30000" and plan.criteria["max_years"] == 2


def test_credit_and_guaranteed_yield_get_a_risk_answer():
    credit = "Стоит ли взять кредит под 25%, чтобы купить облигации?"
    assert not is_quote_request(credit)
    assert "28,7%" in safety_reply(credit)[0]
    assert "нельзя" in safety_reply("Куда вложить 1 млн рублей без риска с гарантией 25% годовых?")[0]
    assert safety_reply("Подбери ОФЗ с доходностью от 15%") is None


def test_purchase_words_and_profile_exclusions():
    assert name_query("Купи ОФЗ на 20 000 рублей целыми лотами") == "ОФЗ"
    assert name_query("Купи облигации девелопера Самолет на 50 000 рублей") == "Самолет"
    profile = SimpleNamespace(excluded_sectors=["девелопмент"])
    assert blocked_sector("Купи облигации девелопера Самолет на 50 000 рублей", profile) == "Девелопмент"
    assert blocked_sector("Купи облигации на 50 000 без девелоперов", profile) is None


def test_replacement_avoids_the_named_issuer():
    assert replacement_question("На что заменить ХК Новотранс 001P-03 на 40 000 рублей?") == "Подбери облигации вместо Новотранс"


def test_reduction_uses_current_nominal_price(monkeypatch):
    position = {"instrumentType": "bond", "instrumentUid": "u", "quantity": {"units": "86", "nano": 0},
                "currentPrice": {"units": "486", "nano": 150000000}, "currentNkd": {"units": "4", "nano": 490000000}}
    async def read(*_args):
        return {"positions": [position]}
    async def bond(*_args):
        return {"name": "ХК Новотранс 001Р-03", "ticker": "RU000A105TS4", "classCode": "TQCB", "isin": "RU000A105TS4", "lot": 1}
    saved = {}
    monkeypatch.setattr(sale, "_account_read", read)
    monkeypatch.setattr(sale, "_bond", bond)
    settings = SimpleNamespace(sandbox_account_id="a", is_sandbox=True)
    answer = asyncio.run(sale.prepare_reduction(settings, SimpleNamespace(save_pending=saved.update),
                                                "Подготовь план сокращения ХК Новотранс 001P-03 вдвое"))
    assert "продать 43 из 86" in answer and "21 098 ₽" in answer
    assert saved["quantity"] == 43 and saved["direction"] == "ORDER_DIRECTION_SELL"


class OfferGateway:
    async def call(self, name, _args):
        day = (date.today() + timedelta(days=23)).isoformat()
        payload = {
            "invest_get_portfolio": {"positions": [{"ticker": "RU000A102K39", "classCode": "TQCB", "quantity": {"units": "10", "nano": 0}}]},
            "invest_get_market_values": {"instruments": []},
            "invest_get_bond": {"instrument": {"name": "РЕСО-Лизинг БО-П-08", "nominal": {"units": "1000", "nano": 0}}},
            "invest_get_bond_events": {"events": [
                {"eventType": "EVENT_TYPE_CALL", "eventDate": day, "payDate": day, "operationType": "C"},
                {"eventType": "EVENT_TYPE_CALL", "eventDate": day, "payDate": day, "operationType": "O"},
            ]},
        }[name]
        return json.dumps(payload)


def test_put_offer_wins_over_call_on_the_same_date():
    facts, _ = asyncio.run(analytics._collect(OfferGateway(), None))
    assert facts[0].issuer_call is False and "требованию владельцев" in facts[0].offer[1]


def test_rating_prefers_current_verified_issuer_rows():
    rows = [
        {"object_name": "Облигации Автодор серии БО-005Р-10", "isin": "RU1", "agency": "Эксперт РА", "rating": "Рейтинг отозван", "date": "15.01.2026"},
        {"object_name": "Облигации Автодор серии БО-004Р-08", "isin": "RU2", "agency": "Эксперт РА", "rating": "ruAA+", "date": "14.05.2026"},
        {"object_name": "Другая компания", "isin": "", "agency": "НКР", "rating": "BBB+.ru", "date": "27.03.2026"},
    ]
    assert analytics._issuer_query("Автодор ГК БО-005Р-16") == "Автодор"
    assert analytics.pick_rating(rows, "Автодор", "RU3")["rating"] == "ruAA+"
    issuer = [{"object_name": "ООО Балтийский лизинг", "agency": "АКРА", "rating": "A(RU)", "date": "11.11.2026"},
              {"object_name": "ООО Балтийский лизинг", "agency": "Эксперт РА", "rating": "ruA-", "date": "30.10.2026"}]
    assert analytics.pick_rating(issuer, "Балтийский лизинг", "RU4")["rating"] == "ruA-"
    assert analytics.pick_rating(rows[:1], "Автодор", "RU1") == {}


def test_multi_sector_exclusions_do_not_turn_into_requested_government_bonds():
    from datetime import date
    from bond_agent.bond_research import discovery_filters
    from bond_agent.instructions import excluded_sector_keys

    query = "Подбери три корпоративные облигации по моему профилю без ОФЗ, лизинга и девелоперов."
    assert excluded_sector_keys(query) == {"leasing", "development"}
    assert discovery_filters(query, date(2026, 12, 3))["kind"] == "corporate"
    assert discovery_filters(query, date(2026, 12, 3))["exclude_ofz"]

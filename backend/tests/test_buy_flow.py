import asyncio
from decimal import Decimal

import pytest

from bond_agent.buy_flow import purchase_plan
from bond_agent.declaration import InvestmentDeclaration
from bond_agent.purchase import _amount
from bond_agent.portfolio_builder import build_portfolio
from test_portfolio import FakeGateway, FakeKnowledge


def turn(role, text):
    return {"role": role, "content": text}


def advance(history, reply, profile=None):
    history.append(turn("user", reply))
    plan = purchase_plan(history, profile)
    if plan and plan.question:
        history.append(turn("assistant", plan.question))
    return plan


@pytest.mark.parametrize("text", ["купи на 20 тысяч облигаций", "купи облигаций на 20к", "купи облигации на 20 000 ₽"])
def test_money_before_bond_word_is_not_a_quantity(text):
    assert _amount(text) == (Decimal("20000"), None)
    plan = purchase_plan([turn("user", text)], InvestmentDeclaration(confirmed=True))
    assert plan.criteria["budget_rub"] == "20000"


def test_clarifications_recover_from_saved_chat_without_profile():
    history = []
    assert "на какую сумму" in advance(history, "купи облигации").question
    assert "только ОФЗ" in advance(history, "20 тысяч").question
    assert "на какой срок" in advance(history, "ОФЗ").question
    plan = advance(history, "на год")
    assert plan.question is None
    assert plan.criteria["budget_rub"] == "20000"
    assert plan.criteria["kind"] == "ofz"
    assert plan.criteria["max_years"] == 1


def test_named_purchase_asks_amount_then_resumes_resolver():
    history = []
    assert "на какую сумму" in advance(history, "Купи ОФЗ 26241").question
    plan = advance(history, "20 тысяч")
    assert not plan.question and plan.criteria is None
    assert "ОФЗ 26241" in plan.text and _amount(plan.text)[0] == 20000


def test_large_explicit_quantity_is_not_mistaken_for_a_missing_budget():
    from bond_agent.purchase import _pieces, name_query
    text = "Купи 1000000 штук ОФЗ 26241"
    assert _pieces(text) == 1000000
    assert name_query(text) == "ОФЗ 26241"
    # The named issue resolver checks affordability; do not ask for a budget.
    assert purchase_plan([turn("user", text)]) is None


@pytest.mark.parametrize("text", ["Стоит ли купить облигации?", "Не покупай облигации", "Купи акции на 20000", "Что такое купон?", "Купи все на 20000", "Купи первую на 20000", "Повтори покупку"])
def test_does_not_steal_other_routes(text):
    assert purchase_plan([turn("user", text)]) is None


def test_unrelated_message_ends_clarification():
    history = []
    advance(history, "Купи облигации на 20000")
    assert advance(history, "Что у меня в портфеле?") is None
    history.append(turn("assistant", "В портфеле одна облигация."))
    assert advance(history, "ОФЗ") is None


def test_all_criteria_in_one_message_skip_questions():
    plan = purchase_plan([turn("user", "Купи ОФЗ на 20 тысяч на 2 года")])
    assert plan.criteria["budget_rub"] == "20000" and plan.criteria["max_years"] == 2


@pytest.mark.parametrize("budget,cash", [("20000", "1000000"), ("500", "1000000"), ("200000", "100000")])
def test_absolute_cap_is_never_raised_to_five_percent(budget, cash):
    text, basket, _, step = asyncio.run(build_portfolio(
        gateway=FakeGateway(cash), knowledge=FakeKnowledge("ruA-"), account_id="qa",
        criteria={"sector": "pharma", "budget_rub": budget}, event_sink=None, allow_closed=True,
    ))
    if Decimal(budget) > Decimal(cash):
        # Сумма больше свободных денег: корзину на меньшую сумму молча не собираем.
        assert basket is None and "не хватит" in text and step.startswith("Собери портфель на")
    elif basket:
        assert Decimal(str(basket.total_rub)) <= min(Decimal(budget), Decimal(cash) * Decimal(".985"))
        assert basket.budget_rub <= float(budget)
        assert basket.status == "pending"
    else:
        assert budget == "500"


@pytest.mark.parametrize("budget", ["0", "-1", "NaN", "Infinity", "1000000001"])
def test_invalid_absolute_budget_cannot_prepare_purchase(budget):
    _, basket, _, _ = asyncio.run(build_portfolio(
        gateway=FakeGateway(), knowledge=FakeKnowledge("ruA-"), account_id="qa",
        criteria={"budget_rub": budget}, event_sink=None,
    ))
    assert basket is None


def test_api_clarification_survives_new_session_and_prepares_one_pending_basket(client, monkeypatch):
    import mobile_api
    from bond_agent.agent import BondAgent
    from bond_agent.declaration import DeclarationStore
    from bond_agent.local_tools import LocalTools
    from bond_agent.orders import OrderProposalStore
    from bond_agent.table_artifacts import TableArtifactStore
    from test_mobile_api import _login

    headers = _login(client)
    context = mobile_api.ctx(headers["Authorization"])
    context.store.assign_sandbox_account(context.user.user_id, "qa-account")
    context.store.set_sandbox_account(context.user.user_id, "qa-account")

    class Gateway(FakeGateway):
        def __init__(self, *args):
            super().__init__("1000000")
        async def __aenter__(self):
            return self
        async def __aexit__(self, *args):
            pass

    def agent(settings):
        instance = object.__new__(BondAgent)
        instance.settings = settings
        instance.last_suggestion = None
        instance.last_instruction = None
        instance.local_tools = LocalTools(DeclarationStore(settings.declaration_path),
            OrderProposalStore(settings.order_proposal_path, settings.order_audit_path),
            TableArtifactStore(settings.table_artifacts_dir), settings.sandbox_account_id, "sandbox")
        instance.knowledge_tools = FakeKnowledge("ruA-")
        instance.knowledge_tools.remember_mcp_observation = lambda *args: None
        async def no_model(*args, **kwargs):
            raise AssertionError("Clarification must not call a model")
        instance._completion_with_fallbacks = no_model
        return instance

    async def no_brands(*args, **kwargs):
        return []
    async def no_attach(*args):
        return False
    monkeypatch.setattr(mobile_api, "BondAgent", agent)
    monkeypatch.setattr("bond_agent.agent.TInvestMCPGateway", Gateway)
    monkeypatch.setattr(mobile_api, "brands_for", no_brands)
    monkeypatch.setattr(mobile_api, "attach_basket_brands", no_attach)

    def ask(text):
        response = client.post("/v1/chat", headers=headers, json={"messages": [turn("user", text)]})
        assert response.status_code == 200, response.text
        data = response.json()
        assert not data["failed"], data["reply"]
        return data

    assert "на какую сумму" in ask("Купи облигации")["reply"]
    assert "только ОФЗ" in ask("20 тысяч")["reply"]
    # New login and a newly constructed agent on every HTTP request use persisted context.
    token = client.post("/v1/auth/login", json={"username": "demo_user", "password": "Demo-pass-123"}).json()["token"]
    headers = {"Authorization": f"Bearer {token}"}
    assert "на какой срок" in ask("Также облигации компаний")["reply"]
    result = ask("на 5 лет")
    assert result["basket"]["status"] == "pending"
    assert 0 < result["basket"]["total_rub"] <= 20000
    assert result["basket"]["budget_rub"] == 20000
    assert result["order"] is None
    assert "Подтвердить покупку" in result["reply"]
    assert len(result["context"]) == 8  # exactly one answer per user message


# Share the isolated API fixture; no external services or real orders.
from test_mobile_api import client


@pytest.mark.parametrize("text,amount", [
    ("Купи ОФЗ на 2 года на 20 тысяч", 20000),
    ("Купи на 20000, лучше на 15000", 15000),
    ("Купи на 20 корпоративных облигаций", 20),
    ("Купи на 20\u202f000 ₽", 20000),
    ("Купи на 20 тысяч облигаций на 2 года", 20000),
])
def test_money_parser_does_not_confuse_horizon_or_word_prefixes(text, amount):
    assert _amount(text)[0] == amount


@pytest.mark.parametrize("answer,years", [("2 года", 2), ("два года", 2), ("год", 1), ("18 месяцев", 1.5)])
def test_short_horizon_answer_finishes_pending_purchase(answer, years):
    history = []
    advance(history, "Купи ОФЗ на 20 тысяч")
    plan = advance(history, answer)
    assert plan.criteria["max_years"] == years and plan.criteria["budget_rub"] == "20000"


def test_ambiguous_yes_repeats_the_question_without_executing():
    history = []
    question = advance(history, "Купи облигации на 20000").question
    assert advance(history, "да").question == question


def test_explicit_corporate_choice_is_retained_until_horizon_answer():
    history = []
    advance(history, "Купи облигации на 20 тысяч")
    advance(history, "Только корпоративные")
    plan = advance(history, "2 года")
    assert plan.criteria["kind"] == "corporate"


def test_yes_does_not_poison_following_slot_answers():
    history = []
    advance(history, "Купи облигации на 20000")
    advance(history, "да")
    advance(history, "ОФЗ")
    plan = advance(history, "2 года")
    assert plan.criteria["kind"] == "ofz"


@pytest.mark.parametrize("kind", ["ofz", "corporate"])
def test_builder_respects_chosen_instrument_kind(kind):
    gateway = FakeGateway()
    gateway.catalog[0]["name"] = "ОФЗ 26238"
    _, basket, _, _ = asyncio.run(build_portfolio(
        gateway=gateway, knowledge=FakeKnowledge("ruA-"), account_id="qa",
        criteria={"sector": "any", "core": True, "budget_rub": "20000", "kind": kind},
        event_sink=None, allow_closed=True,
    ))
    assert basket and basket.legs
    assert all(leg.name.startswith("ОФЗ") == (kind == "ofz") for leg in basket.legs)


@pytest.mark.parametrize('text', [
    'У меня на счете 19 руб - купи на них что нибудь',
    'У меня на счёте осталось 19 рублей — купи на эти деньги что-нибудь',
    'На счету всего 19 ₽. Купи на них облигации',
    'Бюджет: 19 руб. Купи что-нибудь',
])
def test_stated_ruble_balance_is_a_budget_when_purchase_refers_to_it(text):
    from bond_agent.purchase import name_query, _refs_all
    assert _amount(text) == (Decimal('19'), None)
    assert name_query(text) == '' and not _refs_all(text)
    plan = purchase_plan([turn('user', text)], InvestmentDeclaration(confirmed=True))
    assert plan.question is None and plan.criteria['budget_rub'] == '19'


def test_explicit_budget_wins_over_mentioned_balance_without_confusing_issue_or_price():
    assert _amount('У меня на счете 19 руб — купи ОФЗ на 10 рублей') == (Decimal('10'), None)
    assert _amount('Купи ОФЗ 26241, цена 99 рублей') == (None, None)
    assert _amount('У меня на счете 19 руб. Купи ОФЗ 26241') == (None, None)
    assert _amount('Купи 19 облигаций ОФЗ 26241') == (None, None)
    assert _amount('На счете -19 руб — купи на них что-нибудь') == (None, None)


@pytest.mark.parametrize('selection', [
    'Подбери облигации по моему профилю', 'Подбери ОФЗ до 2029 года',
    'Найди корпоративные от AA', 'Самые доходные', 'Что у меня в портфеле?',
])
def test_fresh_selection_exits_even_an_already_polluted_clarification_chain(selection):
    from bond_agent.buy_flow import PREFIX
    history = [turn('user', 'У меня на счете 19 руб - купи на них что нибудь'),
               turn('assistant', PREFIX + 'на какую сумму подготовить «У меня счете 19 - них что нибудь»?')]
    for _ in range(3):
        history.append(turn('user', selection))
        assert purchase_plan(history, InvestmentDeclaration(confirmed=True)) is None
        # Replay history recorded by an older broken server too.
        history.append(turn('assistant', PREFIX + 'на какую сумму подготовить «У меня счете 19 Подбери моему профилю»?'))


def test_non_slot_reply_cannot_be_recovered_as_purchase_later():
    from bond_agent.buy_flow import PREFIX
    history = [turn('user', 'Купи облигации'), turn('assistant', PREFIX + 'на какую сумму подготовить покупку?'),
               turn('user', 'Подбери облигации по моему профилю'),
               turn('assistant', PREFIX + 'на какую сумму подготовить «Подбери»?'), turn('user', '20000')]
    assert purchase_plan(history) is None


def test_new_purchase_resets_pending_budget_and_horizon():
    history = []
    advance(history, 'Купи облигации на 20000')
    advance(history, 'ОФЗ')
    plan = advance(history, 'Купи корпоративные на 5000 на 3 года')
    assert plan.criteria['budget_rub'] == '5000'
    assert plan.criteria['kind'] == 'corporate' and plan.criteria['max_years'] == 3


@pytest.mark.parametrize('cash', ['19', '100000'])
def test_small_budget_is_compared_with_actual_lot_cost_not_claimed_to_be_empty_balance(cash):
    text, basket, table, _ = asyncio.run(build_portfolio(
        gateway=FakeGateway(cash), knowledge=FakeKnowledge('ruA-'), account_id='qa',
        criteria={'sector': 'pharma', 'budget_rub': '19'}, event_sink=None, allow_closed=True))
    assert basket is None and table is None
    assert '19' in text and '1 000' in text and 'НКД' in text
    assert 'нет свободных' not in text


def test_no_artificial_thousand_ruble_floor_when_an_eligible_lot_is_affordable():
    gateway = FakeGateway('1000')
    for i, row in enumerate(gateway.catalog):
        row.update(name=f'ОФЗ {26240+i}', nominal={'currency': 'rub', 'value': '10'}, aciValue={'currency': 'rub', 'value': '0'})
    _, basket, _, _ = asyncio.run(build_portfolio(
        gateway=gateway, knowledge=FakeKnowledge('ruA-'), account_id='qa',
        criteria={'sector': 'any', 'core': True, 'kind': 'ofz', 'budget_rub': '19'}, event_sink=None, allow_closed=True))
    assert basket is not None and basket.status == 'pending'
    assert 0 < basket.total_rub <= 19


def test_api_selection_escapes_saved_legacy_purchase_questions_and_returns_one_answer(client, monkeypatch):
    from types import SimpleNamespace
    import mobile_api
    from bond_agent.agent import BondAgent
    from bond_agent.buy_flow import PREFIX
    from bond_agent.declaration import DeclarationStore
    from bond_agent.local_tools import LocalTools
    from bond_agent.orders import OrderProposalStore
    from bond_agent.table_artifacts import TableArtifactStore
    from test_mobile_api import _login

    research_questions = []
    class Gateway:
        def __init__(self, *args): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *args): pass
        def openai_tools(self, names): return []

    def factory(settings):
        instance = object.__new__(BondAgent)
        instance.settings = settings
        instance.local_tools = LocalTools(DeclarationStore(settings.declaration_path),
            OrderProposalStore(settings.order_proposal_path, settings.order_audit_path),
            TableArtifactStore(settings.table_artifacts_dir), settings.sandbox_account_id, 'sandbox')
        instance.knowledge_tools = SimpleNamespace(remember_mcp_observation=lambda *args: None, schemas_for=lambda names: [])
        instance.last_suggestion = instance.last_instruction = None
        async def model(request, active_model, text_sink=None):
            raise AssertionError('Selection must use the grounded discovery route')
        instance._completion_with_fallbacks = model
        return instance
    monkeypatch.setattr(mobile_api, 'BondAgent', factory)
    monkeypatch.setattr('bond_agent.agent.TInvestMCPGateway', Gateway)
    async def research(**kwargs):
        research_questions.append(kwargs['question'])
        return 'Подбор облигаций по вашему профилю.'
    monkeypatch.setattr('bond_agent.agent.research_bond_candidates', research)
    headers = _login(client)
    history = [turn('user', 'У меня на счете 19 руб - купи на них что нибудь'),
               turn('assistant', PREFIX + 'на какую сумму подготовить «У меня счете 19»?')]
    for _ in range(2):
        history.append(turn('user', 'Подбери облигации по моему профилю'))
        result = client.post('/v1/chat', headers=headers, json={'messages': history})
        assert result.status_code == 200, result.text
        body = result.json()
        assert body['reply'] == 'Подбор облигаций по вашему профилю.'
        assert body['basket'] is None and body['order'] is None and not body['failed']
        assert len(research_questions) == _ + 1
        assert research_questions[-1] == 'Подбери облигации по моему профилю'
        history = body['context']
        assert history[-2]['role'] == 'user' and history[-1]['role'] == 'assistant'


def test_chat_exclusion_is_not_a_purchase_command():
    assert purchase_plan([turn("user", "Не покупай ОФЗ")], InvestmentDeclaration(confirmed=True)) is None

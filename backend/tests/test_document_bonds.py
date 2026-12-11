import asyncio
import json
from datetime import date
from types import SimpleNamespace

from openai.types.chat import ChatCompletionMessage

import bond_agent.agent as agent_module
from bond_agent.document_bonds import (TABLE_TITLE, compare_uploaded_table, is_table_comparison,
                                       table_purchase_command)
from bond_agent.purchase import _lots, _ordinal

SLIDE_QUESTION = "Сравни три выпуска из моей таблицы с риск-профилем. Проверь рейтинги и найди ближайшую оферту"
TABLE_ID, PDF_ID = "a" * 24, "b" * 24
ROWS = [
    ["Автодор БО-004Р-08", "RU000A10F6F4", "ГК «Автодор»", "30.12.2028"],
    ["Биннофарм Групп 001Р-06", "RU000A10BZT3", "ООО «Биннофарм Групп»", "22.06.2028"],
    ["АРЕНЗА-ПРО 001P-03", "RU000A107217", "ООО «АРЕНЗА-ПРО»", "21.11.2028"],
]
PAGES = {
    2: "Автодор БО-004Р-08\nISIN RU000A10F6F4. Оферта по выпуску Автодор БО-004Р-08 назначена на 13 мая 2027 года.",
    3: "Биннофарм Групп 001Р-06\nISIN RU000A10BZT3. Оферта по выпуску Биннофарм Групп 001Р-06 назначена на 13 января 2027 года.",
    4: "АРЕНЗА-ПРО 001P-03\nISIN RU000A107217. Оферта по выпуску АРЕНЗА-ПРО 001P-03 назначена на 18 мая 2027 года.",
}
RATINGS = {
    "RU000A10F6F4": [
        {"object_name": "Облигации Автодор серии БО-004Р-08", "isin": "RU000A10F6F4", "agency": 'АО "Эксперт РА"', "rating": "ruAA+"},
        {"object_name": "Облигации ГК Автодор БО-004Р-08", "isin": "RU000A10F6F4", "agency": "АКРА (АО)", "rating": "AA(RU)"},
    ],
    "RU000A10BZT3": [
        {"object_name": "Облигации Биннофарм Групп серии 001P-06", "isin": "RU000A10BZT3", "agency": 'АО "Эксперт РА"', "rating": "ruA-"},
    ],
    "RU000A107217": [],  # реестр не нашёл выпуск по ISIN
    "АРЕНЗА-ПРО": [
        {"object_name": 'ООО "АРЕНЗА-ПРО"', "isin": "", "agency": "АКРА (АО)", "rating": "BBB+(RU)"},
        {"object_name": "ООО АРЕНЗА-ПРО", "isin": "", "agency": 'АО "Эксперт РА"', "rating": "Рейтинг отозван"},
    ],
}


class Knowledge:
    def __init__(self):
        self.calls = []

    async def call(self, name, args):
        self.calls.append((name, args))
        if name == "list_documents":
            return json.dumps({"documents": [
                {"document_id": PDF_ID, "filename": "Условия выпусков.pdf", "title": "Условия выпусков"},
                {"document_id": TABLE_ID, "filename": "Моя таблица выпусков.xlsx", "title": "Моя таблица выпусков"},
            ]})
        if name == "read_csv_document":
            assert args["document_id"] == TABLE_ID
            return json.dumps({"columns": ["Выпуск", "ISIN", "Эмитент", "Погашение"], "rows": ROWS, "total_rows": 3})
        if name == "lookup_credit_ratings":
            return json.dumps({"matches": RATINGS.get(args["query"], [])})
        if name == "search_documents":
            hits = [{"document_id": PDF_ID, "title": "Условия выпусков", "page": page, "excerpt": text}
                    for page, text in PAGES.items()]
            hits.insert(0, {"document_id": PDF_ID, "title": "Условия выпусков", "page": 1,
                            "excerpt": "В выписке три выпуска: " + ", ".join(r[0] for r in ROWS)})
            return json.dumps({"results": hits})
        raise AssertionError(name)


def run_comparison(declaration=None):
    published = []
    answer = asyncio.run(compare_uploaded_table(
        knowledge=Knowledge(), declaration=declaration or SimpleNamespace(min_rating="A-", horizon_months=36),
        publish=published.append, today=date(2026, 12, 4)))
    return answer, published


def test_slide_question_goes_to_the_uploaded_table():
    assert is_table_comparison(SLIDE_QUESTION)
    assert is_table_comparison("Проверь рейтинги выпусков из загруженной таблицы")
    assert not is_table_comparison("Подбери облигации с рейтингом от A")
    assert not is_table_comparison("Покажи мою таблицу")


def test_compares_table_with_profile_ratings_and_pdf_offers():
    answer, published = run_comparison()

    assert "Проверил три выпуска из файла «Моя таблица выпусков.xlsx»" in answer
    assert "Профилю подходят Автодор БО-004Р-08 (AA) и Биннофарм Групп 001Р-06 (A-)." in answer
    assert "Ниже порога АРЕНЗА-ПРО 001P-03 (BBB+)" in answer
    assert ("Ближайшая оферта у Биннофарм Групп 001Р-06 13.01.2027, источник «Условия выпусков.pdf», страница 3."
            in answer)
    table, = published
    assert table["title"] == TABLE_TITLE
    assert table["columns"] == ["Выпуск", "ISIN", "Рейтинг", "Профиль", "Оферта"]
    assert table["rows"][0] == ["Автодор БО-004Р-08", "RU000A10F6F4", "AA, АКРА", "Подходит", "13.05.2027, стр. 2"]
    assert table["rows"][2] == ["АРЕНЗА-ПРО 001P-03", "RU000A107217", "BBB+, АКРА, рейтинг компании",
                                "Ниже порога A-", "18.05.2027, стр. 4"]


def test_maturity_past_the_horizon_does_not_fit():
    answer, published = run_comparison(SimpleNamespace(min_rating="BBB", horizon_months=12))
    assert "Погашение позже вашего горизонта у Автодор БО-004Р-08, Биннофарм Групп 001Р-06 и АРЕНЗА-ПРО 001P-03." in answer
    assert {row[3] for row in published[0]["rows"]} == {"Срок дольше горизонта"}


def test_without_an_uploaded_table_says_how_to_add_one():
    class Empty(Knowledge):
        async def call(self, name, args):
            return json.dumps({"documents": []})
    answer = asyncio.run(compare_uploaded_table(knowledge=Empty(), declaration=None, publish=lambda p: None))
    assert "нет загруженной таблицы" in answer


def test_follow_up_buys_the_isin_of_that_row():
    table = SimpleNamespace(title=TABLE_TITLE, columns=["Выпуск", "ISIN", "Рейтинг", "Профиль", "Оферта"],
                            rows=[[r[0], r[1], "", "", ""] for r in ROWS])
    assert table_purchase_command("Подготовь покупку одного лота второго выпуска", table) == "Купи 1 лот RU000A10BZT3"
    assert table_purchase_command("Купи последний выпуск, 2 лота", table) == "Купи 2 лот RU000A107217"
    assert table_purchase_command("Почему второй выпуск подходит?", table) is None
    other = SimpleNamespace(title="Подобранные облигации", columns=table.columns, rows=table.rows)
    assert table_purchase_command("Подготовь покупку одного лота второго выпуска", other) is None


def test_genitive_ordinals_and_counts():
    assert _ordinal("второго выпуска") == 1 and _ordinal("третьего") == 2 and _ordinal("последнего") == -1
    assert _lots("одного лота") == 1


def test_agent_routes_slide_question_without_the_model(tmp_path, monkeypatch):
    from test_trade_intent_routes import make_agent
    agent = make_agent(tmp_path)
    agent.knowledge_tools = Knowledge()

    async def no_model(*args, **kwargs):
        raise AssertionError("the comparison must not depend on the model")
    agent._completion_with_fallbacks = no_model
    answer = asyncio.run(agent.respond([{"role": "user", "content": SLIDE_QUESTION}]))

    assert "Ближайшая оферта у Биннофарм Групп 001Р-06" in answer
    assert agent.local_tools.table_store.latest().title == TABLE_TITLE


def test_step_limit_exit_reports_the_card_it_prepared(tmp_path, monkeypatch):
    from test_trade_intent_routes import Gateway, make_agent, script_sale
    agent = make_agent(tmp_path)
    script_sale(agent, monkeypatch)
    monkeypatch.setattr(agent_module, "TInvestMCPGateway", Gateway)
    requests = []

    async def looping(request, model, text_sink=None):
        requests.append(request)
        if len(requests) == 1:
            agent.local_tools.order_store.save_pending({
                "account_id": "test-account", "instrument_id": "TEST_TQOB", "instrument_name": "Тест 001",
                "quantity": 1, "direction": "ORDER_DIRECTION_SELL", "price": "99.5", "rationale": "Просьба клиента"})
        if request.get("tool_choice") == "none":
            return SimpleNamespace(choices=[SimpleNamespace(message=ChatCompletionMessage(
                role="assistant", content="Заявку не подготовил."))]), model
        message = ChatCompletionMessage(role="assistant", content=None, tool_calls=[{
            "id": f"c{len(requests)}-{i}", "type": "function",
            "function": {"name": "invest_get_portfolio", "arguments": json.dumps({"accountId": "test-account"})}}
            for i in range(5)])
        return SimpleNamespace(choices=[SimpleNamespace(message=message)]), model
    agent._completion_with_fallbacks = looping

    answer = asyncio.run(agent.respond([{"role": "user", "content": "Продай 1 штуку Тест 001"}]))
    assert answer.startswith("Лимитная продажа: Тест 001, 1 лот.")
    assert "не подготовил" not in answer

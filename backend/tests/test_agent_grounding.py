from bond_agent.agent import grounded_model_reply


def test_blocks_invented_external_data_failure_without_failed_tool() -> None:
    reply = grounded_model_reply(
        "Повторил запрос котировок — сервер данных снова вернул ошибку на весь список.",
        tool_error_observed=False,
    )

    assert "не проверил источник данных" in reply
    assert "сервер данных снова вернул ошибку" not in reply


def test_preserves_external_failure_after_real_tool_error() -> None:
    original = "T-Invest недоступен: запрос котировок завершился ошибкой."

    assert grounded_model_reply(original, tool_error_observed=True) == original


def test_does_not_rewrite_ordinary_answer() -> None:
    original = "На счёте 19 выпусков облигаций."

    assert grounded_model_reply(original, tool_error_observed=False) == original


def test_model_cannot_advertise_a_nonexistent_review_card():
    reply = grounded_model_reply("Вот карточка для покупки ОФЗ. Нажмите кнопку подтверждения, чтобы отправить заказ.", tool_error_observed=False)
    assert "карточки для подтверждения нет" in reply


def test_named_workbook_is_read_before_account_coupon_intent(tmp_path):
    import asyncio
    import json
    from types import SimpleNamespace
    from unittest.mock import AsyncMock
    from test_trade_intent_routes import make_agent

    agent = make_agent(tmp_path)
    agent.knowledge_tools.call = AsyncMock(side_effect=[
        json.dumps({"documents": [{"filename": "Demo.xlsx", "document_id": "doc"}]}),
        json.dumps({"columns": ["Купон"], "rows": [[37.5]], "total_rows": 1}),
    ])
    agent._completion_with_fallbacks = AsyncMock(return_value=(
        SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content="37,50 ₽"))]), "model"))
    reply = asyncio.run(agent.respond([{"role": "user", "content": "Покажи купоны в Demo.xlsx"}]))
    assert "37,50" in reply
    assert [call.args[0] for call in agent.knowledge_tools.call.await_args_list] == ["list_documents", "read_csv_document"]

from bond_agent.suggestions import (
    DEFAULT_QUESTION,
    TABLE_QUESTION,
    next_question,
    tab_completion_script,
)


def test_empty_chat_suggests_a_concrete_start() -> None:
    assert next_question([]) == DEFAULT_QUESTION


def test_table_suggests_return_calculation() -> None:
    messages = [
        {"role": "user", "content": "Сравни эти выпуски"},
        {
            "role": "assistant",
            "content": "Вот сравнение.",
            "table_artifact": {"artifact_id": "table-1"},
        }
    ]
    assert next_question(messages) == TABLE_QUESTION


def test_pending_order_suggests_cost_check() -> None:
    assert next_question([], has_pending_order=True) == (
        "Покажи итоговую стоимость заявки перед отправкой"
    )


def test_rating_tool_suggests_rating_comparison() -> None:
    messages = [
        {"role": "user", "content": "Проверь рейтинги"},
        {
            "role": "assistant",
            "content": "Источники проверены.",
            "tool_events": [{"tool": "lookup_credit_ratings"}],
        }
    ]
    assert "подтверждённый рейтинг" in next_question(messages)


def test_tab_completion_only_fills_an_empty_chat_input() -> None:
    script = tab_completion_script("Вопрос с </script> внутри")

    assert 'event.key !== "Tab"' in script
    assert "field.value.trim()" in script
    assert 'event.target.closest?.(\'[data-testid="stChatInput"] textarea\')' in script
    assert "Вопрос с <\\/script> внутри" in script

from types import SimpleNamespace

from bond_agent.web_tools import (
    needs_datetime_tool,
    needs_web_tools,
    openrouter_datetime_tools,
    openrouter_web_tools,
)


def settings(**overrides):
    values = {
        "openrouter_web_tools_enabled": True,
        "openrouter_web_search_engine": "auto",
        "openrouter_web_fetch_engine": "openrouter",
        "openrouter_web_max_results": 5,
        "openrouter_web_max_total_results": 10,
        "openrouter_web_fetch_max_content_tokens": 8000,
        "openrouter_datetime_tool_enabled": True,
    }
    values.update(overrides)
    return SimpleNamespace(**values)


def test_web_request_gets_search_and_fetch_server_tools() -> None:
    tools = openrouter_web_tools(
        settings(), "Найди в интернете свежие новости об эмитенте"
    )

    assert tools == [
        {
            "type": "openrouter:web_search",
            "parameters": {
                "engine": "auto",
                "max_results": 5,
                "max_total_results": 10,
            },
        },
        {
            "type": "openrouter:web_fetch",
            "parameters": {
                "engine": "openrouter",
                "max_content_tokens": 8000,
            },
        },
    ]


def test_ordinary_chat_does_not_advertise_paid_web_search() -> None:
    assert not needs_web_tools("Покажи состав моего портфеля")
    assert openrouter_web_tools(settings(), "Покажи состав моего портфеля") == []


def test_disabled_server_tools_fall_back_to_local_path() -> None:
    assert openrouter_web_tools(
        settings(openrouter_web_tools_enabled=False),
        "Прочитай https://example.org/report",
    ) == []


def test_datetime_is_available_only_for_time_sensitive_question() -> None:
    assert needs_datetime_tool("Сколько времени осталось до конца квартала?")
    assert openrouter_datetime_tools(
        settings(), "Сколько времени осталось до конца квартала?"
    ) == [{"type": "openrouter:datetime"}]
    assert openrouter_datetime_tools(
        settings(), "Покажи облигации с погашением через три года"
    ) == []


def test_datetime_can_be_disabled() -> None:
    assert openrouter_datetime_tools(
        settings(openrouter_datetime_tool_enabled=False), "Который час сейчас?"
    ) == []

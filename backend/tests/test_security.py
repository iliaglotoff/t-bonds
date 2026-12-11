from dataclasses import dataclass

from bond_agent.security import (
    BOND_AGENT_TOOL_NAMES,
    SAFE_TINVEST_TOOL_NAMES,
    classify_mcp_tool,
    is_bond_discovery_request,
    is_order_status_request,
    select_bond_agent_tools,
    to_openai_tool,
    routing_request,
)


def test_blocks_trading_tools_even_when_they_also_look_read_only() -> None:
    decision = classify_mcp_tool("invest_create_order", "Get price and submit an order")
    assert decision.allowed is False


def test_allows_read_only_market_tool() -> None:
    decision = classify_mcp_tool("invest_get_orderbook", "Read the current market depth")
    assert decision.allowed is True


def test_blocks_mutating_tools_that_old_heuristic_missed() -> None:
    assert classify_mcp_tool("invest_edit_favorite_instruments").allowed is False
    assert classify_mcp_tool("invest_close_sandbox_account").allowed is False


def test_unknown_tools_are_default_deny() -> None:
    assert classify_mcp_tool("do_magic", "Helpful action").allowed is False


def test_agent_subset_is_read_only_and_smaller_than_inventory() -> None:
    assert BOND_AGENT_TOOL_NAMES < SAFE_TINVEST_TOOL_NAMES
    assert "invest_create_order" not in BOND_AGENT_TOOL_NAMES


def test_tool_router_does_not_send_unrelated_schemas() -> None:
    portfolio = select_bond_agent_tools("Покажи мой портфель и баланс")
    assert portfolio == {
        "invest_list_accounts",
        "invest_get_portfolio",
        "invest_get_positions",
    }
    assert "invest_get_news" not in portfolio


def test_buy_router_includes_preview_but_not_mutation() -> None:
    tools = select_bond_agent_tools("Купи один лот ОФЗ")
    assert "invest_get_order_price" in tools
    assert "invest_get_max_lots" in tools
    assert "invest_create_order" not in tools


def test_existing_order_question_routes_to_order_status_tools() -> None:
    text = "А какие заявки есть?"

    assert is_order_status_request(text) is True
    assert select_bond_agent_tools(text) == {
        "invest_list_accounts",
        "invest_get_orders",
        "invest_get_order_state",
    }
    assert "invest_get_order_price" not in select_bond_agent_tools(text)


def test_discovery_router_starts_with_market_catalog_not_only_rag() -> None:
    text = "Подбери новые облигации сам и потом скажи их рейтинги"

    assert is_bond_discovery_request(text) is True
    tools = select_bond_agent_tools(text)
    assert "invest_list_bonds" in tools
    assert "invest_get_market_values" in tools
    assert "invest_get_bond_events" in tools


@dataclass
class FakeTool:
    name: str = "get_portfolio"
    description: str = "Read portfolio"
    inputSchema: dict = None  # type: ignore[assignment]

    def __post_init__(self) -> None:
        self.inputSchema = {"type": "object", "properties": {"account_id": {"type": "string"}}}


def test_openai_tool_conversion_keeps_schema() -> None:
    converted = to_openai_tool(FakeTool())
    assert converted["function"]["name"] == "get_portfolio"
    assert "account_id" in converted["function"]["parameters"]["properties"]


def test_conservative_followup_selects_real_research_tools():
    from bond_agent.security import is_bond_discovery_request, select_bond_agent_tools
    assert is_bond_discovery_request("Дай что-то консервативное")
    assert "invest_list_bonds" in select_bond_agent_tools("Дай что-то консервативное")
    assert not is_bond_discovery_request("Что такое консервативная стратегия?")


def test_yield_ranking_and_short_retry_keep_original_request():
    from bond_agent.security import is_yield_ranking_request
    question = "Проанализируй топ 10 облигаций по доходности и топ 10 по минимальной доходности"
    conversation = [{"role": "user", "content": question}, {"role": "assistant", "content": "Не удалось сформировать ответ."}, {"role": "user", "content": "Ну что"}]
    assert is_bond_discovery_request(question)
    assert is_yield_ranking_request(routing_request(conversation))
    assert question in routing_request(conversation)
    conversation += [{"role": "assistant", "content": "Ответ"}, {"role": "user", "content": "Что такое купон?"}]
    assert routing_request(conversation) == "Что такое купон?"
    assert not is_bond_discovery_request(routing_request(conversation))


def test_short_sell_all_followups_keep_the_users_actual_words() -> None:
    from bond_agent.security import sale_continuation

    conversation = [
        {"role": "user", "content": "Продай весь портфель облигаций"},
        {"role": "assistant", "content": "Скажите, что продавать: всё или отдельные выпуски."},
        {"role": "user", "content": "Все"},
    ]
    assert routing_request(conversation) == "Все"
    assert sale_continuation(conversation) == conversation[0]["content"]

    conversation += [
        {"role": "assistant", "content": "Сначала соберу котировки."},
        {"role": "user", "content": "Ну и?"},
    ]
    assert routing_request(conversation) == "Ну и?"
    assert sale_continuation(conversation) == conversation[0]["content"]

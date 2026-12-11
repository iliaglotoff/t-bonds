from decimal import Decimal
from pathlib import Path

import pytest

from bond_agent.orders import (
    OrderProposalStore,
    extract_trade_confirmation_code,
    order_validation_message,
)
from bond_agent.security import select_bond_agent_tools


def proposal() -> dict:
    return {
        "account_id": "sandbox-account",
        "instrument_id": "SU26241RMFS8_TQOB",
        "instrument_name": "ОФЗ 26241",
        "quantity": 2,
        "price": "912.34",
        "price_type": "PRICE_TYPE_CURRENCY",
        "rationale": "Лимитная заявка по цене из стакана",
    }


def test_proposal_never_becomes_trade_by_itself(tmp_path: Path) -> None:
    store = OrderProposalStore(tmp_path / "order.json", tmp_path / "audit.jsonl")
    order = store.save_pending(proposal())

    assert order.status == "pending"
    assert order.price == Decimal("912.34")
    assert order.mcp_arguments()["confirmMarginTrade"] is False
    assert order.mcp_arguments()["direction"] == "ORDER_DIRECTION_BUY"
    assert order.mcp_arguments()["orderType"] == "ORDER_TYPE_LIMIT"


def test_order_requires_explicit_state_transition(tmp_path: Path) -> None:
    store = OrderProposalStore(tmp_path / "order.json")
    order = store.save_pending(proposal())

    with pytest.raises(ValueError):
        store.transition(order.request_id, "submitted", {"orderId": "unexpected"})

    claimed = store.transition(order.request_id, "submitting")
    submitted = store.transition(claimed.request_id, "submitted", {"orderId": "demo-1"})
    assert submitted.status == "submitted"


def test_rejects_zero_lots(tmp_path: Path) -> None:
    store = OrderProposalStore(tmp_path / "order.json")
    payload = proposal()
    payload["quantity"] = 0
    with pytest.raises(ValueError):
        store.save_pending(payload)


@pytest.mark.parametrize(
    "order_type",
    ["ORDER_TYPE_BESTPRICE", "ORDER_TYPE_MARKET"],
)
def test_non_limit_order_omits_price(order_type: str, tmp_path: Path) -> None:
    payload = proposal()
    payload.update({"order_type": order_type})
    payload.pop("price")
    order = OrderProposalStore(tmp_path / "order.json").save_pending(payload)

    arguments = order.mcp_arguments()
    assert arguments["orderType"] == order_type
    assert "price" not in arguments
    assert "priceType" not in arguments
    assert "timeInForce" not in arguments


def test_sell_order_keeps_direction_and_accepts_explicit_confirmation(tmp_path: Path) -> None:
    payload = proposal()
    payload["direction"] = "ORDER_DIRECTION_SELL"
    order = OrderProposalStore(tmp_path / "order.json").save_pending(payload)

    assert order.mcp_arguments()["direction"] == "ORDER_DIRECTION_SELL"
    assert order.estimate_arguments()["direction"] == "ORDER_DIRECTION_SELL"
    assert extract_trade_confirmation_code(
        f"Подтверждаю продажу {order.confirmation_code}"
    ) == order.confirmation_code
    tools = select_bond_agent_tools("Продай один лот ОФЗ 26241")
    assert {"invest_get_positions", "invest_get_orderbook", "invest_get_order_price"}.issubset(tools)


def test_limit_order_requires_price(tmp_path: Path) -> None:
    payload = proposal()
    payload.pop("price")
    with pytest.raises(ValueError, match="лимитной"):
        OrderProposalStore(tmp_path / "order.json").save_pending(payload)


def test_empty_instrument_has_human_readable_validation_message(tmp_path: Path) -> None:
    payload = proposal()
    payload["instrument_id"] = ""

    with pytest.raises(ValueError) as caught:
        OrderProposalStore(tmp_path / "order.json").save_pending(payload)

    message = order_validation_message(caught.value)
    assert message == "Укажите тикер и режим торгов, например SU26241RMFS8_TQOB."
    assert "pydantic" not in message.lower()
    assert "validation error" not in message.lower()


def test_history_keeps_latest_state_for_each_order(tmp_path: Path) -> None:
    store = OrderProposalStore(tmp_path / "order.json", tmp_path / "audit.jsonl")
    first = store.save_pending(proposal())
    store.transition(first.request_id, "cancelled")
    second_payload = proposal()
    second_payload["instrument_name"] = "ОФЗ 26242"
    second = store.save_pending(second_payload)

    history = store.history()

    assert [item.request_id for item in history] == [second.request_id, first.request_id]
    assert history[1].status == "cancelled"


def test_trade_confirmation_requires_exact_phrase_and_code(tmp_path: Path) -> None:
    order = OrderProposalStore(tmp_path / "order.json").save_pending(proposal())

    assert extract_trade_confirmation_code(
        f"Подтверждаю заявку {order.confirmation_code}"
    ) == order.confirmation_code
    assert extract_trade_confirmation_code("да, покупай") is None
    assert extract_trade_confirmation_code(
        f"возможно, подтверждаю заявку {order.confirmation_code}"
    ) is None

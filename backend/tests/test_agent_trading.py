import asyncio
from pathlib import Path
from types import SimpleNamespace

from bond_agent.agent import BondAgent
from bond_agent.orders import OrderProposalStore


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


def make_agent(path: Path) -> tuple[BondAgent, OrderProposalStore]:
    store = OrderProposalStore(path / "order.json", path / "audit.jsonl")
    agent = object.__new__(BondAgent)
    agent.local_tools = SimpleNamespace(order_store=store)
    agent.settings = SimpleNamespace(
        t_invest_token="token",
        openrouter_api_key="key",
    )
    return agent, store


def test_exact_chat_confirmation_submits_the_saved_order(tmp_path, monkeypatch) -> None:
    agent, store = make_agent(tmp_path)
    pending = store.save_pending(proposal())

    async def fake_estimate(settings, order):
        assert order.request_id == pending.request_id
        return {"maxLots": {}, "orderPrice": {}}

    async def fake_submit(settings, order):
        assert order.status == "submitting"
        return {"orderId": "sandbox-order-1"}

    monkeypatch.setattr("bond_agent.agent.estimate_order", fake_estimate)
    monkeypatch.setattr("bond_agent.agent.submit_confirmed_order", fake_submit)

    answer = asyncio.run(
        agent._handle_trade_confirmation(
            f"Подтверждаю заявку {pending.confirmation_code}", None
        )
    )

    assert "Заявка отправлена" in answer and "песочниц" not in answer
    assert store.get().status == "submitted"


def test_wrong_confirmation_code_does_not_submit(tmp_path, monkeypatch) -> None:
    agent, store = make_agent(tmp_path)
    store.save_pending(proposal())

    async def fail_if_called(*args, **kwargs):
        raise AssertionError("Торговый вызов не должен был выполниться")

    monkeypatch.setattr("bond_agent.agent.estimate_order", fail_if_called)
    monkeypatch.setattr("bond_agent.agent.submit_confirmed_order", fail_if_called)

    answer = asyncio.run(
        agent._handle_trade_confirmation("Подтверждаю заявку DEADBEEF", None)
    )

    assert "не совпадает" in answer
    assert store.get().status == "pending"

import asyncio
from decimal import Decimal

import pytest

from bond_agent.monitor import Account, Holding
from test_trade_intent_routes import make_agent


def prepared_agent(tmp_path):
    agent = make_agent(tmp_path)
    agent.local_tools.store.save_draft({"max_issuer_share_pct": 10})
    agent.local_tools.store.confirm()
    return agent


def test_chat_passes_selected_account_exposure_to_basket_builder(tmp_path, monkeypatch):
    agent = prepared_agent(tmp_path)
    account = Account(agent.settings.sandbox_account_id, Decimal(900500), [
        Holding(uid="held", name="Биннофарм Групп 001Р-01", instrument_id="HELD_TQCB",
                quantity=100, unit=Decimal(995)),
    ])
    seen = {}

    async def read(settings, account_id):
        assert settings is agent.settings and account_id == account.account_id
        return account

    class Gateway:
        def __init__(self, *args): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *args): pass

    async def build(**kwargs):
        seen.update(kwargs)
        return "Проверено", None, None, None

    monkeypatch.setattr("bond_agent.monitor.read_account", read)
    monkeypatch.setattr("bond_agent.agent.TInvestMCPGateway", Gateway)
    monkeypatch.setattr("bond_agent.agent.build_portfolio", build)
    answer = asyncio.run(agent._build_portfolio_turn([], "Купи облигации на 20000", None,
                                                    criteria={"sector": "any"}))
    assert answer == "Проверено"
    assert seen["held_by_issuer"] == {"биннофарм групп": Decimal(99500)}
    assert seen["account_total"] == Decimal(1000000)
    assert seen["criteria"]["budget_rub"] == "20000"


@pytest.mark.parametrize("problem", ["offline", "unknown_position"])
def test_chat_cannot_assume_an_unreadable_portfolio_is_empty(tmp_path, monkeypatch, problem):
    agent = prepared_agent(tmp_path)

    async def read(*args):
        if problem == "offline":
            raise TimeoutError()
        return Account(agent.settings.sandbox_account_id, Decimal(100000), [
            Holding(uid="unknown", name="", instrument_id="", quantity=2, unit=Decimal(1000)),
        ])

    async def forbidden(**kwargs):
        pytest.fail("Must not prepare a basket without complete issuer exposure")

    monkeypatch.setattr("bond_agent.monitor.read_account", read)
    monkeypatch.setattr("bond_agent.agent.build_portfolio", forbidden)
    answer = asyncio.run(agent._build_portfolio_turn([], "Купи облигации на 20000", None,
                                                    criteria={"sector": "any"}))
    assert "Покупка не подготовлена" in answer
    assert agent.local_tools.order_store.get() is None


def test_account_exposure_reads_production_through_mode_adapter(tmp_path, monkeypatch):
    agent = make_agent(tmp_path)
    settings = agent.settings.model_copy(update={"t_invest_mcp_url": "https://invest-public-api.tbank.ru/mcp"})
    assert not settings.is_sandbox

    async def read(settings_arg, method, payload):
        assert settings_arg is settings
        assert method == "GetSandboxPortfolio"
        assert payload == {"accountId": "production-account"}
        return {"totalAmountCurrencies": {"units": "100", "nano": 0}}

    async def forbidden(*args):
        pytest.fail("Production exposure must not call the sandbox API")

    monkeypatch.setattr("bond_agent.monitor._account_read", read)
    monkeypatch.setattr("bond_agent.monitor._post", forbidden)
    from bond_agent.monitor import read_account
    account = asyncio.run(read_account(settings, "production-account"))
    assert account.total == 100 and account.complete

import asyncio
from decimal import Decimal

import pytest

from bond_agent.config import Settings
from bond_agent import sandbox_accounts


def make_settings() -> Settings:
    return Settings(
        _env_file=None,
        openrouter_api_key="test",
        t_invest_token="test",
    )


def test_lists_accounts_with_balances(monkeypatch: pytest.MonkeyPatch) -> None:
    account_id = "62c63029-8dde-4edf-8d36-05e05782c47f"

    async def fake_post(settings: Settings, method: str, payload: dict) -> dict:
        del settings, payload
        if method == "GetSandboxAccounts":
            return {"accounts": [{"id": account_id, "name": "Демо"}]}
        return {
            "totalAmountPortfolio": {
                "currency": "rub",
                "units": "100000",
                "nano": 500_000_000,
            }
        }

    monkeypatch.setattr(sandbox_accounts, "_post", fake_post)

    accounts = asyncio.run(sandbox_accounts.list_sandbox_accounts(make_settings()))

    assert accounts == [
        {"id": account_id, "name": "Демо", "balance": Decimal("100000.5")}
    ]


def test_pay_in_checks_ownership_and_returns_balance(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    account_id = "62c63029-8dde-4edf-8d36-05e05782c47f"

    async def fake_post(settings: Settings, method: str, payload: dict) -> dict:
        del settings
        if method == "GetSandboxAccounts":
            return {"accounts": [{"id": account_id}]}
        assert payload["amount"]["units"] == "100000"
        return {"balance": {"currency": "rub", "units": "200000", "nano": 0}}

    monkeypatch.setattr(sandbox_accounts, "_post", fake_post)

    balance = asyncio.run(
        sandbox_accounts.pay_in_sandbox_account(
            make_settings(),
            account_id,
            100_000,
        )
    )

    assert balance == Decimal("200000")


def test_pay_in_rejects_invalid_amount_before_network() -> None:
    with pytest.raises(ValueError, match="Сумма"):
        asyncio.run(
            sandbox_accounts.pay_in_sandbox_account(
                make_settings(),
                "62c63029-8dde-4edf-8d36-05e05782c47f",
                0,
            )
        )


def test_account_balance_includes_accrued_coupon(monkeypatch: pytest.MonkeyPatch) -> None:
    account_id = "62c63029-8dde-4edf-8d36-05e05782c47f"

    async def fake_post(settings: Settings, method: str, payload: dict) -> dict:
        del settings, payload
        if method == "GetSandboxAccounts":
            return {"accounts": [{"id": account_id, "name": "T-Bonds"}]}
        return {
            "totalAmountPortfolio": {"currency": "rub", "units": "11000", "nano": 0},
            "positions": [
                {"instrumentType": "bond", "quantity": {"units": "10", "nano": 0},
                 "currentNkd": {"currency": "rub", "units": "12", "nano": 500_000_000}},
                {"instrumentType": "currency", "quantity": {"units": "1000", "nano": 0}},
            ],
        }

    monkeypatch.setattr(sandbox_accounts, "_post", fake_post)

    accounts = asyncio.run(sandbox_accounts.list_sandbox_accounts(make_settings()))

    assert accounts[0]["balance"] == Decimal("11125")  # 11 000 + 10 × 12,5 ₽ купона


def test_account_value_does_not_add_accrued_interest_twice():
    from bond_agent.sandbox_accounts import account_value

    def money(value):
        units, _, frac = f"{value:.2f}".partition(".")
        return {"currency": "rub", "units": units, "nano": int(frac) * 10_000_000}

    position = {"instrumentType": "bond", "quantity": money(2), "currentPrice": money(485.35), "currentNkd": money(3.85)}
    # Реальный счёт 19.11.2026: облигации 978,40 ₽ уже с НКД, итого 1 116,09 ₽ — как в Т‑Инвестициях.
    real = {"totalAmountPortfolio": money(1116.09), "totalAmountBonds": money(978.40), "positions": [position]}
    assert float(account_value(real)) == 1116.09
    # Песочница, где облигации без НКД: добавляем 7,70 ₽.
    sandbox = {"totalAmountPortfolio": money(1108.39), "totalAmountBonds": money(970.70), "positions": [position]}
    assert float(account_value(sandbox)) == 1116.09

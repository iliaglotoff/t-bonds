from __future__ import annotations

import uuid
from decimal import Decimal
from typing import Any

from .account_reads import account_mutation, display_portfolio
from .config import SANDBOX_MCP_URL, Settings
from .concurrency import bounded_map
from .invest_transport import client_for, post_invest_read


SANDBOX_REST_BASE = (
    "https://sandbox-invest-public-api.tbank.ru/rest/"
    "tinkoff.public.invest.api.contract.v1.SandboxService"
)
MAX_PAY_IN_RUB = 30_000_000
_READ_METHODS = frozenset({"GetSandboxAccounts", "GetSandboxPortfolio", "GetSandboxOperations",
                           "GetSandboxOperationsByCursor", "GetSandboxOrders", "GetSandboxPositions"})


def _require_sandbox(settings: Settings) -> None:
    if settings.t_invest_mcp_url.rstrip("/") != SANDBOX_MCP_URL.rstrip("/"):
        raise PermissionError("Управление демо‑счётом доступно только в песочнице")


def _validate_account_id(account_id: str) -> str:
    try:
        return str(uuid.UUID(account_id))
    except (ValueError, AttributeError) as exc:
        raise ValueError("Некорректный идентификатор счёта") from exc


async def _post(settings: Settings, method: str, payload: dict[str, Any]) -> dict[str, Any]:
    _require_sandbox(settings)
    async with client_for(SANDBOX_MCP_URL, settings.t_invest_token) as client:
        url = f"{SANDBOX_REST_BASE}/{method}"
        if method in _READ_METHODS:
            response = await post_invest_read(client, url, method, payload)
        else:
            response = await client.post(url, json=payload, timeout=30)
            response.raise_for_status()
        data = response.json()
    if not isinstance(data, dict):
        raise RuntimeError("T‑Invest вернул неожиданный ответ")
    return data


def money_to_rubles(value: Any) -> Decimal:
    if not isinstance(value, dict):
        return Decimal(0)
    units = Decimal(str(value.get("units") or "0"))
    nano = Decimal(str(value.get("nano") or 0)) / Decimal(1_000_000_000)
    return units + nano


def account_value(portfolio: dict[str, Any]) -> Decimal:
    """Стоимость счёта с накопленным купоном — та же сумма, что в приложении Т‑Инвестиций.

    Реальный счёт отдаёт стоимость облигаций уже с НКД, песочница — иногда без него. Смотрим, на какую из сумм
    похожа totalAmountBonds: чистые цены × количество или с НКД. НКД добавляем, только если его там нет,
    иначе он посчитается дважды.
    """

    total = money_to_rubles(portfolio.get("totalAmountPortfolio"))
    bonds = [p for p in portfolio.get("positions") or [] if isinstance(p, dict) and p.get("instrumentType") == "bond"]
    nkd = sum((money_to_rubles(p.get("quantity")) * money_to_rubles(p.get("currentNkd")) for p in bonds), Decimal(0))
    if nkd == 0:
        return total
    clean = sum((money_to_rubles(p.get("quantity")) * money_to_rubles(p.get("currentPrice")) for p in bonds), Decimal(0))
    reported = money_to_rubles(portfolio.get("totalAmountBonds")) if portfolio.get("totalAmountBonds") else None
    if reported is not None and abs(reported - (clean + nkd)) < abs(reported - clean):
        return total  # НКД уже внутри суммы
    return total + nkd


async def list_sandbox_accounts(settings: Settings, *, owned_ids: set[str] | None = None) -> list[dict[str, Any]]:
    data = await _post(
        settings,
        "GetSandboxAccounts",
        {"status": "ACCOUNT_STATUS_OPEN"},
    )
    accounts = data.get("accounts")
    if not isinstance(accounts, list):
        return []
    # The shared sandbox token can see many users' accounts. Filter before reading balances.
    accounts = [account for account in accounts if isinstance(account, dict) and account.get("id")
                and (owned_ids is None or str(account["id"]) in owned_ids)]

    async def load(account):
        account_id = _validate_account_id(str(account["id"]))
        portfolio = await display_portfolio(settings, account_id,
                                            lambda: _post(settings, "GetSandboxPortfolio", {"accountId": account_id}))
        return {"id": account_id, "name": str(account.get("name") or ""), "balance": account_value(portfolio)}

    return await bounded_map(load, accounts, limit=4)


async def create_sandbox_account(settings: Settings, name: str) -> str:
    normalized_name = name.strip()[:100]
    data = await _post(settings, "OpenSandboxAccount", {"name": normalized_name})
    account_id = data.get("accountId") or data.get("account_id")
    if not isinstance(account_id, str):
        raise RuntimeError("T‑Invest не вернул номер нового счёта")
    return _validate_account_id(account_id)


async def pay_in_sandbox_account(
    settings: Settings,
    account_id: str,
    amount_rub: int,
) -> Decimal:
    normalized_id = _validate_account_id(account_id)
    if not isinstance(amount_rub, int) or not 1 <= amount_rub <= MAX_PAY_IN_RUB:
        raise ValueError(f"Сумма должна быть от 1 до {MAX_PAY_IN_RUB:,} ₽")
    accounts = await _post(
        settings,
        "GetSandboxAccounts",
        {"status": "ACCOUNT_STATUS_OPEN"},
    )
    owned_ids = {
        str(item.get("id"))
        for item in accounts.get("accounts", [])
        if isinstance(item, dict)
    }
    if normalized_id not in owned_ids:
        raise PermissionError("Этот счёт не принадлежит подключённой песочнице")
    with account_mutation(settings, normalized_id):
        data = await _post(
            settings,
            "SandboxPayIn",
            {
                "accountId": normalized_id,
                "amount": {"currency": "rub", "units": str(amount_rub), "nano": 0},
            },
        )
    return money_to_rubles(data.get("balance"))

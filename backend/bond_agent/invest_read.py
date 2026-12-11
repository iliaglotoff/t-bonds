"""Read-only REST adapter. Raw protobuf JSON is identical in both environments.

MCP's compact/default response omits positions and replaces units/nano with value.
Portfolio screens use the full REST representation instead of treating missing
MCP fields as a zero balance. This adapter cannot submit or cancel orders.
"""
from __future__ import annotations

from typing import Any

from .config import PRODUCTION_MCP_URL, SANDBOX_MCP_URL, Settings
from .invest_transport import client_for, post_invest_read

READ_METHODS = frozenset({
    ("UsersService", "GetAccounts"),
    ("OperationsService", "GetPortfolio"),
    ("OperationsService", "GetOperations"),
    ("OperationsService", "GetOperationsByCursor"),
    ("OperationsService", "GetPositions"),
    ("OrdersService", "GetOrders"),
    ("StopOrdersService", "GetStopOrders"),
    ("InstrumentsService", "BondBy"),
    ("InstrumentsService", "GetBondCoupons"),
    ("InstrumentsService", "FindInstrument"),
    ("MarketDataService", "GetOrderBook"),
    ("MarketDataService", "GetMarketValues"),
    ("OrdersService", "GetMaxLots"),
    ("InstrumentsService", "GetInstrumentBy"),
    ("MarketDataService", "GetCandles"),
})


async def read(settings: Settings, service: str, method: str, payload: dict[str, Any]) -> dict[str, Any]:
    if (service, method) not in READ_METHODS:
        raise PermissionError("Этот метод не относится к чтению портфеля")
    endpoint = settings.t_invest_mcp_url.rstrip("/")
    if endpoint not in {SANDBOX_MCP_URL, PRODUCTION_MCP_URL}:
        raise PermissionError("Неизвестный контур T-Invest")
    if not settings.is_sandbox and not settings.allow_production_mcp:
        raise PermissionError("Реальный контур не подключён")
    root = endpoint.removesuffix("/mcp") + "/rest/tinkoff.public.invest.api.contract.v1"
    async with client_for(endpoint, settings.t_invest_token) as client:
        response = await post_invest_read(client, f"{root}.{service}/{method}", method, payload)
        data = response.json()
    if not isinstance(data, dict):
        raise RuntimeError("T-Invest вернул неожиданный ответ")
    if method == "GetPortfolio" and not isinstance(data.get("totalAmountPortfolio"), dict):
        raise RuntimeError("T-Invest не вернул стоимость портфеля")
    return data

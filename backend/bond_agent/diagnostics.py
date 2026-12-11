from __future__ import annotations

from .config import Settings
from .mcp_gateway import TInvestMCPGateway


async def inspect_mcp_tools(settings: Settings) -> list[dict[str, str | bool]]:
    async with TInvestMCPGateway(settings.t_invest_mcp_url, settings.t_invest_token) as gateway:
        return [
            {
                "name": item.name,
                "description": item.description,
                "allowed": item.decision.allowed,
                "reason": item.decision.reason,
            }
            for item in gateway.inventory()
        ]


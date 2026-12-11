import asyncio
import json
from types import SimpleNamespace

import pytest

from bond_agent.mcp_gateway import (
    MAX_BOND_CATALOG_ROWS,
    compact_mcp_payload,
    normalize_mcp_arguments,
    restrict_account_payload,
    TInvestMCPGateway,
)
from bond_agent.config import SANDBOX_MCP_URL


def test_compacts_large_bond_catalog_and_filters_non_ruble_nominals() -> None:
    instruments = []
    for index in range(MAX_BOND_CATALOG_ROWS + 20):
        instruments.append(
            {
                "ticker": f"RU{index:010d}",
                "classCode": "TQCB",
                "isin": f"RU{index:010d}",
                "name": f"Корпоративная облигация {index}",
                "apiTradeAvailableFlag": True,
                "perpetualFlag": False,
                "forQualInvestorFlag": False,
                "maturityDate": "2029-01-01",
                "nominal": {"currency": "rub", "value": "1000"},
            }
        )
    instruments.append(
        {
            "ticker": "CNY-BOND",
            "classCode": "TQCB",
            "name": "Валютный выпуск",
            "apiTradeAvailableFlag": True,
            "perpetualFlag": False,
            "nominal": {"currency": "cny", "value": "1000"},
        }
    )
    payload = {
        "content": [
            {"type": "text", "text": json.dumps({"instruments": instruments})}
        ]
    }

    compacted = compact_mcp_payload(
        "invest_list_bonds", payload, {"currency": "rub"}
    )
    result = json.loads(compacted["content"][0]["text"])

    assert result["catalog_compacted"] is True
    assert len(result["instruments"]) <= MAX_BOND_CATALOG_ROWS
    assert all(row["ticker"] != "CNY-BOND" for row in result["instruments"])


def test_leaves_other_mcp_payloads_unchanged() -> None:
    payload = {"content": [{"type": "text", "text": "{}"}]}

    assert compact_mcp_payload("invest_get_bond", payload, {}) == payload


def test_normalizes_case_sensitive_bond_catalog_arguments() -> None:
    arguments = normalize_mcp_arguments(
        "invest_list_bonds",
        {"currency": "RUB", "maturityDateTo": "2029-11-12"},
    )

    assert arguments["currency"] == "rub"
    assert arguments["instrumentStatus"] == "INSTRUMENT_STATUS_BASE"
    assert arguments["maturityDateFrom"]
    assert arguments["perpetualFlag"] is False
    assert arguments["responseView"] == ["FULL"]


def test_gateway_remembers_ticker_class_code_from_catalog() -> None:
    gateway = TInvestMCPGateway("https://example.test/mcp", "token")
    payload = {
        "content": [
            {
                "type": "text",
                "text": json.dumps(
                    {
                        "instruments": [
                            {
                                "ticker": "SU26242RMFS6",
                                "classCode": "TQOB",
                                "isin": "RU000A105RV3",
                            }
                        ]
                    }
                ),
            }
        ]
    }

    gateway._remember_instrument_ids(payload)

    assert gateway._instrument_ids["SU26242RMFS6"] == "SU26242RMFS6_TQOB"
    assert gateway._instrument_ids["RU000A105RV3"] == "SU26242RMFS6_TQOB"


def test_account_list_is_restricted_to_profile_account() -> None:
    selected = "62c63029-8dde-4edf-8d36-05e05782c47f"
    payload = {
        "content": [
            {
                "type": "text",
                "text": json.dumps(
                    {
                        "accounts": [
                            {"id": selected},
                            {"id": "f30b65c6-44c9-43b8-aa82-8763f316be6e"},
                        ]
                    }
                ),
            }
        ],
        "structuredContent": {"accounts": ["must not leak"]},
    }

    restricted = restrict_account_payload("invest_list_accounts", payload, selected)
    result = json.loads(restricted["content"][0]["text"])

    assert result["accounts"] == [{"id": selected}]
    assert "structuredContent" not in restricted


class _FakeTradeSession:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict]] = []

    async def call_tool(self, name: str, arguments: dict):
        self.calls.append((name, arguments))
        return SimpleNamespace(
            model_dump=lambda **_: {
                "content": [{"type": "text", "text": json.dumps({"ok": True})}]
            }
        )


def test_account_list_is_empty_without_a_selected_user_account():
    payload = {"content": [{"type": "text", "text": json.dumps({"accounts": [{"id": "someone-elses-account"}]})}]}
    restricted = restrict_account_payload("invest_list_accounts", payload, "")
    assert json.loads(restricted["content"][0]["text"])["accounts"] == []


def test_account_data_cannot_be_read_without_profile_account():
    gateway = TInvestMCPGateway(SANDBOX_MCP_URL, "token")
    gateway.session = _FakeTradeSession()
    gateway._allowed_names = {"invest_get_portfolio"}
    with pytest.raises(PermissionError, match="выберите"):
        asyncio.run(gateway.call("invest_get_portfolio", {"accountId": "other-user-account"}))
    assert gateway.session.calls == []


def test_confirmed_cancel_is_account_scoped() -> None:
    gateway = TInvestMCPGateway(SANDBOX_MCP_URL, "token", "selected-account")
    session = _FakeTradeSession()
    gateway.session = session  # type: ignore[assignment]
    gateway._raw_tools = [SimpleNamespace(name="invest_cancel_order")]

    asyncio.run(
        gateway.call_confirmed_trade(
            "invest_cancel_order",
            {"accountId": "selected-account", "orderId": "exchange-order"},
        )
    )

    assert session.calls[0][1]["accountId"] == "selected-account"


def test_confirmed_trade_rejects_other_profile_account() -> None:
    gateway = TInvestMCPGateway(SANDBOX_MCP_URL, "token", "selected-account")
    gateway.session = _FakeTradeSession()  # type: ignore[assignment]
    gateway._raw_tools = [SimpleNamespace(name="invest_replace_order")]

    with pytest.raises(PermissionError, match="не выбранный"):
        asyncio.run(
            gateway.call_confirmed_trade(
                "invest_replace_order",
                {"accountId": "other-account", "orderId": "exchange-order"},
            )
        )


def test_public_lookup_cache_is_credential_scoped_but_quotes_and_accounts_are_fresh(tmp_path):
    from bond_agent.source_cache import SourceCache
    async def scenario():
        cache_path=tmp_path/'sources.sqlite3'
        session=_FakeTradeSession()
        def gateway(token):
            g=TInvestMCPGateway(SANDBOX_MCP_URL,token,'own-account')
            g.session=session; g._source_cache=SourceCache(cache_path)
            g._allowed_names={'invest_find_instrument','invest_get_market_values','invest_get_positions','invest_get_bond','invest_get_orderbook','invest_get_max_lots'}
            return g
        first=gateway('token-a')
        await asyncio.gather(*(first.call('invest_find_instrument',{'query':'RU-example'}) for _ in range(5)))
        assert len(session.calls)==1
        await gateway('token-a').call('invest_find_instrument',{'query':'RU-example'})
        assert len(session.calls)==1 # persisted between gateway objects
        await gateway('token-b').call('invest_find_instrument',{'query':'RU-example'})
        assert len(session.calls)==2
        for tool in ('invest_get_market_values','invest_get_positions','invest_get_bond','invest_get_orderbook','invest_get_max_lots'):
            before=len(session.calls)
            for _ in range(2): await first.call(tool,{'instrumentId':'BOND'})
            assert len(session.calls)==before+2,tool
        with SourceCache(cache_path).connect() as db:
            raw=' '.join(str(row['payload']) for row in db.execute('SELECT payload FROM sources'))
            assert 'token-a' not in raw and 'token-b' not in raw and 'own-account' not in raw
    asyncio.run(scenario())


def test_error_envelopes_are_never_cached(tmp_path):
    from bond_agent.source_cache import SourceCache
    async def scenario():
        session=_FakeTradeSession()
        async def failure(name, arguments):
            session.calls.append((name,arguments))
            return SimpleNamespace(model_dump=lambda **_: {'isError':True,'content':[]})
        session.call_tool=failure
        g=TInvestMCPGateway(SANDBOX_MCP_URL,'token')
        g._source_cache=SourceCache(tmp_path/'sources.sqlite3');g.session=session
        g._allowed_names={'invest_find_instrument'}
        for _ in range(2): await g.call('invest_find_instrument',{'query':'x'})
        assert len(session.calls)==2
    asyncio.run(scenario())


def test_verified_holding_ids_resolve_quote_aliases_without_guessing_the_class():
    gateway = TInvestMCPGateway("url", "token", "account")
    holding = {"ticker": "TEST", "classCode": "TQOB", "instrumentUid": "uid", "figi": "figi"}
    gateway._remember_instrument_ids({"structuredContent": {"positions": [holding]}})
    assert gateway._instrument_ids == dict.fromkeys(["TEST", "uid", "figi"], "TEST_TQOB")
    gateway._remember_instrument_ids({"structuredContent": {"positions": [
        {"ticker": "TEST", "classCode": "TQCB", "instrumentUid": "other"}]}})
    assert gateway._instrument_ids["TEST"] is None
    assert gateway._instrument_ids["uid"] == "TEST_TQOB"

import asyncio

import httpx
import pytest

from bond_agent import invest_read
from bond_agent.config import PRODUCTION_MCP_URL, Settings


def production_settings():
    return Settings(openrouter_api_key="x", t_invest_token="sandbox-test",
                    t_invest_mcp_url=PRODUCTION_MCP_URL, allow_production_mcp=True,
                    production_t_invest_token="production-test", production_owner_username="owner")


@pytest.mark.parametrize("production", [False, True])
def test_read_uses_matching_environment_token_and_full_rest_response(monkeypatch, production):
    settings = production_settings() if production else Settings(openrouter_api_key="x", t_invest_token="sandbox-test")
    seen = []
    portfolio = {"totalAmountPortfolio": {"units": "19", "nano": 0}, "positions": []}

    def handle(request):
        seen.append(request)
        assert request.method == "POST"
        assert request.url.path.endswith(".OperationsService/GetPortfolio")
        assert request.headers["authorization"] == "Bearer " + ("production-test" if production else "sandbox-test")
        assert request.url.host == ("invest-public-api.tbank.ru" if production else "sandbox-invest-public-api.tbank.ru")
        return httpx.Response(200, json=portfolio)

    original = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: original(**kw, transport=httpx.MockTransport(handle)))
    assert asyncio.run(invest_read.read(settings, "OperationsService", "GetPortfolio", {"accountId": "test"})) == portfolio
    assert len(seen) == 1


@pytest.mark.parametrize("method", ["PostOrder", "CancelOrder", "ReplaceOrder"])
def test_reader_cannot_mutate_real_account(method):
    with pytest.raises(PermissionError):
        asyncio.run(invest_read.read(production_settings(), "OrdersService", method, {}))


def test_missing_portfolio_is_an_error_not_zero(monkeypatch):
    original = httpx.AsyncClient
    transport = httpx.MockTransport(lambda request: httpx.Response(200, json={"positions": []}))
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: original(**kw, transport=transport))
    with pytest.raises(RuntimeError, match="стоимость портфеля"):
        asyncio.run(invest_read.read(production_settings(), "OperationsService", "GetPortfolio", {"accountId": "test"}))


def test_real_overview_total_does_not_drop_non_bond_assets(monkeypatch):
    from bond_agent import portfolio_view
    async def read(settings, service, method, payload):
        if method == "GetPortfolio":
            return {"totalAmountPortfolio": {"units": "5019", "nano": 0},
                    "totalAmountCurrencies": {"units": "19", "nano": 0},
                    "positions": [{"instrumentType": "share", "quantity": {"units": "1", "nano": 0}}]}
        assert method == "GetOperationsByCursor"
        return {"hasNext": False, "items": []}
    monkeypatch.setattr(portfolio_view, "invest_read", read)
    overview = asyncio.run(portfolio_view.portfolio_overview(production_settings(), "real-test"))
    assert overview["total"] == 5019 and overview["cash"] == 19


def test_real_overview_lists_shares_next_to_bonds_and_rubles(monkeypatch):
    from bond_agent import portfolio_view

    def money(units, nano=0):
        return {"currency": "rub", "units": str(units), "nano": nano}

    async def read(settings, service, method, payload):
        if method == "GetPortfolio":
            return {"totalAmountPortfolio": money(10035, 810000000), "totalAmountCurrencies": money(9664, 810000000),
                    "positions": [
                        {"instrumentType": "currency", "instrumentUid": "rub", "quantity": money(9664, 810000000)},
                        {"instrumentType": "share", "instrumentUid": "s1", "figi": "F1", "ticker": "MTLRP",
                         "quantity": {"units": "10", "nano": 0}, "currentPrice": money(37, 100000000),
                         "averagePositionPrice": money(40)}]}
        if method == "GetOperationsByCursor":
            return {"hasNext": False, "items": [
                {"date": "2026-11-01T10:00:00Z", "operationType": "OPERATION_TYPE_INPUT", "payment": money(10064, 810000000)},
                {"date": "2026-11-05T10:00:00Z", "operationType": "OPERATION_TYPE_BUY", "instrumentType": "share",
                 "instrumentUid": "s1", "quantityDone": "10", "payment": money(-400)}]}
        assert (method, payload["id"]) == ("GetInstrumentBy", "s1")
        return {"instrument": {"name": "Мечел - привилегированные акции", "ticker": "MTLRP", "classCode": "TQBR",
                               "brand": {"logoName": "mechel.png"}}}

    portfolio_view._instrument_cache.clear()
    monkeypatch.setattr(portfolio_view, "invest_read", read)
    overview = asyncio.run(portfolio_view.portfolio_overview(production_settings(), "real-test", "all"))
    share = overview["other_assets"][0]
    assert overview["positions"] == [] and len(overview["other_assets"]) == 1
    assert (share["name"], share["instrument_type"], share["logo"]) == ("Мечел - привилегированные акции", "share", "mechel.png")
    assert (share["quantity"], share["value"], share["pnl"]) == (10, 371.0, -29.0)
    assert overview["total"] == 10035.81 and overview["cash"] == 9664.81
    assert overview["cash"] + share["value"] == overview["total"]  # всё, что входит в сумму, видно строками
    after_buy = [p for p in overview["series"] if p["t"] >= "2026-11-05T10"]
    assert all(p["actual"] == 10035.81 for p in after_buy)  # покупка акции не выглядит на графике как убыток


def test_position_gain_is_the_exact_one_from_the_broker():
    from decimal import Decimal

    from bond_agent.portfolio_view import _gain

    def q(value):
        whole, _, part = str(value).partition(".")
        return {"units": whole, "nano": int(part.ljust(9, "0")) if part else 0}

    # Две бумаги по 960 и 966,3: средняя у брокера округлена до 963,2, а доход он считает точно — 6,3 ₽.
    bought_twice = {"expectedYield": q("6.3")}
    pnl, cost = _gain(bought_twice, Decimal(2), Decimal("966.3"), Decimal("963.2"))
    assert (pnl, cost) == (Decimal("6.3"), Decimal("1926.3"))
    assert round(pnl / cost * 100, 2) == Decimal("0.33")              # как на экране Т‑Инвестиций, а не 0,32
    # Песочница доход позиции не считает: остаётся разница цены к средней покупки.
    assert _gain({}, Decimal(2), Decimal("966.3"), Decimal("963.2")) == (Decimal("6.2"), Decimal("1926.4"))
    assert _gain({"expectedYield": q("0")}, Decimal(1), Decimal("100"), Decimal("99")) == (Decimal(1), Decimal(99))

from decimal import Decimal
import asyncio
import json
from datetime import date, timedelta

import pytest

from bond_agent.portfolio_analytics import BondFacts, _duration, is_portfolio_analytics_request
from bond_agent.portfolio_builder import (
    _pick_rating,
    _plural,
    build_portfolio,
    fallback_criteria,
    is_portfolio_request,
)


def test_portfolio_intent_and_criteria():
    text = "собери мне портфель трипл б по фарме с максимальной доходностью на весь баланс"
    assert is_portfolio_request(text)
    assert fallback_criteria(text) == {
        "sector": "pharma", "objective": "max_yield", "rating_min": "BBB-", "rating_max": "BBB+", "budget_share": 1.0,
    }
    assert not is_portfolio_request("Какие ОФЗ гасятся до 2028 года?")


def test_analytics_intent_does_not_steal_build_requests():
    assert is_portfolio_analytics_request("Сколько я заработаю за год на моём портфеле?")
    assert is_portfolio_analytics_request("Что будет с этими облигациями, если ЦБ снизит ставку?")
    assert not is_portfolio_analytics_request("Собери портфель с максимальной доходностью")


def test_rating_prefers_series_and_takes_worst_agency():
    matches = [
        {"object_name": "Облигации Биннофарм Групп серии 001P-01", "rating": "ruA-"},
        {"object_name": "Облигации Биннофарм Групп серии 001P-01", "rating": "A(RU)"},
        {"object_name": "ООО Биннофарм", "rating": "ruA+"},
    ]
    assert _pick_rating(matches, "Биннофарм Групп 001Р-01")["rating"] == "ruA-"


def test_plural():
    assert [_plural(n, ("выпуск", "выпуска", "выпусков")) for n in (1, 2, 5, 11, 21)] == [
        "1 выпуск", "2 выпуска", "5 выпусков", "11 выпусков", "21 выпуск",
    ]


def test_duration_of_zero_coupon_equals_time_to_maturity():
    today = date.today()
    bond = BondFacts(name="Z", instrument_id="Z_X", quantity=1, nominal=1000, price_pct=90, aci=0,
                     ytm_pct=10, maturity=today + timedelta(days=round(2 * 365.25)), floating=False)
    macaulay, modified = _duration(bond, today)
    assert abs(macaulay - 2) < 0.01
    assert abs(modified - 2 / 1.1) < 0.01


class FakeGateway:
    def __init__(self, cash: str = "100000"):
        self.cash = cash
        self.catalog = [
            {"ticker": f"RU0{i}", "classCode": "TQCB", "name": f"Биннофарм Групп 001Р-0{i}", "lot": 1,
             "nominal": {"currency": "rub", "value": "1000"}, "aciValue": {"currency": "rub", "value": "10"},
             "maturityDate": "2030-01-01", "apiTradeAvailableFlag": True, "forQualInvestorFlag": False, "requiredTests": []}
            for i in (1, 2, 3)
        ]

    async def call(self, name, arguments):
        if name == "invest_get_positions":
            return json.dumps({"structuredContent": {"money": [{"currency": "rub", "value": self.cash}]}})
        if name == "invest_get_market_values":
            return json.dumps({"structuredContent": {"instruments": [
                {"ticker": f"RU0{i}", "classCode": "TQCB", "values": [
                    {"type": "INSTRUMENT_VALUE_LAST_PRICE", "value": {"value": "99"}},
                    {"type": "INSTRUMENT_VALUE_YIELD", "value": {"value": str(18 + i)}}]}
                for i in (1, 2, 3)]}})
        raise AssertionError(name)

    async def full_bond_catalog(self, arguments):
        return self.catalog


class FakeKnowledge:
    def __init__(self, rating: str):
        self.rating = rating

    async def call(self, name, arguments):
        return json.dumps({"matches": [{"object_name": "ООО Биннофарм Групп", "agency": "Эксперт РА", "rating": self.rating}]})


def _build(rating: str, criteria: dict, declaration=None):
    return asyncio.run(build_portfolio(gateway=FakeGateway(), knowledge=FakeKnowledge(rating), account_id="acc",
                                       criteria=criteria, event_sink=None, declaration=declaration))


def test_builder_refuses_to_relax_rating_band():
    text, basket, table, suggestion = _build("ruA-", {"sector": "pharma", "objective": "max_yield", "rating_min": "BBB-", "rating_max": "BBB+"})
    assert basket is None and table is None
    assert "Ближайший к вашему условию — A-" in text
    assert suggestion == "Собери из A-"


def test_builder_splits_free_cash_into_lots_within_budget():
    text, basket, table, _ = _build("ruA-", {"sector": "pharma", "objective": "max_yield", "rating_min": "A-"})
    assert basket is not None
    # не больше двух выпусков одного эмитента, самые доходные первыми
    assert [leg.name for leg in basket.legs] == ["Биннофарм Групп 001Р-03", "Биннофарм Групп 001Р-02"]
    unit = 0.99 * 1000 + 10
    assert sum(leg.quantity for leg in basket.legs) == int(100000 * 0.985 // unit)
    assert basket.total_rub <= basket.budget_rub <= 100000
    assert all(abs(leg.amount_rub - leg.quantity * unit) < 0.01 for leg in basket.legs)


def test_declaration_issuer_limit_caps_investment_and_offers_override():
    from bond_agent.declaration import InvestmentDeclaration

    rules = InvestmentDeclaration(max_issuer_share_pct=10, min_issues=10, min_rating="A-", horizon_months=120)
    text, basket, _, suggestion = _build("ruA-", {"sector": "pharma", "objective": "max_yield"}, rules)
    assert basket is not None
    assert basket.total_rub <= basket.budget_rub * 0.10 + 0.01
    assert basket.warnings == []
    assert "не больше 10%" in text and "минимум 10 выпусков" in text
    assert suggestion == "Собери на весь баланс без лимита на эмитента"

    _, full, _, _ = _build("ruA-", {"sector": "pharma", "objective": "max_yield", "override_issuer_limit": True}, rules)
    assert full.total_rub > basket.budget_rub * 0.9


def test_declaration_rating_floor_applies_when_client_did_not_name_one():
    from bond_agent.declaration import InvestmentDeclaration

    _, basket, _, suggestion = _build("ruBBB", {"sector": "pharma", "objective": "max_yield"},
                                      InvestmentDeclaration(min_rating="A-", horizon_months=120))
    assert basket is None and suggestion == "Собери из BBB"


def test_automatic_core_prefers_a_band_while_stricter_profile_wins():
    from bond_agent.declaration import InvestmentDeclaration
    grades = {"Компания0": "A-", "Компания1": "A", "Компания2": "A+", "Компания3": "A+",
              "Компания4": "AA-", "Компания5": "AAA"}
    class Gateway(FakeGateway):
        async def full_bond_catalog(self, args):
            template = self.catalog[0]
            return [{**template, "ticker": f"B{i}", "name": f"Компания{i} 001Р-01"} for i in range(6)]
        async def call(self, name, args):
            if name != "invest_get_market_values":
                return await super().call(name, args)
            return json.dumps({"structuredContent": {"instruments": [
                {"ticker": f"B{i}", "classCode": "TQCB", "values": [
                    {"type": "INSTRUMENT_VALUE_LAST_PRICE", "value": {"value": "99"}},
                    {"type": "INSTRUMENT_VALUE_YIELD", "value": {"value": str(18 + i / 2)}}]} for i in range(6)]}})
    class Knowledge:
        async def call(self, name, args):
            return json.dumps({"matches": [{"object_name": args["query"], "agency": "АКРА", "rating": grades[args["query"]]}]})
    for floor, expected in [("A-", {"A-", "A"}), ("AA-", {"AA-", "AAA"})]:
        declaration = InvestmentDeclaration(min_rating=floor, horizon_months=120, min_issues=2, max_issuer_share_pct=100)
        _, basket, _, _ = asyncio.run(build_portfolio(gateway=Gateway(), knowledge=Knowledge(), account_id="acc",
            criteria={"core": True, "objective": "balanced", "max_issues": 2}, declaration=declaration, event_sink=None))
        assert basket is not None
        assert {leg.rating.split(" · ")[0] for leg in basket.legs} == expected


def test_purchase_intent_amounts_and_table_targets():
    from types import SimpleNamespace

    from bond_agent.purchase import _amount, _table_targets, is_bare_confirmation, is_purchase_request

    assert is_purchase_request("Покупай все 5")
    assert is_purchase_request("купи РЖД 30 на 50 000 ₽")
    assert not is_purchase_request("Какие ОФЗ гасятся до 2028 года?")
    assert is_bare_confirmation("Подтверждаю") and is_bare_confirmation("да, покупай") is False
    assert _amount("купи РЖД 30 на 50 000 ₽") == (Decimal("50000"), None)
    assert _amount("бери все по 10к") == (None, Decimal("10000"))
    assert _amount("купи на 1,5 млн") == (Decimal("1500000"), None)
    assert _amount("покупай все 5") == (None, None)

    table = SimpleNamespace(
        columns=["Выпуск", "Тикер", "ISIN", "Рейтинг"],
        rows=[["ОФЗ 29015", "SU29015RMFS9", "RU000A0JVW48", "AAA"],
              ["РЖД 30", "RU000A0JUAH8", "RU000A0JUAH8", "AAA"],
              ["РЖД 28", "RU000A0JTU85", "RU000A0JTU85", "AAA"],
              ["ПИК-Корпорация 001Р-06", "RU000A10", "RU000A10ABCD", "A"]],
    )
    assert [t["name"] for t in _table_targets(table, "Покупай все")] == ["ОФЗ 29015", "РЖД 30", "РЖД 28", "ПИК-Корпорация 001Р-06"]
    assert [t["name"] for t in _table_targets(table, "покупай первые 2")] == ["ОФЗ 29015", "РЖД 30"]
    assert [t["name"] for t in _table_targets(table, "купи РЖД 30 на 50 000")] == ["РЖД 30"]

    # Нажатие на строку подборки: полное название — только эта строка, хотя «001Р» есть и у соседей.
    pick = SimpleNamespace(columns=["Выпуск", "Рейтинг"], rows=[["Группа ЛСР БО 001Р-11", "A"], ["Борец Капитал 001Р-08", "A-"],
                                                               ["Биннофарм Групп 001Р-06", "A-"]])
    assert [t["name"] for t in _table_targets(pick, "Купи 1 штуку Группа ЛСР БО 001Р-11")] == ["Группа ЛСР БО 001Р-11"]
    assert [t["name"] for t in _table_targets(pick, "Купи Борец Капитал 001Р-08 на 5000")] == ["Борец Капитал 001Р-08"]


def test_discovery_filters_follow_the_request():
    from bond_agent.bond_research import discovery_filters, sane_yield

    today = date(2026, 11, 14)
    assert discovery_filters("Подбери ОФЗ с погашением до 2029 года", today) == {
        "kind": "ofz", "maturity_to": date(2028, 12, 31), "min_rating": None, "issuer": None}
    assert discovery_filters("Найди корпоративные облигации с рейтингом от AA", today)["kind"] == "corporate"
    assert discovery_filters("Найди корпоративные облигации с рейтингом от АА", today)["min_rating"] == "AA"
    assert discovery_filters("подбери облигации на 2 года не ниже A-", today) == {
        "kind": None, "maturity_to": today + timedelta(days=round(2 * 365.25)), "min_rating": "A-", "issuer": None}
    assert discovery_filters("Подбери облигации Газпрома", today)["issuer"] == "Газпрома"
    assert discovery_filters("Покажи облигации с самой высокой доходностью", today)["issuer"] is None
    assert [sane_yield(v) for v in ("15.8", "0", "108.8", None, "abc")] == [15.8, None, None, None, None]


class DiscoveryGateway:
    def __init__(self):
        def bond(ticker, name, maturity):
            return {"ticker": ticker, "classCode": "TQOB" if ticker.startswith("SU") else "TQCB", "name": name,
                    "isin": ticker, "maturityDate": maturity, "nominal": {"currency": "rub"}, "apiTradeAvailableFlag": True}
        self.catalog = [bond("SU26238", "ОФЗ 26238", "2028-06-01"), bond("SU29015", "ОФЗ 29015", "2028-10-18"),
                        bond("RU0RZD", "РЖД 30", "2028-11-07"), bond("RU0MAG", "Магаданская область ГО2023", "2028-09-20")]
        self.yields = {"SU26238": "14.1", "SU29015": "0", "RU0RZD": "15.8", "RU0MAG": "16.1"}

    async def full_bond_catalog(self, args, *, allow_recent=False):
        return [r for r in self.catalog if r["maturityDate"] <= args["maturityDateTo"]]

    async def call(self, name, arguments):
        assert name == "invest_get_market_values"
        return json.dumps({"content": [{"type": "text", "text": json.dumps({"instruments": [
            {"ticker": i.split("_")[0], "classCode": i.split("_")[1], "values": [
                {"type": "INSTRUMENT_VALUE_LAST_PRICE", "value": {"value": "98"}},
                {"type": "INSTRUMENT_VALUE_YIELD", "value": {"value": self.yields[i.split("_")[0]]}}]}
            for i in arguments["instrumentId"]]})}]})


class TableSink:
    def __init__(self):
        self.tables = []

    def call(self, name, arguments):
        self.tables.append(arguments)


def test_discovery_returns_only_ofz_when_asked():
    from bond_agent.bond_research import research_bond_candidates

    tables = TableSink()
    text = asyncio.run(research_bond_candidates(
        gateway=DiscoveryGateway(), knowledge=FakeKnowledge("ruAA"), local_tools=tables, declaration=None,
        event_sink=None, question="Подбери ОФЗ с погашением до 2029 года"))
    rows = tables.tables[0]["rows"]
    assert [r[0] for r in rows] == ["ОФЗ 26238", "ОФЗ 29015"]
    assert rows[0][5] == "14.10" and rows[1][5] == "—"
    assert text == "Подобрал 2 выпуска: ОФЗ, погашение до 31.12.2028. Чтобы купить, нажмите «Купи все»."


class RatingsByIsin:
    def __init__(self, ratings):
        self.ratings = ratings

    async def call(self, name, arguments):
        rating = self.ratings.get(arguments["query"])
        return json.dumps({"matches": [{"agency": "АКРА", "rating": rating}] if rating else []})


def test_discovery_keeps_checking_issuers_until_rating_floor_is_met():
    from bond_agent.bond_research import research_bond_candidates

    gateway = DiscoveryGateway()
    junk = [{"ticker": f"RU0J{i:02d}", "classCode": "TQCB", "name": f"Мусор{i} БО-01", "isin": f"RU0J{i:02d}",
             "maturityDate": "2028-05-01", "nominal": {"currency": "rub"}, "apiTradeAvailableFlag": True} for i in range(20)]
    gateway.catalog += junk
    gateway.yields.update({row["ticker"]: "30" for row in junk})
    ratings = {row["isin"]: "ruBBB" for row in junk} | {"RU0RZD": "AAA(RU)"}
    tables = TableSink()
    text = asyncio.run(research_bond_candidates(
        gateway=gateway, knowledge=RatingsByIsin(ratings), local_tools=tables, declaration=None,
        event_sink=None, question="Найди корпоративные облигации с рейтингом от AA"))
    assert text.startswith("Подобрал 1 выпуск: корпоративные облигации")
    assert [r[0] for r in tables.tables[0]["rows"]] == ["РЖД 30"]


def test_corporate_discovery_filters_sectors_and_horizon_before_quoting():
    from datetime import timedelta
    from bond_agent.bond_research import research_bond_candidates
    from bond_agent.declaration import InvestmentDeclaration

    class Gateway(DiscoveryGateway):
        async def full_bond_catalog(self, args, *, allow_recent=False):
            assert allow_recent
            return self.catalog

        async def call(self, name, arguments):
            assert arguments["instrumentId"] == ["RU0RZD_TQCB"]
            return await super().call(name, arguments)

    gateway = Gateway()
    today = date.today()
    template = gateway.catalog[2]
    gateway.catalog = [
        {**template, "maturityDate": (today + timedelta(days=100)).isoformat()},
        {**template, "ticker": "GTLK", "name": "ГТЛК 001Р-01", "maturityDate": (today + timedelta(days=160)).isoformat()},
        {**template, "ticker": "A101", "name": "А101 001Р-01", "maturityDate": (today + timedelta(days=160)).isoformat()},
        {**template, "ticker": "LONG", "name": "Лента 001Р-01", "maturityDate": (today + timedelta(days=430)).isoformat()},
    ]
    tables = TableSink()
    declaration = InvestmentDeclaration(confirmed=True, horizon_months=12, min_rating="A-",
                                       excluded_sectors=["Лизинг", "Девелопмент"])
    asyncio.run(research_bond_candidates(
        gateway=gateway, knowledge=RatingsByIsin({"RU0RZD": "ruA-"}), local_tools=tables,
        declaration=declaration, event_sink=None,
        question="Найди 5 корпоративных облигаций до 2 лет по моему профилю",
    ))
    assert tables.tables[0]["instrument_ids"] == ["RU0RZD_TQCB"]


@pytest.mark.parametrize("size", [5, 41])
def test_research_quotes_use_rest_and_recover_incomplete_response(monkeypatch, size):
    from types import SimpleNamespace
    from bond_agent import bond_research

    ids = [f"B{i}_TQCB" for i in range(size)]
    rest_calls, mcp_calls, observed = [], [], []
    partial = False
    settings = object()

    def instrument(ticker, values):
        return {"ticker": ticker, "classCode": "TQCB", "values": [
            {"type": "INSTRUMENT_VALUE_LAST_PRICE", "value": values[0]},
            {"type": "INSTRUMENT_VALUE_YIELD", "value": values[1]},
        ]}

    async def rest(s, service, method, payload):
        assert s is settings and service == "MarketDataService" and method == "GetMarketValues"
        rest_calls.append(payload["instrumentId"])
        return {"instruments": [
            instrument(i.split("_")[0], [{"units": "97", "nano": 120000000}, {"units": "18", "nano": 650000000}])
            for i in (ids[:-1] if partial else ids)
        ]}

    class Gateway:
        async def call(self, name, arguments):
            assert name == "invest_get_market_values"
            mcp_calls.extend(arguments["instrumentId"])
            rows = [instrument(i.split("_")[0], [{"value": "97.12"}, {"value": "18.65"}])
                    for i in arguments["instrumentId"]]
            return json.dumps({"content": [{"type": "text", "text": json.dumps({"instruments": rows})}]})

    monkeypatch.setattr(bond_research, "invest_read", rest)
    knowledge = SimpleNamespace(remember_market_values=lambda batch, rows: observed.append((batch, len(rows))))
    initial = asyncio.run(bond_research._research_market(Gateway(), knowledge, ids, settings))
    assert not mcp_calls and rest_calls == [ids] and observed == [(ids, size)]
    assert initial["B0", "TQCB"]["price"] == "97.12" and initial["B0", "TQCB"]["yield"] == "18.65"

    partial = True
    fallback = asyncio.run(bond_research._research_market(Gateway(), knowledge, ids, settings))
    assert fallback == initial and mcp_calls == ids and observed == [(ids, size)]


def test_trade_rejection_keeps_broker_text():
    from bond_agent.trading import TradeRejected, _decode_mcp_result, friendly_trade_error

    raw = json.dumps({"isError": True, "content": [{"type": "text", "text": "30079: Instrument is not available for trading"}]})
    try:
        _decode_mcp_result(raw, "Отправка заявки")
    except TradeRejected as exc:
        message = friendly_trade_error(exc)
    assert message == "Сейчас нет торгов — повторите в будни с 10:00 до 18:40 МСК."


class ClosedMarketGateway(FakeGateway):
    async def call(self, name, arguments):
        if name == "invest_get_trading_statuses":
            return json.dumps({"structuredContent": {"tradingStatuses": [
                {"ticker": i.split("_")[0], "classCode": i.split("_")[1], "marketOrderAvailableFlag": False}
                for i in arguments["instrumentId"]]}})
        return await super().call(name, arguments)


def test_builder_does_not_prepare_orders_when_market_is_closed():
    text, basket, _, _ = asyncio.run(build_portfolio(
        gateway=ClosedMarketGateway(), knowledge=FakeKnowledge("ruA-"), account_id="acc",
        criteria={"sector": "pharma", "objective": "max_yield", "rating_min": "A-"}, event_sink=None))
    assert basket is None and "нет торгов" in text and "10:00" in text


def test_broker_json_is_reduced_to_message():
    from bond_agent.trading import TradeRejected, _decode_mcp_result, friendly_trade_error

    raw = json.dumps({"isError": True, "content": [{"type": "text", "text": json.dumps(
        {"type": "INVALID_ARGUMENT", "message": "Instrument is not available for trading", "hint": "Check GetTradingStatus."})}]})
    try:
        _decode_mcp_result(raw, "Отправка заявки")
    except TradeRejected as exc:
        message, detail = friendly_trade_error(exc), exc.detail
    assert detail == "Instrument is not available for trading"
    assert message.startswith("Сейчас нет торгов")


def test_skipped_issues_fit_in_one_sentence():
    from bond_agent.purchase import _skipped_text

    text = _skipped_text([("closed", "ВСК 1P-04R"), ("closed", "Европлан 001P-09"), ("closed", "ФПК 002P-01"),
                          ("closed", "РЖД 30"), ("no_money", "ПГК 003P-01")], Decimal("839.91"), Decimal("1016"))
    assert text == ("Сейчас нет торгов по 4 выпускам — биржа открыта по будням с 10:00 до 18:40 МСК. "
                    "На ПГК 003P-01 не хватает денег: свободно 840 ₽, лот от 1 016 ₽.")


def test_brands_keep_row_order_and_survive_failures(monkeypatch):
    from bond_agent import brands

    async def fake_rest(settings, service, method, payload):
        if payload["id"] == "BAD":
            raise RuntimeError("boom")
        return {"instrument": {"brand": {"logoName": f"{payload['id'].lower()}.png", "logoBaseColor": "#00A651"}}}

    monkeypatch.setattr(brands, "_rest", fake_rest)
    brands._cache.clear()
    found = asyncio.run(brands.brands_for(None, ["SU26236_TQOB", None, "BAD_TQCB"]))
    assert found == [{"logo": "su26236.png", "color": "#00A651"}, None, None]


def test_purchase_understands_names_pieces_and_other_assets():
    from bond_agent.agent import _amount_tail
    from bond_agent.purchase import _pieces, issuer_after_asset, name_query, non_bond_asset, stem

    assert name_query("Купи ОФЗ 26238 на 50 000 рублей") == "ОФЗ 26238"
    assert name_query("Купи 10 штук ОФЗ 26212") == "ОФЗ 26212"
    assert name_query("Купи 3 штуки ОФЗ 26241 по рыночной цене") == "ОФЗ 26241"
    assert name_query("Купи ОФЗ 26241 по текущей рыночной цене на 5000 рублей") == "ОФЗ 26241"
    assert name_query("Купи облигации Газпрома на 30000") == "Газпрома"
    assert name_query("Покупай все 5") == "5"
    assert _pieces("Купи 10 штук ОФЗ 26212") == 10 and _pieces("купи 5 облигаций РЖД") == 5 and _pieces("Купи ОФЗ 26212") is None
    assert [stem(w) for w in ("Газпрома", "Сбера", "Роснефти", "РЖД", "ОФЗ")] == ["газпром", "сбер", "роснефт", "ржд", "офз"]
    assert non_bond_asset("Хочу купить акции Сбера на 100 тысяч") == "акции"
    assert non_bond_asset("купи доллары") == "валюту"
    assert non_bond_asset("купи облигации Сбера") is None
    assert issuer_after_asset("Хочу купить акции Сбера на 100 тысяч") == "Сбера"
    assert _amount_tail("Купи облигации Газпрома на 30000") == " на 30000 ₽"
    assert _amount_tail("купи самую доходную на 2 года") == ""


def test_discovery_filters_by_issuer():
    from bond_agent.bond_research import research_bond_candidates

    gateway = DiscoveryGateway()
    gateway.catalog.append({"ticker": "RU0GAZ", "classCode": "TQCB", "name": "Газпром капитал БО-001Р-07", "isin": "RU0GAZ",
                            "maturityDate": "2028-05-01", "nominal": {"currency": "rub"}, "apiTradeAvailableFlag": True})
    gateway.yields["RU0GAZ"] = "15.2"
    tables = TableSink()
    text = asyncio.run(research_bond_candidates(
        gateway=gateway, knowledge=RatingsByIsin({"RU0GAZ": "AAA(RU)"}), local_tools=tables, declaration=None,
        event_sink=None, question="Подбери облигации Газпрома"))
    assert [r[0] for r in tables.tables[0]["rows"]] == ["Газпром капитал БО-001Р-07"]
    assert text.startswith("Подобрал 1 выпуск: облигации «Газпрома»")


def test_pieces_are_not_an_amount_and_questions_are_not_names():
    from bond_agent.purchase import QUESTION_WORDS, _amount, _pieces, name_query

    text = "Купи ОФЗ 26238 и ОФЗ 26212 по 1 штуке"
    assert _amount(text) == (None, None) and _pieces(text) == 1
    assert name_query(text) == "ОФЗ 26238 и ОФЗ 26212"
    assert QUESTION_WORDS.search("Что купить на 1500 рублей?") and not QUESTION_WORDS.search("Купи ОФЗ 26238 на 1000")


def test_all_money_is_not_all_bonds():
    from types import SimpleNamespace

    from bond_agent.purchase import _refs_all, _table_targets

    table = SimpleNamespace(columns=["Выпуск", "Тикер"], rows=[["ОФЗ 26236", "SU26236RMFS8"], ["ОФЗ 26212", "SU26212RMFS9"]])
    assert _refs_all("Купи все") and not _refs_all("Купи ОФЗ 26238 на все деньги")
    assert _table_targets(table, "Купи ОФЗ 26238 на все деньги") == []
    assert [t["name"] for t in _table_targets(table, "купи последнюю")] == ["ОФЗ 26212"]


class IssuerLevelRatings:
    """Репозиторий Банка России: у рейтинга компании нет ISIN — по ISIN выпуска поиск пуст."""

    def __init__(self):
        self.queries = []

    async def call(self, name, arguments):
        self.queries.append(arguments["query"])
        if arguments["query"].startswith("RU0"):
            return json.dumps({"matches": []})
        return json.dumps({"matches": [
            {"agency": "АКРА (АО)", "rating": "AAA(RU)", "object_name": "ОАО \"РЖД\"", "isin": ""},
            {"agency": "АКРА (АО)", "rating": "ruBB", "object_name": "Магаданская область", "isin": ""},
        ]})


def test_discovery_finds_issuer_rating_when_the_issue_has_none():
    """Ручной тест 3 декабря 2026: «купи облигации Азот» — у ГК Азот A+ от двух агентств, а чат ответил «рейтинга не нашёл»."""
    from bond_agent.bond_research import research_bond_candidates

    knowledge = IssuerLevelRatings()
    tables = TableSink()
    text = asyncio.run(research_bond_candidates(
        gateway=DiscoveryGateway(), knowledge=knowledge, local_tools=tables, declaration=None,
        event_sink=None, question="Найди корпоративные облигации с рейтингом от AA"))
    assert text.startswith("Подобрал 1 выпуск"), text
    assert [r[0] for r in tables.tables[0]["rows"]] == ["РЖД 30"]
    assert "RU0RZD" in knowledge.queries and any(not q.startswith("RU0") for q in knowledge.queries)


def test_no_rating_message_counts_issuers_in_russian():
    from bond_agent.bond_research import research_bond_candidates

    class NoRatings:
        async def call(self, name, arguments):
            return json.dumps({"matches": []})

    gateway = DiscoveryGateway()
    gateway.catalog = [r for r in gateway.catalog if r["ticker"] == "RU0RZD"]
    text = asyncio.run(research_bond_candidates(
        gateway=gateway, knowledge=NoRatings(), local_tools=TableSink(), declaration=None,
        event_sink=None, question="Найди корпоративные облигации с рейтингом от AA"))
    assert text.startswith("Проверил рейтинги 1 из 1 эмитента"), text

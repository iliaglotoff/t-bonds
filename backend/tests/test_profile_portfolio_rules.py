"""Портфель по профилю: доля ОФЗ, коридор рейтинга, исключённые отрасли и поиск компаний с рейтингом."""

import asyncio
import json
from datetime import date, timedelta

from bond_agent.bond_research import band_priority, profile_band
from bond_agent.declaration import DeclarationStore, InvestmentDeclaration
from bond_agent.instructions import parse_instruction
from bond_agent.portfolio_builder import bond_sector, build_portfolio, sector_key, setup_criteria
from bond_agent.rebalance_policy import BondSnapshot, target_eligible
from bond_agent.rebalance_sources import sector_allowed
from decimal import Decimal


def _row(ticker: str, name: str, gov: bool = False) -> dict:
    return {"ticker": ticker, "classCode": "TQOB" if gov else "TQCB", "name": name, "lot": 1,
            "nominal": {"currency": "rub", "value": "1000"}, "aciValue": {"currency": "rub", "value": "10"},
            "maturityDate": "2029-01-01", "apiTradeAvailableFlag": True, "forQualInvestorFlag": False, "requiredTests": []}


class Market:
    """Каталог: ОФЗ с доходностью 15% и компании с заданными рейтингом и доходностью."""

    def __init__(self, companies: list[tuple[str, str, float]], ofz: int = 4, cash: str = "100000"):
        self.cash = cash
        self.ratings = {name: grade for name, grade, _ in companies}
        self.rows = [_row(f"SU2624{i}RMFS0", f"ОФЗ 2624{i}", gov=True) for i in range(ofz)]
        self.yields = {f"SU2624{i}RMFS0": 15.0 + i / 10 for i in range(ofz)}
        for i, (name, _, y) in enumerate(companies):
            self.rows.append(_row(f"RU{i:03d}", f"{name} 001Р-01"))
            self.yields[f"RU{i:03d}"] = y
        self.lookups: list[str] = []

    async def full_bond_catalog(self, arguments):
        return self.rows

    async def call(self, name, arguments):
        if name == "invest_get_positions":
            return json.dumps({"structuredContent": {"money": [{"currency": "rub", "value": self.cash}]}})
        if name == "invest_get_market_values":
            return json.dumps({"structuredContent": {"instruments": [
                {"ticker": r["ticker"], "classCode": r["classCode"], "values": [
                    {"type": "INSTRUMENT_VALUE_LAST_PRICE", "value": {"value": "99"}},
                    {"type": "INSTRUMENT_VALUE_YIELD", "value": {"value": str(self.yields[r["ticker"]])}}]}
                for r in self.rows]}})
        if name == "lookup_credit_ratings":
            query = arguments["query"]
            self.lookups.append(query)
            grade = self.ratings.get(query)
            return json.dumps({"matches": [{"object_name": query, "agency": "АКРА", "rating": grade}] if grade else []})
        raise AssertionError(name)


def _build(market: Market, **profile):
    declaration = InvestmentDeclaration(**{"min_rating": "A-", "horizon_months": 120, "min_issues": 10,
                                           "max_issuer_share_pct": 10, **profile})
    criteria = setup_criteria(declaration, Decimal(market.cash))

    class Knowledge:
        async def call(self, name, arguments):
            return await market.call(name, arguments)
    _, basket, _, _ = asyncio.run(build_portfolio(gateway=market, knowledge=Knowledge(), account_id="acc", criteria=criteria,
                                                  event_sink=None, declaration=declaration, allow_closed=True))
    assert basket is not None
    total = sum(leg.amount_rub for leg in basket.legs)
    gov = sum(leg.amount_rub for leg in basket.legs if leg.name.startswith("ОФЗ")) / basket.budget_rub * 100
    companies = [leg for leg in basket.legs if not leg.name.startswith("ОФЗ")]
    return basket, gov, companies, total


def _companies(n: int, grade: str = "A", start: float = 18.0) -> list[tuple[str, str, float]]:
    return [(f"Компания{i}", grade, start + i / 100) for i in range(n)]


def test_no_ofz_spreads_money_over_enough_companies():
    basket, gov, companies, total = _build(Market(_companies(14)), max_gov_share_pct=0)
    assert gov == 0
    assert len(companies) >= 10  # 100% / 10% на компанию, и запас на остаток от округления лотов
    assert all(leg.amount_rub <= basket.budget_rub * 0.10 + 0.01 for leg in companies)
    assert total >= basket.budget_rub * 0.97
    assert basket.warnings == []


def test_ofz_ceiling_leaves_the_rest_to_companies():
    basket, gov, companies, _ = _build(Market(_companies(14)), max_gov_share_pct=20)
    assert 0 < gov <= 20.01
    assert len(companies) >= 8
    assert all(leg.amount_rub <= basket.budget_rub * 0.10 + 0.01 for leg in companies)


def test_ofz_floor_is_kept():
    basket, gov, companies, _ = _build(Market(_companies(14)), min_gov_share_pct=50)
    assert gov >= 49.5
    assert sum(leg.amount_rub for leg in companies) <= basket.budget_rub * 0.505


def test_without_bounds_ofz_take_what_companies_cannot():
    basket, gov, companies, total = _build(Market(_companies(3)))
    assert len(companies) == 3
    assert 65 <= gov <= 73  # три компании по 10%, остальное — ОФЗ
    assert total >= basket.budget_rub * 0.97


def test_no_ofz_and_too_few_companies_keeps_cash_and_says_so():
    basket, gov, companies, total = _build(Market(_companies(4)), max_gov_share_pct=0)
    assert gov == 0 and len(companies) == 4
    assert total <= basket.budget_rub * 0.41
    assert any("ОФЗ по профилю не покупаем" in w for w in basket.warnings)


def test_aggressive_profiles_buy_their_own_band():
    market = Market([(f"Надёжная{i}", "AA", 16.5) for i in range(6)] + [(f"Средняя{i}", "A", 18.0) for i in range(6)]
                    + [(f"Доходная{i}", "BBB", 22.0) for i in range(12)])
    _, _, companies, _ = _build(market, min_rating="BBB-")
    grades = {leg.rating.split(" · ")[0] for leg in companies}
    assert grades == {"BBB"}
    _, _, rational, _ = _build(Market(market_companies := [(f"Средняя{i}", "A", 18.0) for i in range(12)]
                                      + [(f"Доходная{i}", "BBB", 21.0) for i in range(12)]), min_rating="A-")
    assert {leg.rating.split(" · ")[0] for leg in rational} == {"A"}
    assert market_companies


def test_rating_checks_continue_past_low_rated_high_yield_issuers():
    market = Market([(f"Слабая{i}", "BB", 21.5) for i in range(40)] + _companies(12, "A", 18.0))
    _, _, companies, _ = _build(market, min_rating="A-")
    assert len(companies) >= 8
    assert len(market.lookups) > 28


def test_excluded_sectors_use_the_issuer_map():
    market = Market([("А101", "A", 19.0), ("ГТЛК", "A", 19.1), ("ДелоПортс", "A", 19.2)] + _companies(12))
    _, _, companies, _ = _build(market, excluded_sectors=["девелопмент", "лизинг", "транспорт"])
    names = {leg.name.split(" ")[0] for leg in companies}
    assert not names & {"А101", "ГТЛК", "ДелоПортс"}


def test_sector_map_covers_questionnaire_sectors():
    for term in ("IT", "АПК", "банки", "девелопмент", "лизинг", "металлургия", "нефтегаз", "ритейл", "связь",
                 "транспорт", "химия", "энергетика"):
        assert sector_key(term) is not None, term
    assert bond_sector("А101 БО-001Р-02") == "development"
    assert bond_sector("ГТЛК БО 002P-09") == "leasing"
    assert bond_sector("ВТБ Лизинг 001P") == "leasing"
    assert bond_sector("Нижнекамскнефтехим 001P") == "chemicals"
    assert not sector_allowed("ДелоПортс БО 001P-05", ["транспорт"])
    assert sector_allowed("ДелоПортс БО 001P-05", ["банки"])


def test_profile_bands():
    assert profile_band("A-") is None and profile_band("AAA") is None
    assert profile_band("BBB+") == ("BBB+", "A-", "A")
    assert profile_band("BB-") == ("BB-", "BB", "BB+")
    assert band_priority("ruBBB", "BBB-") > band_priority("A(RU)", "BBB-")
    assert band_priority("A(RU)", "A-") > band_priority("AA(RU)", "A-")


def _bond(grade: str, government: bool = False) -> BondSnapshot:
    today = date.today()
    return BondSnapshot(
        instrument_id="X_TQCB", name="ОФЗ 1" if government else "Компания 001P", issuer="офз" if government else "компания",
        rating=grade, maturity=today + timedelta(days=700), nominal=Decimal(1000), accrued=Decimal(10),
        bid_pct=Decimal(99), ask_pct=Decimal("99.1"), ask_lots=100, bid_lots=100, yield_pct=19.0 if not government else 15.0,
        government=government, benchmark_yield_pct=15.0)


def test_rebalance_follows_the_same_band_and_ofz_ban():
    today = date.today()
    aggressive = InvestmentDeclaration(min_rating="BBB-", horizon_months=60)
    assert target_eligible(_bond("BBB"), aggressive, today)
    assert not target_eligible(_bond("AA"), aggressive, today)
    rational = InvestmentDeclaration(min_rating="A-", horizon_months=60)
    assert not target_eligible(_bond("BBB"), rational, today)
    assert target_eligible(_bond("AAA", government=True), rational, today)
    banned = InvestmentDeclaration(min_rating="A-", horizon_months=60, max_gov_share_pct=0)
    assert not target_eligible(_bond("AAA", government=True), banned, today)


def test_ofz_bounds_in_profile_and_instructions(tmp_path):
    assert InvestmentDeclaration(min_gov_share_pct=50, max_gov_share_pct=20).min_gov_share_pct == 20
    store = DeclarationStore(tmp_path / "declaration.json")
    store.save_draft({"min_gov_share_pct": 30})
    banned = store.add_instruction("Не покупать ОФЗ", kind="gov_share", value="max:0")
    assert (banned.max_gov_share_pct, banned.min_gov_share_pct) == (0, 0)
    restored = store.remove_instruction(banned.instructions[-1].id)
    assert (restored.max_gov_share_pct, restored.min_gov_share_pct) == (100, 30)
    floor = store.add_instruction("Держи не меньше 40% в ОФЗ", kind="gov_share", value="40")
    assert (floor.min_gov_share_pct, floor.max_gov_share_pct) == (40, 100)
    assert parse_instruction("Собирай без ОФЗ").raw == "max:0"
    assert parse_instruction("Держи в ОФЗ не больше 20%").raw == "max:20"
    assert parse_instruction("Держи не меньше 30% в ОФЗ").raw == "30"


def test_series_of_one_company_share_its_issuer_limit():
    from bond_agent.portfolio_builder import _issuer
    for name, issuer in [("Селигдар GOLD01", "Селигдар"), ("Селигдар 001Р-03", "Селигдар"), ("Аэрофлот П02-БО-01", "Аэрофлот"),
                         ("РЖД ЗО28-1-Р", "РЖД"), ("Банк ВТБ Б-1-359", "Банк ВТБ"), ("АЛЬФА-БАНК Б2Р30", "АЛЬФА-БАНК"),
                         ("Аэрофьюэлз002Р-06", "Аэрофьюэлз"), ("АЛИУМ01Р1", "АЛИУМ"), ("ВЕРАТЕК-01", "ВЕРАТЕК"),
                         ("ТГК-14 001Р-05", "ТГК-14"), ("Магаданская область ГО2022", "Магаданская область")]:
        assert _issuer(name) == issuer, name


def test_indexed_and_floating_bonds_stay_out_of_the_profile_portfolio():
    market = Market(_companies(14))
    market.rows[5]["indexedNominalFlag"] = True
    market.rows[6]["floatingCouponFlag"] = True
    skipped = {market.rows[5]["name"], market.rows[6]["name"]}
    _, _, companies, _ = _build(market)
    assert not {leg.name for leg in companies} & skipped


def test_spread_cap_follows_the_bond_rating():
    from bond_agent.bond_research import spread_cap_pp
    assert [spread_cap_pp(g) for g in ("AAA", "AA-", "A+", "A-", "BBB+", "BBB-", "BB")] == [3, 3, 7, 7, 10, 14, 18]
    # Компания с рейтингом A и доходностью как у BBB в ядро не попадает, даже если порог профиля ниже.
    market = Market([("Подозрительная", "A", 24.0)] + [(f"Доходная{i}", "BBB", 24.0 + i / 100) for i in range(12)])
    _, _, companies, _ = _build(market, min_rating="BBB-")
    assert "Подозрительная" not in {leg.name.split(" ")[0] for leg in companies}



def test_bonds_with_a_test_go_only_to_qualified_investors():
    def market():
        m = Market(_companies(12, "A") + [(f"Тестовая{i}", "BBB", 26.0 + i / 100) for i in range(12)])
        for row in m.rows:
            if row["name"].startswith("Тестовая"):
                row["requiredTests"] = ["bond"]
        return m
    basket, _, companies, _ = _build(market(), min_rating="BBB-")
    assert not any(leg.name.startswith("Тестовая") for leg in companies)
    # Про тест клиенту не сообщаем: сделать с этим на экране портфеля он ничего не может.
    assert not any("теста" in w for w in basket.warnings)
    basket, _, companies, _ = _build(market(), min_rating="BBB-", qualified_investor=True)
    assert any(leg.name.startswith("Тестовая") for leg in companies)

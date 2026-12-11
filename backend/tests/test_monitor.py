from __future__ import annotations

import asyncio
import json
import uuid
from datetime import date, timedelta
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

import mobile_api
from bond_agent import monitor, monitor_store
from bond_agent.config import Settings
from bond_agent.declaration import DeclarationStore, InvestmentDeclaration
from bond_agent.monitor import (
    Account, Collected, Holding, MonitorUnavailable, OfzPoint, cash_threshold, check_issuer_limit, check_maturity,
    check_offers, check_ratings, check_yields, collect, fit_legs, gov_shortfall, held_rating, run_monitor,
)
from bond_agent.monitor_store import EventAction, Finding, MonitorStore, utc_now

TODAY = date(2026, 11, 17)
FORBIDDEN = ("деклараци", "правил", "песочниц", "демо", "тестов")


def holding(name: str, quantity: int, unit: float, **extra) -> Holding:
    ticker = extra.pop("ticker", "RU" + uuid.uuid4().hex[:6].upper())
    defaults = {"uid": f"uid-{ticker}", "instrument_id": f"{ticker}_TQCB", "nominal": Decimal(1000),
                "maturity": date(2029, 6, 1)}
    return Holding(name=name, quantity=quantity, unit=Decimal(str(unit)), **{**defaults, **extra})


def account(cash: float, *holdings: Holding) -> Account:
    return Account(account_id="acc", cash=Decimal(str(cash)), holdings=list(holdings))


def profile(**fields) -> InvestmentDeclaration:
    return InvestmentDeclaration(**{"confirmed": True, "max_issuer_share_pct": 10, "min_rating": "A-", **fields})


def buy(name: str, lots: int, amount: float, instrument_id: str = "SU26238RMFS4_TQOB") -> EventAction:
    return EventAction(side="buy", name=name, instrument_id=instrument_id, quantity=lots, lots=lots, amount_rub=amount)


class FakeSources:
    def __init__(self, acc: Account, *, offers=None, ratings=None, yields=None, curve=None, legs=None, fail=()):
        self.acc, self._offers, self._ratings, self._yields = acc, offers or {}, ratings or {}, yields or {}
        self.curve, self.legs, self.fail = curve or [], legs or [], set(fail)
        self.buys: list[tuple[Decimal, bool]] = []
        self.closed = False

    def _maybe_fail(self, name: str) -> None:
        if name in self.fail:
            raise RuntimeError(f"{name} недоступен")

    async def account(self):
        self._maybe_fail("account")
        return self.acc

    async def offers(self, holdings, today):
        self._maybe_fail("offers")
        return self._offers, True

    async def ratings(self, holdings):
        self._maybe_fail("ratings")
        return self._ratings, True

    async def yields(self, holdings):
        self._maybe_fail("yields")
        return self._yields

    async def ofz_curve(self, today):
        return self.curve

    async def buy_legs(self, amount, acc, *, gov_only):
        self._maybe_fail("buy_legs")
        self.buys.append((amount, gov_only))
        return [leg for leg in self.legs if not gov_only or leg.name.startswith("ОФЗ")]

    async def aclose(self):
        self.closed = True


def _collect(sources, declaration, **kwargs) -> Collected:
    return asyncio.run(collect(sources, declaration, Collected(), today=TODAY, **kwargs))


# ---------- проверки ----------

def test_issuer_over_limit_sells_whole_pieces_back_under_limit():
    acc = account(114_750, holding("Биннофарм Групп 001Р-06", 700, 1007.5, logo="binno.png"),
                  holding("ОФЗ 26238", 200, 900))
    [f] = check_issuer_limit(acc, 10)
    assert f.kind == "issuer_limit" and f.subject == "биннофарм групп"
    assert f.title == "Биннофарм Групп — 70,5% счёта"
    [sell] = f.actions
    assert (sell.side, sell.quantity, sell.lots) == ("sell", 601, 601)   # 605 250 ₽ сверх лимита / 1 007,5 ₽, вверх
    assert sell.amount_rub == 605_507.5 and sell.logo == "binno.png"
    assert "выше лимита 10%" in f.text and "605 508 ₽" in f.text and "доля снизится до 10,0%" in f.text
    assert f.instruments[0].name == "Биннофарм Групп 001Р-06"
    # Те же числа строками «что — сколько»: клиент показывает их вместо абзаца.
    assert [(x.label, x.value) for x in f.facts] == [("Доля компании", "70,5%"), ("Лимит в профиле", "10%"),
                                                     ("После продажи", "10,0%")]
    [notice] = check_issuer_limit(acc, 10, proposals=False)
    assert [(x.label, x.value) for x in notice.facts] == [("Доля компании", "70,5%"), ("Порог уведомления", "10%")]


def test_issuer_limit_exempts_gov_and_takes_largest_issue_first():
    gov_only = account(20_000, holding("ОФЗ 26238", 100, 900), holding("ОФЗ 26243", 100, 900))
    assert check_issuer_limit(gov_only, 10) == []

    acc = account(0, holding("Сегежа Групп 003P-05R", 30, 1000), holding("Сегежа Групп БO-01", 10, 1000),
                  holding("ОФЗ 26238", 60, 1000))
    [f] = check_issuer_limit(acc, 5)   # 40% при лимите 5%: продать на 35 000 ₽
    assert [(a.name, a.quantity) for a in f.actions] == [("Сегежа Групп 003P-05R", 30), ("Сегежа Групп БO-01", 5)]
    # Без идентификатора бумаги сделку предложить нельзя — остаётся только факт.
    blind = account(0, holding("Сегежа Групп 003P-05R", 40, 1000, instrument_id=""), holding("ОФЗ 26238", 60, 1000))
    [info] = check_issuer_limit(blind, 5)
    assert info.actions == [] and "Предлагаю" not in info.text


def test_held_rating_is_cautious_and_ignores_other_companies():
    matches = [
        {"agency": "АКРА", "rating": "A(RU)", "date": "2025-03-01", "subject_name": "ПАО «Сегежа Групп»"},
        {"agency": "АКРА", "rating": "BB-(RU)", "date": "2026-05-12", "subject_name": "ПАО «Сегежа Групп»"},
        {"agency": "Эксперт РА", "rating": "ruBB+", "date": "20.05.2026", "subject_name": "ПАО «Сегежа Групп»"},
        {"agency": "НКР", "rating": "AAA.ru", "date": "2026-06-01", "subject_name": "ПАО «Сбербанк»"},
        {"agency": "Эксперт РА", "rating": "ruAAA", "date": "не найдена", "context": "страница агентства"},
    ]
    best = held_rating(matches, "Сегежа Групп 003P-05R")
    assert best["rating"] == "ruBB+"          # последняя запись каждого агентства, из них лучшая
    assert held_rating(matches, "Самолет БО-П13") is None


def test_rating_below_profile_minimum_proposes_selling_position():
    low = holding("Сегежа Групп 003P-05R", 20, 920)
    fine = holding("Биннофарм Групп 001Р-06", 10, 1000)
    unrated = holding("Новая Компания 001Р-01", 5, 1000)
    gov = holding("ОФЗ 26238", 5, 900)
    ratings = {low.uid: {"rating": "ruBB-", "agency": "АО «Эксперт РА»", "date": "2026-05-12"},
               fine.uid: {"rating": "ruA", "agency": "Эксперт РА", "date": ""},
               gov.uid: {"rating": "ruB", "agency": "x", "date": ""}}
    [f] = check_ratings(account(0, low, fine, unrated, gov), ratings, "A-")
    assert f.kind == "rating" and f.subject == low.uid and f.title == "Сегежа Групп 003P-05R — рейтинг BB-"
    assert "BB- (Эксперт РА, 12.05.2026)" in f.text and "ниже минимального A-" in f.text
    assert "продать 20 шт. на 18 400 ₽" in f.text
    assert [(x.label, x.value) for x in f.facts] == [("Рейтинг", "BB-"), ("Агентство", "Эксперт РА"),
                                                     ("Дата решения", "12.05.2026"), ("Минимум в профиле", "A-")]
    assert [(a.side, a.quantity, a.amount_rub) for a in f.actions] == [("sell", 20, 18_400.0)]
    assert len(check_ratings(account(0, low), ratings, "а-")) == 1          # кириллица в пороге — та же ступень
    assert check_ratings(account(0, low), ratings, "без рейтинга") == []


def test_yield_below_ofz_of_similar_term_names_reference_and_both_numbers():
    curve = [OfzPoint("ОФЗ 26238", date(2029, 5, 16), 14.6), OfzPoint("ОФЗ 26230", date(2039, 3, 16), 13.9)]
    low = holding("РЖД 1Р-25R", 20, 1010, maturity=date(2029, 6, 1))
    near = holding("Газпром капитал БО-07", 10, 1000, maturity=date(2029, 6, 1))
    floater = holding("МТС 002Р-05", 10, 1000, floating=True)
    with_offer = holding("ГТЛК 002Р-03", 10, 1000, call_date=date(2027, 6, 1))
    far = holding("Ростелеком 001Р-06R", 10, 1000, maturity=date(2034, 1, 1))
    gov = holding("ОФЗ 26243", 10, 900)
    yields = {h.uid: y for h, y in ((low, 13.4), (near, 14.2), (floater, 9.0), (with_offer, 9.0), (far, 9.0), (gov, 9.0))}
    [f] = check_yields(account(0, low, near, floater, with_offer, far, gov), yields, curve, TODAY)
    assert f.kind == "yield" and f.title == "РЖД 1Р-25R — доходность 13,4%"
    assert "13,4%" in f.text and "ОФЗ 26238" in f.text and "14,6%" in f.text and "16.05.2029" in f.text
    assert f.actions[0].side == "sell" and f.actions[0].quantity == 20
    assert check_yields(account(0, low), {}, curve, TODAY) == []          # нет надёжной доходности — не сравниваем


def test_offer_and_maturity_within_30_days_are_informational():
    put = holding("Самолет БО-П13", 20, 1000, maturity=date(2028, 1, 1))
    call = holding("Балтийский лизинг БО-П11", 5, 1000, maturity=date(2028, 1, 1))
    later = holding("ГТЛК 002Р-03", 5, 1000, maturity=date(2028, 1, 1))
    offers = {put.uid: (date(2026, 11, 18), False), call.uid: (date(2026, 12, 17), True),
              later.uid: (date(2026, 12, 18), False)}
    found = check_offers(account(0, put, call, later), offers, TODAY)
    assert [f.title for f in found] == ["Самолет БО-П13 — оферта 18.11.2026", "Балтийский лизинг БО-П11 — оферта 17.12.2026"]
    assert "вы можете предъявить 20 шт. к выкупу" in found[0].text and "эмитент вправе досрочно погасить" in found[1].text
    assert all(f.actions == [] and f.kind == "offer" for f in found)

    due = holding("ОФЗ 26207", 30, 1000, maturity=date(2026, 12, 2))
    [m] = check_maturity(account(0, due, later), TODAY)
    assert m.title == "ОФЗ 26207 — погашение 02.12.2026" and "за 30 шт. на счёт придёт 30 000 ₽" in m.text
    assert check_maturity(account(0, holding("ОФЗ 26207", 30, 1000, maturity=date(2026, 12, 18))), TODAY) == []


def test_gov_shortfall_and_cash_threshold():
    acc = account(51_240, holding("ОФЗ 26238", 120, 1000), holding("Биннофарм Групп 001Р-06", 828, 1001.4))
    share, missing = gov_shortfall(acc, 30)
    total = Decimal("51240") + 120_000 + Decimal("1001.4") * 828
    assert round(share, 1) == round(float(Decimal(120_000) / total * 100), 1)
    assert missing == (total * Decimal("0.30") - 120_000).quantize(Decimal("0.01"))
    assert gov_shortfall(acc, 0) is None and gov_shortfall(acc, 12) is None
    assert cash_threshold(acc) == total / 100                       # 1% счёта больше цены одной бумаги
    assert cash_threshold(account(500)) == Decimal(1100)


def test_fit_legs_keeps_purchases_within_amount_and_issuer_limit():
    acc = account(50_000, holding("Биннофарм Групп 001Р-06", 95, 1000), holding("ОФЗ 26238", 855, 1000))
    legs = [buy("Биннофарм Групп 001Р-07", 20, 20_000, "RU1_TQCB"), buy("Самолет БО-П13", 20, 20_000, "RU2_TQCB"),
            buy("ОФЗ 26243", 30, 27_000)]
    fitted = fit_legs(legs, acc, 10, Decimal(50_000))   # счёт 1 000 000 ₽: компании можно до 100 000 ₽
    assert [(a.name, a.lots, a.amount_rub) for a in fitted] == [
        ("Биннофарм Групп 001Р-07", 5, 5_000.0), ("Самолет БО-П13", 20, 20_000.0), ("ОФЗ 26243", 27, 24_300.0)]


# ---------- сверка целиком ----------

def test_without_confirmed_profile_only_reminders_run():
    over = holding("Биннофарм Групп 001Р-06", 700, 1000)
    due = holding("ОФЗ 26207", 30, 1000, maturity=TODAY + timedelta(days=10))
    sources = FakeSources(account(500_000, over, due), offers={over.uid: (TODAY + timedelta(days=3), False)},
                          legs=[buy("ОФЗ 26238", 10, 9_000)])
    for declaration in (None, profile(confirmed=False)):
        out = _collect(sources, declaration)
        assert sorted(f.kind for f in out.findings) == ["maturity", "offer"]
        assert sources.buys == []
        # Предложения по профилю при этом считаются снятыми.
        assert {"issuer_limit", "rating", "yield", "cash", "gov_share"} <= out.complete


def test_one_failing_check_does_not_stop_the_others():
    over = holding("Биннофарм Групп 001Р-06", 700, 1000)
    sources = FakeSources(account(300_000, over), fail={"ratings", "yields", "offers"}, legs=[buy("ОФЗ 26238", 100, 90_000)])
    out = _collect(sources, profile())
    assert sorted(f.kind for f in out.findings) == ["cash", "issuer_limit"]
    assert not {"rating", "yield", "offer"} & out.complete and {"issuer_limit", "cash", "maturity"} <= out.complete
    with pytest.raises(MonitorUnavailable):
        _collect(FakeSources(account(0), fail={"account"}), profile())
    # Бумага без карточки выпуска: покупки не предлагаем и ничего из ленты не снимаем.
    blind = FakeSources(account(300_000, over, holding("", 10, 1000)), legs=[buy("ОФЗ 26238", 100, 90_000)])
    out = _collect(blind, profile(min_gov_share_pct=50))
    assert [f.kind for f in out.findings] == ["issuer_limit"] and out.complete == set() and blind.buys == []


def test_free_cash_goes_to_gov_share_first_then_to_the_rest():
    acc = account(200_000, holding("Биннофарм Групп 001Р-06", 80, 1000), holding("ОФЗ 26238", 20, 1000))
    legs = [buy("ОФЗ 26243", 100, 90_000), buy("Самолет БО-П13", 20, 20_000, "RU2_TQCB")]
    sources = FakeSources(acc, legs=legs)
    out = _collect(sources, profile(min_gov_share_pct=30, max_issuer_share_pct=30))
    gov = next(f for f in out.findings if f.kind == "gov_share")
    cash = next(f for f in out.findings if f.kind == "cash")
    # Счёт 300 000 ₽, ОФЗ 20 000 ₽ при норме 30% → не хватает 70 000 ₽; покупка ограничена этой суммой.
    assert gov.title == "ОФЗ — 6,7% счёта" and "не меньше 30%" in gov.text and "не хватает 70 000 ₽" in gov.text
    assert [(a.name, a.lots) for a in gov.actions] == [("ОФЗ 26243", 77)] and "на 69 300 ₽" in gov.text
    assert sources.buys == [(Decimal("70000.00"), True), (Decimal("130700.00"), False)]
    assert cash.title == "Свободно 130 700 ₽" and "купоны реинвестируются" in cash.text
    assert cash.basis == 130_700.0

    paid_out = _collect(FakeSources(acc, legs=legs), profile(coupon_policy="cash", max_issuer_share_pct=30))
    assert [f.kind for f in paid_out.findings] == []                    # купоны выплачиваются — деньги не трогаем
    short = _collect(FakeSources(account(500, holding("Биннофарм Групп 001Р-06", 9, 1000))),
                     profile(min_gov_share_pct=30, max_issuer_share_pct=100))
    [info] = short.findings
    assert info.actions == [] and "не хватает 2 850 ₽" in info.text and "Свободных денег" in info.text


def test_pending_basket_money_and_unchanged_proposal_are_not_rebuilt():
    acc = account(200_000, holding("ОФЗ 26238", 800, 1000))
    sources = FakeSources(acc, legs=[buy("ОФЗ 26243", 100, 90_000)])
    assert _collect(sources, profile(), reserved=Decimal(195_000)).findings == []   # свободно 5 000 ₽ < 1% счёта
    event = monitor_store.MonitorEvent(kind="cash", title="t", text="t", status="new", account_id="acc", subject="cash",
                                       basis=195_000.0, actions=[buy("ОФЗ 26243", 100, 90_000)])
    out = _collect(sources, profile(), open_events={("cash", "cash"): event})
    assert [(f.kind, f.keep) for f in out.findings] == [("cash", True)] and sources.buys == []
    event.basis = 100_000.0                                # денег стало вдвое больше — предложение пересобираем
    out = _collect(sources, profile(), open_events={("cash", "cash"): event})
    assert [(f.kind, f.keep) for f in out.findings] == [("cash", False)] and sources.buys == [(Decimal(200_000), False)]


def test_texts_follow_product_wording():
    over = holding("Биннофарм Групп 001Р-06", 700, 1000)
    low = holding("Сегежа Групп 003P-05R", 20, 920, maturity=TODAY + timedelta(days=400))
    due = holding("Самолет БО-П13", 5, 1000, maturity=TODAY + timedelta(days=5))
    sources = FakeSources(
        account(300_000, over, low, due), offers={over.uid: (TODAY + timedelta(days=3), True)},
        ratings={low.uid: {"rating": "ruBB-", "agency": "Эксперт РА", "date": "2026-05-12"}},
        yields={low.uid: 11.0, over.uid: 20.0}, curve=[OfzPoint("ОФЗ 26238", TODAY + timedelta(days=380), 14.6)],
        legs=[buy("ОФЗ 26243", 100, 90_000)])
    out = _collect(sources, profile(min_gov_share_pct=20))
    assert {f.kind for f in out.findings} == {"issuer_limit", "rating", "yield", "offer", "maturity", "cash", "gov_share"}
    for f in out.findings:
        text = f"{f.title} {f.text}".lower()
        assert not any(word in text for word in FORBIDDEN), text
        assert f.title and f.text.endswith(".")


# ---------- чтение счёта и сборщик ----------

def _money(v):
    units, _, frac = f"{v:.9f}".partition(".")
    return {"currency": "rub", "units": units, "nano": int(frac)}


def test_read_account_uses_portfolio_and_bond_cards(monkeypatch):
    async def fake_post(settings, method, payload):
        assert method == "GetSandboxPortfolio" and payload == {"accountId": "acc"}
        return {"totalAmountCurrencies": _money(1000), "positions": [
            {"instrumentType": "bond", "instrumentUid": "u1", "quantity": {"units": "10", "nano": 0},
             "currentPrice": _money(1010), "currentNkd": _money(5)},
            {"instrumentType": "bond", "instrumentUid": "u2", "quantity": {"units": "3", "nano": 0},
             "currentPrice": _money(900), "currentNkd": _money(0)},
            {"instrumentType": "currency", "instrumentUid": "rub", "quantity": {"units": "1000", "nano": 0}},
        ]}

    async def fake_bond(settings, uid):
        if uid == "u2":
            return {}
        return {"name": "Тест 001Р-01", "ticker": "RU000A1", "classCode": "TQCB", "lot": 1, "nominal": _money(1000),
                "maturityDate": "2028-05-01T00:00:00Z", "floatingCouponFlag": True,
                "brand": {"logoName": "t.png", "logoBaseColor": "#fff"}}

    monkeypatch.setattr(monitor, "_post", fake_post)
    monkeypatch.setattr(monitor, "_bond", fake_bond)
    acc = asyncio.run(monitor.read_account(Settings(_env_file=None, openrouter_api_key="x", t_invest_token="t"), "acc"))
    first, second = acc.holdings
    assert acc.cash == 1000 and acc.total == 1000 + 10 * 1015 + 3 * 900
    assert (first.name, first.instrument_id, first.quantity, first.unit) == ("Тест 001Р-01", "RU000A1_TQCB", 10, 1015)
    assert first.maturity == date(2028, 5, 1) and first.floating and first.logo == "t.png" and first.nominal == 1000
    assert not second.known and not acc.complete      # без карточки бумага в проверках не участвует
    assert check_issuer_limit(acc, 10)[0].subject == "тест"


class _BuilderGateway:
    def __init__(self):
        self.catalog = [
            {"ticker": f"RU0{i}", "classCode": "TQCB", "name": name, "lot": 1,
             "nominal": {"currency": "rub", "value": "1000"}, "aciValue": {"currency": "rub", "value": "0"},
             "maturityDate": "2030-01-01", "apiTradeAvailableFlag": True, "forQualInvestorFlag": False, "requiredTests": []}
            for i, name in enumerate(("Биннофарм Групп 001Р-07", "Промомед ДМ 002Р-02"), start=1)
        ]

    async def call(self, name, arguments):
        if name == "invest_get_positions":
            return json.dumps({"structuredContent": {"money": [{"currency": "rub", "value": "100000"}]}})
        if name == "invest_get_market_values":
            return json.dumps({"structuredContent": {"instruments": [
                {"ticker": f"RU0{i}", "classCode": "TQCB", "values": [
                    {"type": "INSTRUMENT_VALUE_LAST_PRICE", "value": {"value": "100"}},
                    {"type": "INSTRUMENT_VALUE_YIELD", "value": {"value": str(18 + i)}}]} for i in (1, 2)]}})
        if name == "invest_get_trading_statuses":
            return json.dumps({"structuredContent": {"tradingStatuses": []}})
        raise AssertionError(name)

    async def full_bond_catalog(self, arguments):
        return self.catalog


class _BuilderKnowledge:
    async def call(self, name, arguments):
        return json.dumps({"matches": [{"object_name": "", "subject_name": arguments["query"],
                                        "agency": "Эксперт РА", "rating": "ruA"}]})


def test_builder_top_up_counts_holdings_against_account_level_limit():
    from bond_agent.portfolio_builder import build_portfolio

    rules = InvestmentDeclaration(max_issuer_share_pct=10, min_issues=2, min_rating="A-", horizon_months=120)
    criteria = {"sector": "pharma", "objective": "max_yield", "budget_share": 1.0}

    def build(**extra):
        return asyncio.run(build_portfolio(gateway=_BuilderGateway(), knowledge=_BuilderKnowledge(), account_id="acc",
                                           criteria=criteria, event_sink=None, declaration=rules, **extra))[1]

    # Счёт 1 000 000 ₽: у Биннофарма уже 99 500 ₽ из допустимых 100 000 ₽ — докупать его нельзя, Промомед можно на 60 000 ₽.
    basket = build(held_by_issuer={"биннофарм групп": Decimal(99_500), "промомед дм": Decimal(40_000)},
                   account_total=Decimal(1_000_000))
    assert [(leg.name, leg.quantity) for leg in basket.legs] == [("Промомед ДМ 002Р-02", 60)]
    # Без данных о счёте лимит считается от суммы покупки, как раньше: по 10% от 98 500 ₽ на компанию.
    assert sorted(leg.quantity for leg in build().legs) == [9, 9]


def test_live_buy_legs_use_the_portfolio_builder_with_account_limits(monkeypatch):
    class Gateway(_BuilderGateway):
        def __init__(self, url, token, account_id=""):
            super().__init__()
            self.catalog += [
                {"ticker": ticker, "classCode": "TQOB", "name": name, "lot": 1, "nominal": {"currency": "rub", "value": "1000"},
                 "aciValue": {"currency": "rub", "value": "0"}, "maturityDate": "2030-01-01", "apiTradeAvailableFlag": True}
                for ticker, name in (("SU26238RMFS4", "ОФЗ 26238"), ("SU26243RMFS4", "ОФЗ 26243"))]

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return None

        async def call(self, name, arguments):
            if name == "invest_get_market_values":
                return json.dumps({"structuredContent": {"instruments": [
                    {"ticker": i.split("_")[0], "classCode": i.split("_")[1], "values": [
                        {"type": "INSTRUMENT_VALUE_LAST_PRICE", "value": {"value": "100"}},
                        {"type": "INSTRUMENT_VALUE_YIELD", "value": {"value": "14" if i.startswith("SU") else "19"}}]}
                    for i in arguments["instrumentId"]]}})
            return await super().call(name, arguments)

    async def no_brands(settings, basket):
        basket.legs[0].logo = "logo.png"
        return True

    monkeypatch.setattr(monitor, "TInvestMCPGateway", Gateway)
    monkeypatch.setattr(monitor, "attach_basket_brands", no_brands)
    settings = Settings(_env_file=None, openrouter_api_key="x", t_invest_token="t")
    rules = profile(max_issuer_share_pct=10, min_issues=4, horizon_months=120, min_gov_share_pct=30)
    # Счёт 1 000 000 ₽, свободно 100 000 ₽; Биннофарм уже занимает 9,95% — докупать его нельзя.
    acc = account(100_000, holding("Биннофарм Групп 001Р-06", 995, 100), holding("ОФЗ 26207", 800, 1000.625))

    async def scenario():
        sources = monitor.LiveSources(settings, "acc", rules, _BuilderKnowledge())
        try:
            return (await sources.buy_legs(Decimal(50_000), acc, gov_only=True),
                    await sources.buy_legs(Decimal(100_000), acc, gov_only=False))
        finally:
            await sources.aclose()

    gov_legs, all_legs = asyncio.run(scenario())
    assert {a.name for a in gov_legs} == {"ОФЗ 26238", "ОФЗ 26243"} and all(a.side == "buy" for a in gov_legs)
    assert sum(a.amount_rub for a in gov_legs) <= 50_000 and gov_legs[0].logo == "logo.png"
    assert all(a.instrument_id.endswith("_TQOB") and a.lots == a.quantity for a in gov_legs)
    names = {a.name for a in all_legs}
    assert "Биннофарм Групп 001Р-07" not in names and "Промомед ДМ 002Р-02" in names
    assert sum(a.amount_rub for a in all_legs) <= 100_000
    assert fit_legs(all_legs, acc, 10, Decimal(100_000)) == all_legs      # вторая проверка ничего не срезает


class _LiveGateway:
    """MCP T‑Invest в том виде, в каком его читает остальной код: structuredContent с данными."""

    opened = closed = 0
    fail_events_for: set[str] = set()

    def __init__(self, url, token, account_id=""):
        self.account_id = account_id

    async def __aenter__(self):
        type(self).opened += 1
        return self

    async def __aexit__(self, *exc):
        type(self).closed += 1

    async def call(self, name, arguments):
        if name == "invest_get_market_values":
            table = {"RU000A1_TQCB": "13.4", "RU000A2_TQCB": "0", "SU26238RMFS4_TQOB": "14.6", "SU26230RMFS1_TQOB": "250"}
            return json.dumps({"structuredContent": {"instruments": [
                {"ticker": i.split("_")[0], "classCode": i.split("_")[1], "values": [
                    {"type": "INSTRUMENT_VALUE_LAST_PRICE", "value": {"value": "99"}},
                    {"type": "INSTRUMENT_VALUE_YIELD", "value": {"value": table[i]}}]}
                for i in arguments["instrumentId"]]}})
        if name == "invest_get_bond_events":
            if arguments["instrumentId"] in self.fail_events_for:
                return json.dumps({"isError": True, "content": [{"type": "text", "text": "boom"}]})
            return json.dumps({"structuredContent": {"events": [
                {"eventType": "EVENT_TYPE_CPN", "eventDate": "2026-11-20T00:00:00Z"},
                {"eventType": "EVENT_TYPE_CALL", "eventDate": "2026-12-01T00:00:00Z", "operationType": "O"},
                {"eventType": "EVENT_TYPE_CALL", "eventDate": "2026-11-25T00:00:00Z", "operationType": "C"},
            ] if arguments["instrumentId"] == "RU000A1_TQCB" else []}})
        raise AssertionError(name)

    async def full_bond_catalog(self, arguments):
        return [
            {"ticker": "SU26238RMFS4", "classCode": "TQOB", "name": "ОФЗ 26238", "maturityDate": "2041-05-15T00:00:00Z"},
            {"ticker": "SU26230RMFS1", "classCode": "TQOB", "name": "ОФЗ 26230", "maturityDate": "2039-03-16"},   # доходность 250% — не верим
            {"ticker": "SU29014RMFS6", "classCode": "TQOB", "name": "ОФЗ 29014", "maturityDate": "2026-03-25", "floatingCouponFlag": True},
            {"ticker": "SU52002RMFS1", "classCode": "TQOB", "name": "ОФЗ 52002", "maturityDate": "2028-02-02"},   # с индексацией номинала
            {"ticker": "RU000A1", "classCode": "TQCB", "name": "Сегежа Групп 003P-05R", "maturityDate": "2029-01-01"},
        ]


class _RatingsKnowledge:
    def __init__(self):
        self.queries: list[str] = []

    async def call(self, name, arguments):
        self.queries.append(arguments["query"])
        if arguments["query"] == "Самолет":
            return json.dumps({"matches": [], "errors": [{"agency": "Банк России", "error": "timeout"}]})
        return json.dumps({"matches": [{"agency": "АКРА", "rating": "BB-(RU)", "date": "2026-05-12",
                                        "subject_name": "ПАО «Сегежа Групп»", "object_name": ""}], "errors": []})


def test_live_sources_parse_tinvest_and_ratings_shapes(monkeypatch):
    monkeypatch.setattr(monitor, "TInvestMCPGateway", _LiveGateway)
    monitor._ofz_cache.clear()
    monitor._rating_cache.clear()
    _LiveGateway.opened = _LiveGateway.closed = 0
    _LiveGateway.fail_events_for = set()
    settings = Settings(_env_file=None, openrouter_api_key="x", t_invest_token="t")
    first = holding("Сегежа Групп 003P-05R", 20, 920, ticker="RU000A1")
    floater = holding("Сегежа Групп 003P-06R", 5, 1000, ticker="RU000A2")
    other = holding("Самолет БО-П13", 5, 1000, ticker="RU000A3")
    knowledge = _RatingsKnowledge()

    async def scenario():
        sources = monitor.LiveSources(settings, "acc", None, knowledge)
        try:
            yields, curve, offers = await asyncio.gather(          # параллельно, как в сверке: соединение одно
                sources.yields([first, floater]), sources.ofz_curve(TODAY), sources.offers([first, floater], TODAY))
            ratings = await sources.ratings([first, floater, other])
            again = await sources.ratings([first])
            _LiveGateway.fail_events_for = {"RU000A2_TQCB"}
            broken = await sources.offers([first, floater], TODAY)
            return yields, curve, offers, ratings, again, broken
        finally:
            await sources.aclose()

    yields, curve, offers, ratings, again, broken = asyncio.run(scenario())
    assert yields == {first.uid: 13.4}                                        # ноль у флоатера — не доходность
    assert curve == [OfzPoint("ОФЗ 26238", date(2041, 5, 15), 14.6)]           # только ОФЗ‑ПД с надёжной доходностью
    assert offers == ({first.uid: (date(2026, 11, 25), True)}, True)           # ближайшая; «C» — право эмитента
    assert ratings[0] == {first.uid: ratings[0][first.uid], floater.uid: ratings[0][floater.uid]}
    assert ratings[0][first.uid]["rating"] == "BB-(RU)" and ratings[1] is False   # по «Самолёту» репозиторий не ответил
    assert again == ({first.uid: ratings[0][first.uid]}, True)
    assert knowledge.queries.count("Сегежа Групп") == 1                        # одна компания — один запрос, дальше из памяти
    assert broken == ({first.uid: (date(2026, 11, 25), True)}, False)
    assert (_LiveGateway.opened, _LiveGateway.closed) == (1, 1)


# ---------- лента: дубликаты, отклонение, снятие ----------

def _store(tmp_path) -> MonitorStore:
    return MonitorStore(tmp_path / "monitor.json", tmp_path / "audit.jsonl")


def _sell_finding(text: str = "Доля выше лимита.", quantity: int = 5) -> Finding:
    return Finding(kind="issuer_limit", subject="биннофарм групп", title="Биннофарм Групп — 70,5% счёта", text=text,
                   actions=[EventAction(side="sell", name="Биннофарм Групп 001Р-06", instrument_id="RU1_TQCB",
                                        quantity=quantity, lots=quantity, amount_rub=1000.0 * quantity)])


def test_feed_shape_and_no_duplicate_for_open_event(tmp_path):
    store = _store(tmp_path)
    assert store.feed("acc") == {"events": [], "checked_at": None, "new_count": 0}
    info = Finding(kind="maturity", subject="u1", title="ОФЗ 26207 — погашение 02.12.2026", text="Погашается.")
    store.reconcile("acc", [_sell_finding(), info], {"issuer_limit", "maturity"})
    first = store.feed("acc")
    store.reconcile("acc", [_sell_finding("Доля выше лимита, стало больше.", 7), info], {"issuer_limit", "maturity"})
    second = store.feed("acc")
    assert len(second["events"]) == 2 and second["new_count"] == 1 and second["checked_at"].endswith("Z")
    by_kind = {e["kind"]: e for e in second["events"]}
    was = {e["kind"]: e for e in first["events"]}
    assert by_kind["issuer_limit"]["id"] == was["issuer_limit"]["id"]            # то же событие, числа обновились
    assert by_kind["issuer_limit"]["actions"][0]["quantity"] == 7
    assert set(by_kind["issuer_limit"]) == {"id", "created_at", "kind", "title", "text", "status", "instruments",
                                            "actions", "total_sell_rub", "total_buy_rub",
                                            "facts", "source_title", "source_url"}   # добавлены позже, служебного в них нет
    assert set(by_kind["issuer_limit"]["actions"][0]) == {"side", "name", "instrument_id", "quantity", "amount_rub",
                                                          "logo", "logo_color", "status", "message"}
    assert by_kind["issuer_limit"]["status"] == "new" and by_kind["issuer_limit"]["total_sell_rub"] == 7000.0
    assert by_kind["maturity"]["status"] == "info" and by_kind["maturity"]["actions"] == []
    assert store.feed("other") == {"events": [], "checked_at": None, "new_count": 0}   # лента привязана к счёту


def test_resolved_events_are_dropped_only_by_complete_checks(tmp_path):
    store = _store(tmp_path)
    info = Finding(kind="offer", subject="u1:2026-11-18", title="Оферта", text="Оферта.")
    store.reconcile("acc", [_sell_finding(), info], {"issuer_limit", "offer"})
    store.reconcile("acc", [], {"maturity"})                       # проверкам не хватило данных — лента не тронута
    assert len(store.feed("acc")["events"]) == 2
    store.reconcile("acc", [], {"issuer_limit", "offer"})          # условие больше не выполняется
    assert store.feed("acc")["events"] == []


def test_dismissed_event_stays_quiet_for_seven_days(tmp_path):
    store = _store(tmp_path)
    store.reconcile("acc", [_sell_finding()], {"issuer_limit"})
    event = store.get("acc", store.feed("acc")["events"][0]["id"])
    event.status = "dismissed"
    store.save_event(event, "monitor_dismissed")
    assert store.feed("acc")["events"] == []
    now = utc_now()
    store.reconcile("acc", [_sell_finding()], {"issuer_limit"}, now=now + timedelta(days=6, hours=23))
    assert store.feed("acc")["events"] == []
    store.reconcile("acc", [_sell_finding()], {"issuer_limit"}, now=now + timedelta(days=7, minutes=1))
    [again] = store.feed("acc")["events"]
    assert again["status"] == "new" and again["id"] != event.id


def test_sent_and_partly_sent_events_are_not_proposed_again(tmp_path):
    store = _store(tmp_path)
    store.reconcile("acc", [_sell_finding()], {"issuer_limit"})
    event = store.get("acc", store.feed("acc")["events"][0]["id"])
    event.status = "partial"
    store.save_event(event)
    store.reconcile("acc", [_sell_finding(quantity=9)], {"issuer_limit"})
    store.reconcile("acc", [], {"issuer_limit"})
    [kept] = store.feed("acc")["events"]
    assert kept["id"] == event.id and kept["status"] == "partial" and kept["actions"][0]["quantity"] == 5

    event.status = "confirmed"
    store.save_event(event)
    now = utc_now()
    store.reconcile("acc", [_sell_finding()], {"issuer_limit"}, now=now + timedelta(minutes=30))
    assert len(store.feed("acc")["events"]) == 1                    # заявки только что ушли — ждём исполнения
    store.reconcile("acc", [_sell_finding()], {"issuer_limit"}, now=now + timedelta(hours=2))
    assert sorted(e["status"] for e in store.feed("acc")["events"]) == ["confirmed", "new"]


def test_run_monitor_reads_profile_and_updates_feed(tmp_path):
    settings = Settings(_env_file=None, openrouter_api_key="x", t_invest_token="t",
                        declaration_path=tmp_path / "declaration.json", monitor_path=tmp_path / "monitor.json",
                        basket_path=tmp_path / "basket.json", order_audit_path=tmp_path / "audit.jsonl")
    DeclarationStore(settings.declaration_path).save_draft({"max_issuer_share_pct": 10})
    DeclarationStore(settings.declaration_path).confirm()
    sources = FakeSources(account(0, holding("Биннофарм Групп 001Р-06", 700, 1000), holding("ОФЗ 26238", 300, 1000)))
    asyncio.run(run_monitor(settings, "acc", sources=sources, today=TODAY))
    asyncio.run(run_monitor(settings, "acc", sources=sources, today=TODAY))
    feed = MonitorStore(settings.monitor_path).feed("acc")
    assert [e["kind"] for e in feed["events"]] == ["issuer_limit"] and feed["new_count"] == 1 and feed["checked_at"]

    with pytest.raises(MonitorUnavailable):
        asyncio.run(run_monitor(settings, "acc", sources=FakeSources(account(0), fail={"account"})))
    assert len(MonitorStore(settings.monitor_path).feed("acc")["events"]) == 1     # счёт не прочитан — лента прежняя

    settings.declaration_path.write_text("{не json", "utf-8")                      # профиль не прочитался — тоже прежняя
    asyncio.run(run_monitor(settings, "acc", sources=sources, today=TODAY))
    assert len(MonitorStore(settings.monitor_path).feed("acc")["events"]) == 1
    settings.declaration_path.unlink()                                             # профиля нет — предложение снято
    asyncio.run(run_monitor(settings, "acc", sources=sources, today=TODAY))
    assert MonitorStore(settings.monitor_path).feed("acc")["events"] == []


def test_run_timeout_keeps_checks_that_finished(tmp_path):
    settings = Settings(_env_file=None, openrouter_api_key="x", t_invest_token="t",
                        declaration_path=tmp_path / "declaration.json", monitor_path=tmp_path / "monitor.json",
                        basket_path=tmp_path / "basket.json", order_audit_path=tmp_path / "audit.jsonl")
    DeclarationStore(settings.declaration_path).save_draft({"max_issuer_share_pct": 10})
    DeclarationStore(settings.declaration_path).confirm()

    class SlowBuilder(FakeSources):
        async def buy_legs(self, amount, acc, *, gov_only):
            await asyncio.sleep(30)

    sources = SlowBuilder(account(300_000, holding("Биннофарм Групп 001Р-06", 700, 1000)))
    asyncio.run(run_monitor(settings, "acc", sources=sources, today=TODAY, timeout=0.2))
    assert [e["kind"] for e in MonitorStore(settings.monitor_path).feed("acc")["events"]] == ["issuer_limit"]


# ---------- эндпоинты ----------

@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-test-secret")
    monkeypatch.setenv("T_INVEST_TOKEN", "t-test-secret")
    monkeypatch.setenv("AUTH_DB_PATH", str(tmp_path / "auth.sqlite3"))
    monkeypatch.setenv("USER_DATA_ROOT", str(tmp_path / "users"))
    monkeypatch.setenv("TABLE_ARTIFACTS_DIR", str(tmp_path / "tables"))
    mobile_api.base_settings.cache_clear()
    monitor_store._in_flight.clear()
    yield TestClient(mobile_api.app)
    mobile_api.base_settings.cache_clear()


def _login(client, username: str = "demo_user") -> tuple[dict, str]:
    r = client.post("/v1/auth/register", json={"username": username, "password": "Demo-pass-123"})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}, r.json()["user"]["id"]


def _with_account(client, username: str = "demo_user") -> tuple[dict, str, MonitorStore]:
    headers, user_id = _login(client, username)
    account_id = str(uuid.uuid4())
    auth = mobile_api.auth_store()
    auth.assign_sandbox_account(user_id, account_id)
    auth.set_sandbox_account(user_id, account_id)
    settings = mobile_api.base_settings().for_user(user_id)
    return headers, account_id, MonitorStore(settings.monitor_path, settings.order_audit_path)


def _mixed_finding() -> Finding:
    return Finding(kind="cash", subject="cash", title="Свободно 51 240 ₽", text="Предлагаю купить.", actions=[
        EventAction(side="buy", name="ОФЗ 26238", instrument_id="SU26238RMFS4_TQOB", quantity=10, lots=10, amount_rub=9000.0),
        EventAction(side="sell", name="Сегежа Групп 003P-05R", instrument_id="RU000A1_TQCB", quantity=20, lots=2,
                    amount_rub=18400.0),
    ])


def test_agent_endpoints_need_session_and_selected_account(client):
    assert client.get("/v1/agent/feed").status_code == 401
    assert client.post("/v1/agent/check").status_code == 401
    assert client.post("/v1/agent/events/x/confirm", json={"confirm": True}).status_code == 401
    assert client.post("/v1/agent/events/x/dismiss").status_code == 401
    headers, _ = _login(client)
    assert client.get("/v1/agent/feed", headers=headers).status_code == 409
    assert client.post("/v1/agent/check", headers=headers).status_code == 409


def test_check_runs_monitor_and_returns_feed(client, monkeypatch):
    headers, account_id, _ = _with_account(client)
    assert client.get("/v1/agent/feed", headers=headers).json() == {"events": [], "checked_at": None, "new_count": 0}
    due = holding("ОФЗ 26207", 30, 1000, maturity=date.today() + timedelta(days=10))
    seen = []

    def fake_sources(settings, account, declaration):
        seen.append((account, declaration))
        return FakeSources(Account(account_id=account, cash=Decimal(0), holdings=[due]))

    monkeypatch.setattr(monitor, "LiveSources", fake_sources)
    for _ in range(2):
        r = client.post("/v1/agent/check", headers=headers)
        assert r.status_code == 200, r.text
    data = r.json()
    assert seen[0] == (account_id, None)
    assert [(e["kind"], e["status"]) for e in data["events"]] == [("maturity", "info")]
    assert data["new_count"] == 0 and data["checked_at"]
    assert client.get("/v1/agent/feed", headers=headers).json() == data

    monkeypatch.setattr(monitor, "LiveSources", lambda *a: FakeSources(account(0), fail={"account"}))
    assert client.post("/v1/agent/check", headers=headers).status_code == 502


def test_confirm_sends_sells_before_buys_and_only_once(client, monkeypatch):
    headers, account_id, store = _with_account(client)
    store.reconcile(account_id, [_mixed_finding()], {"cash"})
    event_id = store.feed(account_id)["events"][0]["id"]
    sent = []

    async def fake_submit(settings, order):
        assert order.status == "submitting" and order.order_type == "ORDER_TYPE_MARKET" and order.account_id == account_id
        sent.append((order.direction, order.instrument_id, order.quantity))
        return {"orderId": f"ex-{len(sent)}"}

    monkeypatch.setattr(mobile_api, "submit_confirmed_order", fake_submit)
    url = f"/v1/agent/events/{event_id}/confirm"
    assert client.post(url, json={"confirm": False}, headers=headers).status_code == 400
    assert client.post(url, headers=headers).status_code == 400
    assert client.post("/v1/agent/events/nope/confirm", json={"confirm": True}, headers=headers).status_code == 404
    assert sent == []
    r = client.post(url, json={"confirm": True}, headers=headers)
    assert r.status_code == 200, r.text
    event = r.json()["event"]
    assert sent == [("ORDER_DIRECTION_SELL", "RU000A1_TQCB", 2), ("ORDER_DIRECTION_BUY", "SU26238RMFS4_TQOB", 10)]
    assert event["status"] == "confirmed" and {a["status"] for a in event["actions"]} == {"submitted"}
    assert event["total_sell_rub"] == 18400.0 and event["total_buy_rub"] == 9000.0
    assert client.post(url, json={"confirm": True}, headers=headers).status_code == 409
    assert len(sent) == 2
    assert client.get("/v1/agent/feed", headers=headers).json()["new_count"] == 0
    audit = (store.audit_path.read_text("utf-8")).splitlines()
    assert json.loads(audit[-1])["event"] == "monitor_done"


def test_confirm_failure_is_retryable_and_hides_secrets(client, monkeypatch):
    headers, account_id, store = _with_account(client)
    store.reconcile(account_id, [_mixed_finding()], {"cash"})
    url = f"/v1/agent/events/{store.feed(account_id)['events'][0]['id']}/confirm"
    sent = []

    async def closed(settings, order):
        sent.append(order.direction)
        raise ExceptionGroup("unhandled errors in a TaskGroup", [RuntimeError("token t-test-secret: not available for trading")])

    monkeypatch.setattr(mobile_api, "submit_confirmed_order", closed)
    event = client.post(url, json={"confirm": True}, headers=headers).json()["event"]
    by_side = {a["side"]: a for a in event["actions"]}
    assert sent == ["ORDER_DIRECTION_SELL"]                                   # продажа не прошла — покупку не отправляли
    assert event["status"] == "failed" and by_side["sell"]["status"] == "failed" and by_side["buy"]["status"] == "pending"
    assert by_side["sell"]["message"].startswith("Сейчас нет торгов") and "t-test-secret" not in json.dumps(event)

    async def ok_sell_only(settings, order):
        if order.direction == "ORDER_DIRECTION_BUY":
            raise RuntimeError("Not enough balance")
        return {"orderId": "1"}

    monkeypatch.setattr(mobile_api, "submit_confirmed_order", ok_sell_only)
    event = client.post(url, json={"confirm": True}, headers=headers).json()["event"]
    by_side = {a["side"]: a for a in event["actions"]}
    assert event["status"] == "partial" and by_side["sell"]["status"] == "submitted"
    assert by_side["buy"]["message"] == "Не хватает денег на счёте."

    async def ok(settings, order):
        assert order.direction == "ORDER_DIRECTION_BUY"                      # отправленную продажу не повторяем
        return {"orderId": "2"}

    monkeypatch.setattr(mobile_api, "submit_confirmed_order", ok)
    assert client.post(url, json={"confirm": True}, headers=headers).json()["event"]["status"] == "confirmed"


def test_confirm_does_not_wait_for_tinvest_forever(client, monkeypatch):
    headers, account_id, store = _with_account(client)
    store.reconcile(account_id, [_sell_finding()], {"issuer_limit"})

    async def hangs(settings, order):
        await asyncio.sleep(30)

    monkeypatch.setattr(mobile_api, "submit_confirmed_order", hangs)
    monkeypatch.setattr(mobile_api, "MONITOR_ORDER_TIMEOUT", 0.05)
    url = f"/v1/agent/events/{store.feed(account_id)['events'][0]['id']}/confirm"
    event = client.post(url, json={"confirm": True}, headers=headers).json()["event"]
    assert event["status"] == "failed" and "не ответил вовремя" in event["actions"][0]["message"]
    assert not monitor_store.in_flight(event["id"])                          # событие снова можно подтвердить


def test_dismiss_hides_event_and_info_cannot_be_confirmed(client):
    headers, account_id, store = _with_account(client)
    info = Finding(kind="maturity", subject="u1", title="ОФЗ 26207 — погашение 02.12.2026", text="Погашается.")
    store.reconcile(account_id, [_mixed_finding(), info], {"cash", "maturity"})
    ids = {e["kind"]: e["id"] for e in store.feed(account_id)["events"]}
    assert client.post(f"/v1/agent/events/{ids['maturity']}/confirm", json={"confirm": True}, headers=headers).status_code == 409
    assert client.post("/v1/agent/events/nope/dismiss", headers=headers).status_code == 404
    r = client.post(f"/v1/agent/events/{ids['cash']}/dismiss", headers=headers)
    assert r.status_code == 200 and r.json()["event"]["status"] == "dismissed"
    assert client.post(f"/v1/agent/events/{ids['cash']}/confirm", json={"confirm": True}, headers=headers).status_code == 409
    feed = client.get("/v1/agent/feed", headers=headers).json()
    assert [e["kind"] for e in feed["events"]] == ["maturity"] and feed["new_count"] == 0


def test_events_of_another_user_are_not_reachable(client):
    headers, account_id, store = _with_account(client)
    store.reconcile(account_id, [_mixed_finding()], {"cash"})
    event_id = store.feed(account_id)["events"][0]["id"]
    other, _, _ = _with_account(client, "other_user")
    assert client.get("/v1/agent/feed", headers=other).json()["events"] == []
    assert client.post(f"/v1/agent/events/{event_id}/confirm", json={"confirm": True}, headers=other).status_code == 404
    assert client.post(f"/v1/agent/events/{event_id}/dismiss", headers=other).status_code == 404


def test_profile_confirmation_triggers_background_check(client, monkeypatch):
    headers, account_id, _ = _with_account(client)
    runs = []

    async def fake_run(settings, account, **kwargs):
        runs.append(account)
        raise RuntimeError("T-Invest недоступен t-test-secret")     # сбой сверки ответ клиенту не портит

    monkeypatch.setattr(mobile_api, "run_monitor", fake_run)
    assert client.put("/v1/declaration", json={"horizon_months": 36}, headers=headers).status_code == 200
    r = client.post("/v1/declaration/confirm", headers=headers)
    assert r.status_code == 200 and r.json()["declaration"]["confirmed"] is True
    assert runs == [account_id]


def test_background_pass_also_checks_the_owners_real_account(client, monkeypatch):
    """Боевой счёт сверяется в фоне только у владельца, в боевом режиме и с боевым токеном. Чужие счета не читаются."""
    monkeypatch.setenv("ALLOW_PRODUCTION_MCP", "true")
    monkeypatch.setenv("PRODUCTION_T_INVEST_TOKEN", "production-secret")
    monkeypatch.setenv("PRODUCTION_OWNER_USERNAME", "Owner_User")
    mobile_api.base_settings.cache_clear()
    _, owner_id = _login(client, "owner_user")
    _, other_id = _login(client, "other_user")
    auth = mobile_api.auth_store()
    auth.assign_production_account(owner_id, "2000000001")
    auth.set_production_account(owner_id, "2000000001")
    runs = []

    async def fake_run(settings, account, **kwargs):
        runs.append((account, settings.is_sandbox, settings.t_invest_token, settings.sandbox_account_id, settings.monitor_path.parent.name))

    monkeypatch.setattr(mobile_api, "run_monitor", fake_run)
    asyncio.run(mobile_api._monitor_all_users())
    assert runs == []                                    # владелец ещё в песочнице: боевой счёт не трогаем

    auth.set_trading_mode(owner_id, "production")
    auth.set_trading_mode(other_id, "production")        # чужой пользователь владельцем не становится
    asyncio.run(mobile_api._monitor_all_users())
    assert runs == [("2000000001", False, "production-secret", "2000000001", "".join(c for c in owner_id if c.isalnum()))]

    runs.clear()
    monkeypatch.setenv("ALLOW_PRODUCTION_MCP", "false")  # боевой контур выключен на сервере
    mobile_api.base_settings.cache_clear()
    asyncio.run(mobile_api._monitor_all_users())
    assert runs == []


def test_background_pass_queues_one_push_for_a_new_real_account_proposal(client, monkeypatch):
    """Фоновая сверка нашла по боевому счёту предложение со сделками: владельцу уходит один пуш, заявок нет."""
    from bond_agent.alerts import AlertStore
    from bond_agent.api_v1 import MonitoringSettings
    from bond_agent.monitoring_preferences import MonitoringPreferencesStore

    monkeypatch.setenv("ALLOW_PRODUCTION_MCP", "true")
    monkeypatch.setenv("PRODUCTION_T_INVEST_TOKEN", "production-secret")
    monkeypatch.setenv("PRODUCTION_OWNER_USERNAME", "owner_user")
    mobile_api.base_settings.cache_clear()
    headers, owner_id = _login(client, "owner_user")
    auth = mobile_api.auth_store()
    auth.assign_production_account(owner_id, "2000000001")
    auth.set_production_account(owner_id, "2000000001")
    auth.set_trading_mode(owner_id, "production")
    alerts = AlertStore(auth)
    alerts.devices(owner_id, headers["Authorization"].removeprefix("Bearer "), "test-installation", "ab" * 32, "production")
    prefs = MonitoringSettings(enabled=True, push_enabled=True)
    prefs.schedule.quiet_hours_enabled = False
    MonitoringPreferencesStore(auth, owner_id, "production", "2000000001").save(prefs.model_dump(), 0, True)
    leg = monitor_store.EventAction(side="sell", name="ВИС ФИНАНС БО-П13", instrument_id="RU000A_TQCB", quantity=1,
                                    amount_rub=964, lots=1)

    async def fake_run(settings, account, **kwargs):
        MonitorStore(settings.monitor_path, settings.order_audit_path).reconcile(
            account, [monitor_store.Finding("issuer_limit", "вис финанс", "ВИС ФИНАНС — 19,3% счёта", "Доля выше лимита.",
                                            actions=[leg])], set())

    def outbox() -> int:
        with auth._connect() as db:
            return db.execute("SELECT COUNT(*) AS n FROM alert_outbox").fetchone()["n"]

    monkeypatch.setattr(mobile_api, "run_monitor", fake_run)
    asyncio.run(mobile_api._monitor_all_users())
    asyncio.run(mobile_api._monitor_all_users())         # то же предложение при следующем проходе пуш не повторяет
    assert outbox() == 1

    # Сбой очереди пушей сверку не ломает: предложение остаётся в ленте.
    def broken(*args, **kwargs):
        raise RuntimeError("очередь недоступна")

    from bond_agent import proposal_push
    monkeypatch.setattr(proposal_push, "sync", broken)
    asyncio.run(mobile_api._monitor_all_users())
    assert outbox() == 1


def test_background_pass_covers_users_with_selected_account(client, monkeypatch):
    _, account_id, _ = _with_account(client)
    _login(client, "no_account")
    runs = []

    async def fake_run(settings, account, **kwargs):
        runs.append((account, settings.sandbox_account_id, settings.monitor_path.name))
        raise MonitorUnavailable("нет связи")

    monkeypatch.setattr(mobile_api, "run_monitor", fake_run)
    asyncio.run(mobile_api._monitor_all_users())
    assert runs == [(account_id, account_id, "monitor.json")]

    # Сбой прохода цикл не останавливает: после него цикл ждёт следующего интервала.
    passes = []

    async def broken_pass():
        passes.append(1)
        raise RuntimeError("сбой")

    monkeypatch.setattr(mobile_api, "_monitor_all_users", broken_pass)
    monkeypatch.setattr(mobile_api, "MONITOR_START_DELAY", 0)
    with pytest.raises(TimeoutError):
        asyncio.run(asyncio.wait_for(mobile_api._monitor_loop(), 0.3))
    assert passes == [1]

    monkeypatch.setenv("MONITOR_INTERVAL_MINUTES", "0")
    mobile_api.base_settings.cache_clear()
    asyncio.run(asyncio.wait_for(mobile_api._monitor_loop(), 1))     # 0 — фоновая сверка выключена
    assert passes == [1]


def _cash_finding() -> Finding:
    return Finding(kind="cash", subject="cash", title="Свободно 20 000 ₽", text="Предлагаю купить.", actions=[
        EventAction(side="buy", name="ОФЗ 26238", instrument_id="SU26238RMFS4_TQOB", quantity=10, lots=10, amount_rub=9000.0),
        EventAction(side="buy", name="РЖД 30", instrument_id="RU0RZD_TQCB", quantity=10, lots=10, amount_rub=9500.0),
    ])


def test_stale_cash_proposal_is_not_paid_twice(client, monkeypatch):
    """Ручной тест 3 декабря 2026: деньги ушли в собранный портфель, старое предложение подтвердили — рубли ушли в минус."""
    from bond_agent import portfolio_view

    headers, account_id, store = _with_account(client)
    store.reconcile(account_id, [_cash_finding()], {"cash"})
    url = f"/v1/agent/events/{store.feed(account_id)['events'][0]['id']}/confirm"
    sent, free = [], {"rub": Decimal("1600.95")}

    async def spendable(settings, account):
        return free["rub"]

    async def submit(settings, order):
        sent.append(order.instrument_id)
        return {"orderId": str(len(sent))}

    monkeypatch.setattr(portfolio_view, "spendable_rubles", spendable)
    monkeypatch.setattr(mobile_api, "submit_confirmed_order", submit)
    r = client.post(url, json={"confirm": True}, headers=headers)
    assert r.status_code == 409 and "Свободных денег стало меньше" in r.json()["detail"] and sent == []
    assert not monitor_store.in_flight(store.feed(account_id)["events"][0]["id"])
    free["rub"] = Decimal("18600")
    assert client.post(url, json={"confirm": True}, headers=headers).json()["event"]["status"] == "confirmed"
    assert sent == ["SU26238RMFS4_TQOB", "RU0RZD_TQCB"]


def test_monitor_order_is_retried_silently_and_never_sent_twice(client, monkeypatch):
    """Сбой T‑Invest («Unexpected error») при подтверждении предложения: повтор только после сверки со счётом."""
    from bond_agent import basket_submit
    from bond_agent.trading import TradeRejected

    headers, account_id, store = _with_account(client)
    store.reconcile(account_id, [_mixed_finding()], {"cash"})
    url = f"/v1/agent/events/{store.feed(account_id)['events'][0]['id']}/confirm"
    sent, checked = [], []

    async def flaky(settings, order):
        sent.append(order.direction)
        if order.direction == "ORDER_DIRECTION_SELL" and len(sent) == 1:
            raise TradeRejected("Отправка заявки", "Unexpected error during the API call")
        if order.direction == "ORDER_DIRECTION_BUY":
            raise TradeRejected("Отправка заявки", "Unexpected error during the API call")
        return {"orderId": "sell-ok"}

    async def reconcile(settings, account, instrument_id, since, side):
        checked.append(side)
        return "buy-on-account" if side == "buy" else None   # покупка дошла до брокера, хотя ответ был с ошибкой

    monkeypatch.setattr(basket_submit, "RETRY_DELAYS", (0, 0, 0))
    monkeypatch.setattr(mobile_api, "reconcile_order", reconcile)
    monkeypatch.setattr(mobile_api, "submit_confirmed_order", flaky)
    event = client.post(url, json={"confirm": True}, headers=headers).json()["event"]
    assert event["status"] == "confirmed" and {a["status"] for a in event["actions"]} == {"submitted"}
    assert sent == ["ORDER_DIRECTION_SELL", "ORDER_DIRECTION_SELL", "ORDER_DIRECTION_BUY"]
    assert checked == ["sell", "buy"]

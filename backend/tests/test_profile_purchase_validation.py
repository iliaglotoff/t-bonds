"""Покупка по подтверждённому инвестпрофилю с балансом 20 000 ₽."""

import json
from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal

import pytest

import mobile_api
from bond_agent import agent, monitor, rebalance_sources
from bond_agent.knowledge_tools import KnowledgeTools
from bond_agent.monitor import Account, Holding
from bond_agent.portfolio_builder import _issuer
from bond_agent.bond_research import RATING_ORDER
from test_mobile_api import client, _login
from test_profile_portfolio_rules import Market

PROFILES = [
    ("conservative", "AAA"),
    ("moderate_conservative", "AA-"),
    ("rational", "A+"),
    ("moderate_aggressive", "A-"),
    ("aggressive", "BBB+"),
    ("super_aggressive", "BBB-"),
    ("professional", "BB-"),
]
ACCOUNT = "profile-20k-qa"
HOLDING = "Группа4X0"
LEVELS = [
    ("AAA", 16.2),
    ("AA-", 17),
    ("A+", 18),
    ("A-", 19.3),
    ("BBB+", 21.0),
    ("BBB-", 24.4),
    ("BB-", 26.5),
]


class FixedMarket(Market):
    def __init__(self):
        items = [
            (f"Группа{level}X{index}", grade, y - index / 100)
            for level, (grade, y) in enumerate(LEVELS)
            for index in range(10)
        ]
        items += [
            ("А101", "AAA", 17.6),
            ("ГТЛК", "AAA", 17.5),
            ("ВнеСрока", "AAA", 17.4),
            ("Аморт", "AAA", 17.3),
            ("Флоат", "AAA", 17.2),
            ("Индекс", "AAA", 17.1),
            ("ТолькоКвал", "AAA", 17),
            ("ТолькоТест", "AAA", 16.9),
            ("НеТоргуется", "AAA", 16.8),
            ("Юани", "AAA", 16.7),
            ("НизкийОборот", "AAA", 16.65),
        ]
        super().__init__(items, ofz=4, cash="20000")
        self.calls = []
        self.ignore_max_maturity = False
        by_name = {row["name"].split()[0]: row for row in self.rows}
        for row in self.rows:
            row["maturityDate"] = (date.today() + timedelta(days=500)).isoformat()
        by_name["ВнеСрока"]["maturityDate"] = (
            date.today() + timedelta(days=5 * 365)
        ).isoformat()
        for name, flag in {
            "Аморт": "amortizationFlag",
            "Флоат": "floatingCouponFlag",
            "Индекс": "indexedNominalFlag",
            "ТолькоКвал": "forQualInvestorFlag",
        }.items():
            by_name[name][flag] = True
        by_name["ТолькоТест"]["requiredTests"] = ["bond"]
        by_name["НеТоргуется"]["apiTradeAvailableFlag"] = False
        by_name["Юани"]["nominal"]["currency"] = "cny"
        self.thin = by_name["НизкийОборот"]["ticker"]

    def use_varied_lots(self):
        for index, row in enumerate(self.rows):
            lot_price = 760 + index % 11 * 53
            row["nominal"]["value"] = str(lot_price)
            row["aciValue"]["value"] = str(Decimal(lot_price) / 100)
            if not row["name"].startswith("ВнеСрока"):
                row["maturityDate"] = (
                    date.today() + timedelta(days=150 + index % 9 * 62)
                ).isoformat()

    async def full_bond_catalog(self, args):
        self.calls.append("catalog")
        return [
            row
            for row in self.rows
            if self.ignore_max_maturity or row["maturityDate"] <= args["maturityDateTo"]
        ]

    async def call(self, name, args):
        self.calls.append(name)
        if name == "invest_get_trading_statuses":
            return json.dumps({"tradingStatuses": [
                {"ticker": iid.rsplit("_", 1)[0], "classCode": iid.rsplit("_", 1)[1], "marketOrderAvailableFlag": True}
                for iid in args["instrumentId"]]})
        return await super().call(name, args)

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return False


@pytest.fixture
def rig(client, monkeypatch):
    headers = _login(client)
    c = mobile_api.ctx(headers["Authorization"])
    c.store.assign_sandbox_account(c.user.user_id, ACCOUNT)
    c.store.set_sandbox_account(c.user.user_id, ACCOUNT)
    market = FixedMarket()
    monkeypatch.setattr(mobile_api, "TInvestMCPGateway", lambda *args: market)
    monkeypatch.setattr(agent, "TInvestMCPGateway", lambda *args: market)
    monkeypatch.setattr(
        KnowledgeTools, "call", lambda self, name, args: market.call(name, args)
    )

    async def account(settings, account_id):
        return Account(account_id, Decimal(20000))

    async def volume(settings, instrument_id, now):
        return Decimal(1) if instrument_id == f"{market.thin}_TQCB" else Decimal(10_000)

    monkeypatch.setattr(monitor, "read_account", account)
    monkeypatch.setattr(rebalance_sources, "recent_daily_volume", volume)

    async def no_update(*args):
        pass

    async def no_brand(*args):
        return False

    monkeypatch.setattr(mobile_api, "_monitor_quietly", no_update)
    monkeypatch.setattr(mobile_api, "attach_basket_brands", no_brand)
    sent = []

    async def submit(s, order):
        assert (
            s.is_sandbox
            and order.environment == "sandbox"
            and order.account_id == ACCOUNT
        )
        sent.append(order)
        return {"orderId": f"qa-{len(sent)}"}

    monkeypatch.setattr(mobile_api, "submit_confirmed_order", submit)
    return client, headers, market, sent


def configure(rig, index, **overrides):
    client, h, m, sent = rig
    name, grade = PROFILES[index]
    response = client.put(
        "/v1/declaration",
        headers=h,
        json={
            "profile_type": name,
            "risk_level": index + 1,
            "min_rating": grade,
            "amount_rub": 20000,
            "horizon_months": 36,
            "max_issuer_share_pct": 15,
            "min_issues": 6,
            "min_gov_share_pct": 0,
            "max_gov_share_pct": 40,
            "excluded_sectors": ["девелопмент", "лизинг"],
            "qualified_investor": False,
            **overrides,
        },
    )
    assert response.status_code == 200, response.text
    assert client.post("/v1/declaration/confirm", headers=h).json()["declaration"][
        "confirmed"
    ]
    return name, grade


def build(rig):
    client, h, _, _ = rig
    r = client.post("/v1/portfolio/build", headers=h, json={"amount_rub": 20000})
    assert r.status_code == 200, r.text
    return r.json()


def amounts(basket):
    gov = sum(
        leg["amount_rub"] for leg in basket["legs"] if leg["name"].startswith("ОФЗ")
    )
    return gov, basket["total_rub"]


@pytest.mark.parametrize("index", range(7))
def test_expected_profile_basket_and_confirm(rig, index):
    client, h, market, sent = rig
    name, floor = configure(rig, index)
    r = build(rig)
    b = r["basket"]
    gov, total = amounts(b)
    grades = sorted(
        {
            leg["rating"].split()[0]
            for leg in b["legs"]
            if not leg["name"].startswith("ОФЗ")
        }
    )
    print(
        "MATRIX",
        name,
        floor,
        ",".join(grades),
        len(b["legs"]),
        total,
        b["cash_left_rub"],
        round(gov / total * 100, 2),
        b["avg_yield_pct"],
    )
    assert grades == [floor]
    assert b["status"] == "pending" and not sent
    assert b["cash_rub"] == 20000 and b["budget_rub"] == 19700 and 0 < total <= 19700
    assert b["cash_left_rub"] == 20000 - total and len(b["legs"]) >= 6
    assert gov <= 0.4 * total
    limits = defaultdict(float)
    bad = {
        "А101",
        "ГТЛК",
        "ВнеСрока",
        "Аморт",
        "Флоат",
        "Индекс",
        "ТолькоКвал",
        "ТолькоТест",
        "НеТоргуется",
        "Юани",
    }
    for leg in b["legs"]:
        if not leg["name"].startswith("ОФЗ"):
            assert RATING_ORDER[leg["rating"].split()[0]] >= RATING_ORDER[floor]
            issuer = _issuer(leg["name"])
            assert issuer not in bad
            limits[issuer] += leg["amount_rub"]
    assert max(limits.values()) <= 0.15 * b["cash_rub"]
    payload = {"request_id": b["request_id"]}
    path = "/v1/basket/confirm"
    assert (
        client.post(path, headers=h, json={**payload, "confirm": False}).status_code
        == 400
        and not sent
    )
    result = client.post(path, headers=h, json={**payload, "confirm": True})
    assert result.status_code == 200, result.text
    assert result.json()["basket"]["status"] == "submitted"
    assert [(o.instrument_id, o.quantity) for o in sent] == [
        (leg["instrument_id"], leg["lots"]) for leg in b["legs"]
    ]
    assert (
        client.post(path, headers=h, json={**payload, "confirm": True}).status_code
        == 409
    )
    assert len(sent) == len(b["legs"])


def test_ofz_cap_uses_allocated_portfolio(rig):
    configure(rig, 0, max_gov_share_pct=20, max_issuer_share_pct=10)
    # Only four eligible corporate issuers, enough to prove the ratio when cash remains.
    rig[2].rows = [
        r
        for r in rig[2].rows
        if r["name"].startswith(
            ("ОФЗ", "Группа0X0", "Группа0X1", "Группа0X2", "Группа0X3")
        )
    ]
    gov, total = amounts(build(rig)["basket"])
    assert 0 < gov / total <= 0.20


def test_ofz_floor_with_indivisible_lots(rig):
    configure(
        rig,
        0,
        min_gov_share_pct=50,
        max_gov_share_pct=100,
        max_issuer_share_pct=20,
        min_issues=6,
    )
    # The corporate lots cost 1,200; the OFZ lots cost 2,600.
    m = rig[2]
    m.rows = [
        r
        for r in m.rows
        if r["name"].startswith(
            ("ОФЗ", "Группа0X0", "Группа0X1", "Группа0X2", "Группа0X3")
        )
    ]
    for row in m.rows:
        if row["name"].startswith("ОФЗ"):
            row["nominal"]["value"] = "2600"
            row["aciValue"]["value"] = "26"
        else:
            row["nominal"]["value"] = "1200"
            row["aciValue"]["value"] = "12"
    b = build(rig)["basket"]
    gov, total = amounts(b)
    assert gov / total >= 0.50


def test_horizon_if_catalog_includes_later_issues(rig):
    configure(rig, 0, max_gov_share_pct=0)
    rig[2].ignore_max_maturity = True
    b = build(rig)["basket"]
    assert not any(leg["name"].startswith("ВнеСрока") for leg in b["legs"])


def test_short_basket_is_built_with_a_warning(rig):
    configure(rig, 0, max_gov_share_pct=0, min_issues=10)
    rig[2].rows = [
        r
        for r in rig[2].rows
        if r["name"].startswith(
            ("ОФЗ", "Группа0X0", "Группа0X1", "Группа0X2", "Группа0X3")
        )
    ]
    result = build(rig)
    # Владелец продукта: меньше выпусков, чем в профиле, — не отказ, а корзина с предупреждением.
    basket = result["basket"]
    assert basket is not None and len(basket["legs"]) == 4
    assert any("минимум 10 выпусков" in w and "получилось 4" in w for w in basket["warnings"])
    # Подходящих компаний всего четыре: деньги не помогут, пополнить не предлагаем.
    assert basket["top_up_rub"] is None
    assert not any("пополните" in w for w in basket["warnings"])


def _few_companies_with_holdings(rig, monkeypatch, held):
    configure(rig, 0, max_gov_share_pct=0, min_issues=10)
    rig[2].rows = [r for r in rig[2].rows if r["name"].startswith(("Группа0X0", "Группа0X1", "Группа0X2", "Группа0X3"))]

    async def read(settings, account_id):
        return Account(account_id, Decimal(20000), [
            Holding(uid=f"held-{i}", name=f"Старая{i} 001Р-01", instrument_id=f"OLD{i}_TQCB", quantity=1, unit=Decimal(1000),
                    isin=f"RU000OLD{i:04d}")
            for i in range(held)
        ])

    monkeypatch.setattr(monitor, "read_account", read)
    return build(rig)["basket"]


def test_top_up_counts_issues_already_on_the_account(rig, monkeypatch):
    # Докупка к портфелю из восьми выпусков: минимум профиля — десять на весь счёт, а не на эту корзину.
    basket = _few_companies_with_holdings(rig, monkeypatch, held=8)
    assert basket is not None and 2 <= len(basket["legs"]) <= 4
    assert not any("минимум 10 выпусков" in w for w in basket["warnings"])
    assert basket["top_up_rub"] is None


def test_top_up_still_warns_when_the_account_stays_short(rig, monkeypatch):
    basket = _few_companies_with_holdings(rig, monkeypatch, held=3)
    assert basket is not None and len(basket["legs"]) <= 4
    assert any("минимум 10 выпусков, на счёте уже 3" in w for w in basket["warnings"])


def _leftover_notice(basket):
    spare = basket["budget_rub"] - basket["total_rub"]
    cheapest = min(leg["amount_rub"] / leg["quantity"] for leg in basket["legs"])
    return spare >= cheapest, any("к покупке подготовлено" in w for w in basket["warnings"])


def test_leftover_notice_only_when_another_bond_would_fit(rig):
    # Остаток меньше одной облигации — округление до лотов: клиенту об этом не сообщаем.
    configure(rig, 3)
    fits, noticed = _leftover_notice(build(rig)["basket"])
    assert (fits, noticed) == (False, False)
    # Подходящих компаний всего четыре: денег хватило бы ещё на облигации, но лимиты не дают — сообщаем.
    configure(rig, 0, max_gov_share_pct=0, min_issues=10)
    rig[2].rows = [r for r in rig[2].rows if r["name"].startswith(("ОФЗ", "Группа0X0", "Группа0X1", "Группа0X2", "Группа0X3"))]
    fits, noticed = _leftover_notice(build(rig)["basket"])
    assert (fits, noticed) == (True, True)


def test_top_up_covers_the_cheapest_issues_and_the_issuer_share():
    from bond_agent.portfolio_allocation import top_up_for_issues

    lots = [(f"Компания{i}", Decimal(1000 + i * 10), False) for i in range(14)]
    lots.append(("Компания0", Decimal(990), False))  # второй выпуск той же компании не добавляет выпуск
    common = dict(issuer_share=Decimal(10), reserve=Decimal("0.015"))
    # 12 самых дешёвых: 990 + 1010…1110 = 12 650 ₽; с запасом 1,5% нужно 12 843 ₽ на счёте.
    assert top_up_for_issues(lots, min_issues=12, cash=Decimal(10042), **common) == Decimal(2900)
    # Денег хватает — предлагать нечего.
    assert top_up_for_issues(lots, min_issues=12, cash=Decimal(13000), **common) is None
    # Выпусков на рынке меньше, чем нужно, — дело не в деньгах.
    assert top_up_for_issues(lots, min_issues=20, cash=Decimal(10042), **common) is None
    # Лимит на компанию 5%: один лот в 1 110 ₽ требует бюджета 22 200 ₽.
    assert top_up_for_issues(lots, min_issues=12, cash=Decimal(10042), issuer_share=Decimal(5),
                             reserve=Decimal("0.015")) == Decimal(12500)
    # Рейтинги проверены не у всех компаний: недостающие выпуски считаем по цене самого дорогого из известных.
    assert top_up_for_issues(lots[:10], min_issues=12, cash=Decimal(10042), more_issuers=True, **common) == Decimal(2800)
    assert top_up_for_issues(lots[:10], min_issues=12, cash=Decimal(10042), **common) is None
    # Каждый выпуск ОФЗ считается отдельно и под лимит на компанию не попадает.
    gov = [("ОФЗ", Decimal(900), True)] * 3 + lots[:2]
    assert top_up_for_issues(gov, min_issues=5, cash=Decimal(4000), **common) == Decimal(6300)


def test_portfolio_setup_respects_existing_issuer_holdings(rig, monkeypatch):
    configure(rig, 4, max_gov_share_pct=0, max_issuer_share_pct=10)

    async def read(settings, account_id):
        return Account(
            account_id,
            Decimal(20000),
            [
                Holding(
                    uid="qa",
                    name=f"{HOLDING} 001Р-01",
                    instrument_id="X_TQCB",
                    quantity=6,
                    unit=Decimal(1000),
                )
            ],
        )

    monkeypatch.setattr(monitor, "read_account", read)
    b = build(rig)["basket"]
    already = [leg for leg in b["legs"] if leg["name"].startswith(HOLDING)]
    assert not already


def test_turnover_limit_prevents_buying_one_lot_on_one_lot_daily(rig):
    configure(rig, 0, max_gov_share_pct=0, liquidity_limit_pct_of_daily_turnover=10)
    market = rig[2]
    basket = build(rig)["basket"]
    assert not any(
        leg["instrument_id"] == f"{market.thin}_TQCB" for leg in basket["legs"]
    )


def test_chat_protects_existing_issuer_holdings(rig, monkeypatch, tmp_path):
    from test_trade_intent_routes import make_agent

    configure(rig, 4, max_gov_share_pct=0, max_issuer_share_pct=10)
    client, h, m, sent = rig

    async def read(settings, account_id):
        return Account(
            account_id,
            Decimal(20000),
            [
                Holding(
                    uid="qa",
                    name=f"{HOLDING} 001Р-01",
                    instrument_id="X_TQCB",
                    quantity=6,
                    unit=Decimal(1000),
                )
            ],
        )

    def fake_agent(settings):
        instance = make_agent(tmp_path, settings)
        instance.knowledge_tools.call = m.call

        async def no_llm(*args, **kwargs):
            pytest.fail("Profile purchase should be deterministic")

        instance._completion_with_fallbacks = no_llm
        return instance

    monkeypatch.setattr(monitor, "read_account", read)
    monkeypatch.setattr(mobile_api, "BondAgent", fake_agent)
    response = client.post(
        "/v1/chat",
        headers=h,
        json={
            "messages": [
                {
                    "role": "user",
                    "content": "Купи облигации по моему профилю на 20 тысяч рублей",
                }
            ]
        },
    )
    assert response.status_code == 200, response.text
    assert not response.json()["failed"], response.json()
    b = client.get("/v1/basket", headers=h).json()["basket"]
    assert b is not None
    already = [leg for leg in b["legs"] if leg["name"].startswith(HOLDING)]
    assert not already and not sent


def test_confirmation_after_profile_changed(rig):
    configure(rig, 6)
    b = build(rig)["basket"]
    configure(rig, 0)
    client, h, _, sent = rig
    r = client.post(
        "/v1/basket/confirm",
        headers=h,
        json={"request_id": b["request_id"], "confirm": True},
    )
    assert r.status_code == 409 and not sent
    assert "Инвестиционный профиль изменился" in r.json()["detail"]


def test_ofz_ban_excludes_government_bonds_at_every_risk_level(rig):
    for index in range(7):
        configure(rig, index, max_gov_share_pct=0)
        basket = build(rig)["basket"]
        gov, total = amounts(basket)
        assert total > 0
        assert gov == 0


def test_issuer_limit_is_rechecked_before_sending_a_confirmed_basket(rig, monkeypatch):
    configure(rig, 3, max_gov_share_pct=0, max_issuer_share_pct=10)
    client, headers, _, sent = rig
    basket = build(rig)["basket"]
    leg = basket["legs"][0]

    async def account(settings, account_id):
        return Account(
            account_id,
            Decimal(20000),
            [
                Holding(
                    uid="active",
                    name=leg["name"],
                    instrument_id=leg["instrument_id"],
                    quantity=6,
                    unit=Decimal(1000),
                )
            ],
        )

    monkeypatch.setattr(monitor, "read_account", account)
    result = client.post(
        "/v1/basket/confirm",
        headers=headers,
        json={"request_id": basket["request_id"], "confirm": True},
    )
    assert result.status_code == 409
    assert "Изменился доступный лимит эмитента" in result.json()["detail"]
    assert sent == []


def test_profile_purchase_turns_provider_failure_into_a_readable_response(
    rig, monkeypatch
):
    configure(rig, 3)
    client, headers, _, submitted = rig

    async def unavailable(*args):
        raise RuntimeError("Source unavailable: https://private.example/market-data")

    monkeypatch.setattr(monitor, "read_account", unavailable)
    response = client.post(
        "/v1/portfolio/build", headers=headers, json={"amount_rub": 20000}
    )
    assert response.status_code == 502
    assert response.json() == {
        "detail": "Не удалось получить данные. Попробуйте немного позже."
    }
    assert not submitted


def test_mix_changes_with_profile_and_reallocates_to_corporates_without_ofz(rig):
    market = rig[2]
    market.use_varied_lots()

    shares = []
    for index in range(7):
        name, _ = configure(rig, index)
        with_ofz = build(rig)["basket"]
        gov, total = amounts(with_ofz)
        shares.append(gov / total)

        configure(rig, index, max_gov_share_pct=0)
        without_ofz = build(rig)["basket"]
        no_gov, corporate_total = amounts(without_ofz)
        assert no_gov == 0
        assert without_ofz["cash_rub"] == 20000 and 18000 <= corporate_total <= 19700
        assert len(without_ofz["legs"]) >= 8
        assert len({_issuer(leg["name"]) for leg in without_ofz["legs"]}) >= 8
        assert without_ofz["cash_left_rub"] == pytest.approx(20000 - corporate_total)
        print(
            "MIX",
            name,
            f"{total:.2f}",
            f"{gov / total * 100:.1f}",
            len(with_ofz["legs"]),
            f"{corporate_total:.2f}",
            len(without_ofz["legs"]),
        )

    assert 0.4 >= shares[0] > shares[1] > shares[2] > shares[3] > 0
    assert shares[4:] == [0, 0, 0]


@pytest.mark.parametrize("max_ofz, expected_ofz", [(40, 3000), (0, 0)])
def test_scarce_corporates_leave_cash_instead_of_filling_with_ofz(
    rig, max_ofz, expected_ofz
):
    configure(rig, 2, max_gov_share_pct=max_ofz, max_issuer_share_pct=10)
    market = rig[2]
    issuers = tuple(f"Группа2X{i}" for i in range(6))
    market.rows = [r for r in market.rows if r["name"].startswith(("ОФЗ", *issuers))]
    basket = build(rig)["basket"]
    gov, total = amounts(basket)
    assert gov == expected_ofz
    assert total - gov == 12000
    assert basket["cash_left_rub"] == 8000 - gov
    assert any("останется" in warning for warning in basket["warnings"])


def test_scarce_corporates_without_ofz_cap_are_topped_up_with_ofz(rig):
    """Ручной тест 3 декабря 2026: консервативный профиль без потолка ОФЗ вложил 30 341 ₽ из 98 500 ₽.

    Компаний с подходящим рейтингом мало, лимит на компанию маленький: недостающее добирается ОФЗ, а не остаётся деньгами.
    """
    configure(rig, 2, max_gov_share_pct=100, max_issuer_share_pct=10)
    market = rig[2]
    issuers = tuple(f"Группа2X{i}" for i in range(6))
    market.rows = [r for r in market.rows if r["name"].startswith(("ОФЗ", *issuers))]
    basket = build(rig)["basket"]
    gov, total = amounts(basket)
    assert total - gov == 12000
    assert gov == 7000 and basket["cash_left_rub"] == 1000   # без потолка было 3000 ₽ ОФЗ и 5000 ₽ остатка


@pytest.mark.parametrize(
    "text",
    [
        "Собери портфель по моему профилю на 20 тысяч рублей без ОФЗ",
        "Купи облигации по моему профилю на 20 тысяч рублей без ОФЗ",
    ],
)
def test_one_off_ofz_exclusion_is_honored_in_chat(rig, monkeypatch, tmp_path, text):
    from test_trade_intent_routes import make_agent

    configure(rig, 2)
    client, headers, market, sent = rig

    def configured_agent(settings):
        instance = make_agent(tmp_path, settings)
        instance.knowledge_tools.call = market.call

        async def no_llm(*args, **kwargs):
            pytest.fail(
                "Profile purchase with an explicit OFZ exclusion is deterministic"
            )

        instance._completion_with_fallbacks = no_llm
        return instance

    monkeypatch.setattr(mobile_api, "BondAgent", configured_agent)
    response = client.post(
        "/v1/chat",
        headers=headers,
        json={"messages": [{"role": "user", "content": text}]},
    )
    assert response.status_code == 200
    assert not response.json()["failed"], response.json()
    basket = client.get("/v1/basket", headers=headers).json()["basket"]
    assert basket is not None and amounts(basket)[0] == 0
    assert basket["status"] == "pending" and sent == []


# Конструктор на экране сборки: срок и приоритет доходности — необязательные параметры в рамке профиля.


def build_with(rig, **choice):
    client, h, _, _ = rig
    return client.post(
        "/v1/portfolio/build", headers=h, json={"amount_rub": 20000, **choice}
    )


def months_ahead(months):
    today = date.today()
    year, month = divmod(today.year * 12 + today.month - 1 + months, 12)
    from calendar import monthrange

    return date(year, month + 1, min(today.day, monthrange(year, month + 1)[1]))


def test_constructor_term_keeps_every_bond_inside_it(rig):
    configure(rig, 2)
    market = rig[2]
    for index, row in enumerate(market.rows):
        # Половина бумаг гасится через 300 дней, половина — через 500.
        row["maturityDate"] = (
            date.today() + timedelta(days=300 if index % 2 else 500)
        ).isoformat()
    whole = build_with(rig).json()["basket"]
    assert max(leg["maturity"] for leg in whole["legs"]) > months_ahead(12).isoformat()
    r = build_with(rig, term_months=12)
    assert r.status_code == 200, r.text
    year = r.json()["basket"]
    assert year["legs"] and year["status"] == "pending" and not rig[3]
    assert all(leg["maturity"] <= months_ahead(12).isoformat() for leg in year["legs"])


def test_constructor_term_without_bonds_says_so_and_builds_nothing(rig):
    configure(rig, 2)
    r = build_with(rig, term_months=12)  # все бумаги гасятся через 500 дней
    assert r.status_code == 200, r.text
    assert r.json()["basket"] is None
    assert r.json()["reply"] == "На срок до 1 года подходящих облигаций сейчас нет. Выберите срок длиннее."


def test_constructor_term_never_extends_the_profile_horizon(rig):
    configure(rig, 2, horizon_months=12)
    for row in rig[2].rows:
        row["maturityDate"] = (date.today() + timedelta(days=300)).isoformat()
    rig[2].rows[-1]["maturityDate"] = (date.today() + timedelta(days=700)).isoformat()
    basket = build_with(rig, term_months=36).json()["basket"]
    assert all(leg["maturity"] <= months_ahead(12).isoformat() for leg in basket["legs"])


def test_constructor_yield_priority_moves_ofz_inside_profile_bounds(rig):
    configure(rig, 2)  # рациональный: ориентир ОФЗ 20%, в профиле разрешено от 0 до 40%
    shares, yields = {}, {}
    for priority in ("reliable", "profile", "yield", None):
        r = build_with(rig, **({"yield_priority": priority} if priority else {}))
        assert r.status_code == 200, r.text
        basket = r.json()["basket"]
        gov, total = amounts(basket)
        shares[priority], yields[priority] = gov / total * 100, basket["avg_yield_pct"]
        for leg in basket["legs"]:
            if not leg["name"].startswith("ОФЗ"):
                assert RATING_ORDER[leg["rating"].split()[0]] >= RATING_ORDER["A+"]
    assert shares["profile"] == shares[None] and yields["profile"] == yields[None]
    assert shares["yield"] == 0
    assert shares["yield"] < shares["profile"] < shares["reliable"] <= 40.01
    assert yields["yield"] > yields["profile"] > yields["reliable"]


def test_constructor_reliable_prefers_higher_ratings(rig):
    configure(rig, 3, max_gov_share_pct=0)  # от A-, без ОФЗ: разница только в компаниях

    def grades(priority):
        legs = build_with(rig, yield_priority=priority).json()["basket"]["legs"]
        scores = [RATING_ORDER[leg["rating"].split()[0]] for leg in legs]
        assert min(scores) >= RATING_ORDER["A-"]
        return sum(scores) / len(scores)

    assert grades("reliable") > grades("profile") >= grades("yield")


def test_constructor_rejects_unknown_values(rig):
    configure(rig, 2)
    assert build_with(rig, term_months=6).status_code == 422
    assert build_with(rig, yield_priority="max").status_code == 422


# Бегунки конструктора: диапазон доходности с рынка и сборка под целевую доходность.


def constructor(rig, **query):
    client, h, _, _ = rig
    mobile_api.previews.clear()
    r = client.get("/v1/portfolio/constructor", headers=h, params=query)
    assert r.status_code == 200, r.text
    return r.json()


def test_constructor_range_comes_from_the_market_and_builds_nothing(rig):
    configure(rig, 2)  # рациональный: рейтинг от A+, ОФЗ от 0 до 40%
    client, h, _, sent = rig
    info = constructor(rig)
    assert info["horizon_months"] == 36 and info["term_months"] == 36
    assert info["yield_min_pct"] < info["yield_profile_pct"] < info["yield_max_pct"]
    assert 15 < info["yield_min_pct"] and info["yield_max_pct"] <= 18.0  # ОФЗ 15%, лучшие бумаги A+ дают 18%
    assert client.get("/v1/basket", headers=h).json()["basket"] is None and not sent
    assert constructor(rig, term_months=120)["term_months"] == 36  # срок длиннее профиля не действует


@pytest.mark.parametrize("index", range(7))
def test_constructor_target_yield_is_met_inside_the_profile(rig, index):
    name, floor = configure(rig, index)
    info = constructor(rig)
    low, high, base = info["yield_min_pct"], info["yield_max_pct"], info["yield_profile_pct"]
    assert low <= base <= high
    built = []
    for target in sorted({low, round((low + base) / 2, 1), base, round((base + high) / 2, 1), high}):
        r = build_with(rig, target_yield_pct=target)
        assert r.status_code == 200, r.text
        basket = r.json()["basket"]
        assert basket is not None and basket["status"] == "pending"
        gov, total = amounts(basket)
        print("TARGET", name, target, basket["avg_yield_pct"], round(gov / total * 100), len(basket["legs"]))
        assert abs(basket["avg_yield_pct"] - target) <= 0.2
        assert gov <= 0.4 * total + 0.01  # верхняя граница ОФЗ из профиля
        for leg in basket["legs"]:
            if not leg["name"].startswith("ОФЗ"):
                assert RATING_ORDER[leg["rating"].split()[0]] >= RATING_ORDER[floor]
        built.append(basket["avg_yield_pct"])
    assert built == sorted(built)  # бегунок вправо — доходность не ниже
    assert not rig[3]


def test_constructor_target_beyond_the_range_gives_the_nearest_portfolio(rig):
    configure(rig, 2)
    info = constructor(rig)
    top = build_with(rig, target_yield_pct=40).json()["basket"]
    assert abs(top["avg_yield_pct"] - info["yield_max_pct"]) <= 0.1
    assert amounts(top)[0] == 0
    bottom = build_with(rig, target_yield_pct=1).json()["basket"]
    assert abs(bottom["avg_yield_pct"] - info["yield_min_pct"]) <= 0.1
    assert amounts(bottom)[0] <= 0.4 * amounts(bottom)[1] + 0.01


def test_constructor_range_follows_the_term(rig):
    configure(rig, 2)
    for index, row in enumerate(rig[2].rows):
        # Короткие бумаги на рынке теста на 1 п.п. менее доходны: диапазон на год должен стать ниже.
        short = index % 2 == 1
        row["maturityDate"] = (date.today() + timedelta(days=300 if short else 500)).isoformat()
        if short:
            rig[2].yields[row["ticker"]] -= 1
    whole, year = constructor(rig), constructor(rig, term_months=12)
    assert year["term_months"] == 12
    assert year["yield_max_pct"] < whole["yield_max_pct"] and year["yield_min_pct"] < whole["yield_min_pct"]
    for target in (year["yield_min_pct"], year["yield_max_pct"]):
        basket = build_with(rig, term_months=12, target_yield_pct=target).json()["basket"]
        assert all(leg["maturity"] <= months_ahead(12).isoformat() for leg in basket["legs"])
        assert abs(basket["avg_yield_pct"] - target) <= 0.1


def test_constructor_range_is_counted_for_the_amount(rig):
    configure(rig, 2)
    small = constructor(rig, amount_rub=5000)   # пять лотов: портфель из нескольких бумаг
    for target in (small["yield_min_pct"], small["yield_profile_pct"], small["yield_max_pct"]):
        r = rig[0].post("/v1/portfolio/build", headers=rig[1], json={"amount_rub": 5000, "target_yield_pct": target})
        assert abs(r.json()["basket"]["avg_yield_pct"] - target) <= 0.1
    plain = rig[0].post("/v1/portfolio/build", headers=rig[1], json={"amount_rub": 5000}).json()["basket"]
    assert abs(plain["avg_yield_pct"] - small["yield_profile_pct"]) <= 0.1   # «по профилю» — то, что даст обычная сборка
    assert rig[0].get("/v1/portfolio/constructor", headers=rig[1], params={"amount_rub": 0}).status_code == 422


@pytest.mark.parametrize("gov_max", [50, 100])
def test_small_profile_checks_lot_cost_before_issuer_ratings(rig, monkeypatch, gov_max):
    client, headers, market, submitted = rig
    configure(rig, 0, horizon_months=12, max_gov_share_pct=gov_max, max_issuer_share_pct=5,
              min_issues=20, amount_rub=9985)
    market.cash = "9985.01"
    for row in market.rows:
        row["maturityDate"] = (date.today() + timedelta(days=300)).isoformat()

    async def account(settings, account_id):
        return Account(account_id, Decimal(market.cash))

    monkeypatch.setattr(monitor, "read_account", account)
    params = {"term_months": 12, "amount_rub": 9985}
    preview = constructor(rig, **params)
    assert market.calls.count("invest_get_positions") == 1
    assert not market.lookups
    cached = client.get("/v1/portfolio/constructor", headers=headers, params=params)
    assert cached.json() == preview and market.calls.count("invest_get_positions") == 1
    built = build_with(rig, **params)
    assert built.status_code == 200 and not submitted and not market.lookups
    assert market.calls.count("invest_get_positions") == 2  # one fresh balance per calculation
    basket = built.json()["basket"]
    if gov_max == 100:
        assert market.calls.count("invest_get_trading_statuses") == 1
        assert preview["yield_profile_pct"] > 0
        assert basket["status"] == "pending" and basket["legs"]
        assert all(leg["name"].startswith("ОФЗ") for leg in basket["legs"])
    else:
        assert "лимиту" in preview["note"] and basket is None

    # One AAA lot now fits the same issuer limit. The shortcut must not discard it.
    corporate = next(row for row in market.rows if row["name"].startswith("Группа0X0"))
    corporate["nominal"]["value"] = "480"
    constructor(rig, **params)
    assert set(market.lookups) == {"Группа0X0"}


def test_preview_overlaps_account_and_cash_without_duplicate_calls(rig, monkeypatch):
    import asyncio

    configure(rig, 0)
    market = rig[2]
    original = market.call
    portfolio_started, cash_started = asyncio.Event(), asyncio.Event()

    async def account(settings, account_id):
        portfolio_started.set()
        await asyncio.wait_for(cash_started.wait(), 2)
        return Account(account_id, Decimal(20000))

    async def market_read(name, arguments):
        if name == "invest_get_positions":
            cash_started.set()
            await asyncio.wait_for(portfolio_started.wait(), 2)
        return await original(name, arguments)

    monkeypatch.setattr(monitor, "read_account", account)
    monkeypatch.setattr(market, "call", market_read)
    assert constructor(rig)["yield_profile_pct"] > 0
    assert market.calls.count("invest_get_positions") == 1


def test_constructor_without_bonds_for_the_term_says_why(rig):
    configure(rig, 2)
    info = constructor(rig, term_months=12)  # все бумаги гасятся через 500 дней
    assert "yield_min_pct" not in info
    assert info["note"] == "На срок до 1 года подходящих облигаций сейчас нет. Выберите срок длиннее."


def test_constructor_needs_a_confirmed_profile_and_valid_values(rig):
    client, h, _, _ = rig
    assert client.get("/v1/portfolio/constructor", headers=h).status_code == 409
    configure(rig, 2)
    assert client.get("/v1/portfolio/constructor", headers=h, params={"term_months": 6}).status_code == 422
    assert build_with(rig, target_yield_pct=0).status_code == 422
    assert client.get("/v1/portfolio/constructor").status_code == 401


def test_constructor_range_skips_bonds_without_turnover_like_the_build_does(rig, monkeypatch):
    configure(rig, 2)  # рациональный, рейтинг от A+
    market = rig[2]
    # У пяти самых доходных компаний профиля нет оборота: сборка их отбрасывает и берёт следующие.
    thin = {row["ticker"] for row in market.rows if row["name"].startswith(("Группа2X0", "Группа2X1", "Группа2X2", "Группа2X3", "Группа2X4"))}
    assert len(thin) == 5

    async def volume(settings, instrument_id, now):
        return Decimal(0) if instrument_id.split("_")[0] in thin else Decimal(10_000)

    monkeypatch.setattr(rebalance_sources, "recent_daily_volume", volume)
    info = constructor(rig)
    plain = build(rig)["basket"]
    assert not thin & {leg["instrument_id"].split("_")[0] for leg in plain["legs"]}
    assert abs(plain["avg_yield_pct"] - info["yield_profile_pct"]) <= 0.1   # «по профилю» — то, что даст обычная сборка
    top = build_with(rig, target_yield_pct=info["yield_max_pct"]).json()["basket"]
    assert not thin & {leg["instrument_id"].split("_")[0] for leg in top["legs"]}
    assert abs(top["avg_yield_pct"] - info["yield_max_pct"]) <= 0.1


def test_constructor_says_what_holds_the_maximum(rig, monkeypatch):
    configure(rig, 2)  # рациональный: рейтинг от A+, 15% на компанию, счёт 20 000 ₽ — лимит 3 000 ₽
    info = constructor(rig)
    rows = {row["label"]: row["value"] for row in info["limits"]}
    assert rows["Рейтинг бумаг"] == "не ниже A+" and rows["Срок"] == "до 3 лет"
    assert rows["На одну компанию"] == "до 3\u00a0000\u00a0₽" or rows["На одну компанию"].replace("\u00a0", " ") == "до 3 000 ₽"
    assert "Компаний не проходит" not in rows   # лот стоит около тысячи: под лимит проходят все
    assert info["limits_hint"] == "Доходность выше дают только бумаги с рейтингом ниже вашего профиля."

    # Счёт на 5 000 ₽: лимит 750 ₽ меньше любого лота — компании не проходят, и совет меняется.
    async def small(settings, account_id):
        return Account(account_id, Decimal(5000))

    monkeypatch.setattr(monitor, "read_account", small)
    tight = constructor(rig)
    assert "limits" not in tight and "yield_max_pct" not in tight   # покупать нечего: диапазона нет
    assert tight["note"].startswith("Ни одна подходящая компания не проходит по лимиту")

    # Часть компаний дешевле лимита, часть дороже: строка считает, сколько не прошло.
    for index, row in enumerate(rig[2].rows):
        if not row["name"].startswith("ОФЗ") and index % 3:
            row["nominal"]["value"] = "600"
    mixed = constructor(rig)
    rows = {row["label"]: row["value"] for row in mixed["limits"]}
    blocked, total = rows["Компаний не проходит"].split(" из ")
    assert 0 < int(blocked) < int(total)

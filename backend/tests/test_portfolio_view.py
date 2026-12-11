import asyncio
from decimal import Decimal

from bond_agent import portfolio_view
from bond_agent.config import Settings


def _money(v):
    units, _, frac = f"{v:.9f}".partition(".")
    return {"currency": "rub", "units": units, "nano": int(frac)}


def test_overview_includes_nkd_and_restores_history(monkeypatch):
    async def fake_post(settings, method, payload):
        if method == "GetSandboxPortfolio":
            return {"totalAmountCurrencies": _money(1000), "positions": [{
                "instrumentType": "bond", "instrumentUid": "u1", "quantity": {"units": "10", "nano": 0},
                "currentPrice": _money(1010), "currentNkd": _money(5), "averagePositionPrice": _money(1000)}]}
        return {"hasNext": False, "items": [
            {"date": "2026-11-01T10:00:00Z", "operationType": "OPERATION_TYPE_INPUT", "payment": _money(11050)},
            {"date": "2026-11-05T10:00:00Z", "operationType": "OPERATION_TYPE_BUY", "instrumentType": "bond",
             "instrumentUid": "u1", "quantityDone": "10", "payment": _money(-10050)},
        ]}

    async def fake_rest(settings, service, method, payload):
        if method == "BondBy":
            return {"instrument": {"name": "Тест 001", "ticker": "T1", "classCode": "TQCB",
                                   "nominal": _money(1000), "brand": {"logoName": "t.png"}}}
        return {"candles": [{"time": "2026-11-03T00:00:00Z", "close": {"units": "99", "nano": 0}},
                            {"time": "2026-11-10T00:00:00Z", "close": {"units": "101", "nano": 0}}]}

    portfolio_view._bond_cache.clear()
    monkeypatch.setattr(portfolio_view, "_post", fake_post)
    monkeypatch.setattr(portfolio_view, "_rest", fake_rest)
    d = asyncio.run(portfolio_view.portfolio_overview(Settings(openrouter_api_key="x", t_invest_token="t"), "acc", "all"))

    assert d["total"] == 1000 + 10 * (1010 + 5)          # стоимость с НКД
    assert d["pnl"] == 100.0 and d["pnl_pct"] == 1.0      # (1010 − 1000) × 10
    assert d["positions"][0]["name"] == "Тест 001" and d["positions"][0]["logo"] == "t.png"
    values = {p["t"][:10]: p["value"] for p in d["series"]}
    assert values["2026-11-03"] == 11050                  # до покупки — только рубли
    assert values["2026-11-10"] == 1000 + 10 * (1010 + 5)  # после покупки: 101% × 1000 + НКД


def test_top_up_is_not_counted_as_period_gain(monkeypatch):
    async def fake_post(settings, method, payload):
        if method == "GetSandboxPortfolio":
            return {"totalAmountCurrencies": _money(6000), "positions": [{
                "instrumentType": "bond", "instrumentUid": "u1", "quantity": {"units": "10", "nano": 0},
                "currentPrice": _money(1010), "currentNkd": _money(0), "averagePositionPrice": _money(1000)}]}
        return {"hasNext": False, "items": [
            {"date": "2026-11-01T10:00:00Z", "operationType": "OPERATION_TYPE_INPUT", "payment": _money(11000)},
            {"date": "2026-11-02T10:00:00Z", "operationType": "OPERATION_TYPE_BUY", "instrumentType": "bond",
             "instrumentUid": "u1", "quantityDone": "10", "payment": _money(-10000)},
            {"date": "2026-11-08T10:00:00Z", "operationType": "OPERATION_TYPE_INPUT", "payment": _money(5000)},
        ]}

    async def fake_rest(settings, service, method, payload):
        if method == "BondBy":
            return {"instrument": {"name": "Тест 001", "nominal": _money(1000)}}
        return {"candles": [{"time": "2026-11-03T00:00:00Z", "close": {"units": "100", "nano": 0}},
                            {"time": "2026-11-10T00:00:00Z", "close": {"units": "101", "nano": 0}}]}

    portfolio_view._bond_cache.clear()
    monkeypatch.setattr(portfolio_view, "_post", fake_post)
    monkeypatch.setattr(portfolio_view, "_rest", fake_rest)
    d = asyncio.run(portfolio_view.portfolio_overview(Settings(openrouter_api_key="x", t_invest_token="t"), "acc", "all"))

    assert d["series"][0]["actual"] == 11000 and d["total"] == 16100
    assert d["series"][0]["value"] == 16000  # линия графика без ступеньки от пополнения
    assert d["change_period"] == 100.0  # рост цены 10 × 10 ₽; пополнение на 5000 ₽ не доход


def test_deals_fall_back_to_last_loaded_list(monkeypatch):
    calls = {"n": 0}

    async def fake_post(settings, method, payload):
        calls["n"] += 1
        if calls["n"] > 1:
            raise TimeoutError("T-Invest не ответил")
        return {"hasNext": False, "items": [{"id": "1", "date": "2026-11-08T10:00:00Z", "operationType": "OPERATION_TYPE_INPUT",
                                "instrumentUid": "rub", "figi": "RUB000UTSTOM", "payment": _money(5000)}]}

    portfolio_view._deals_cache.clear()
    monkeypatch.setattr(portfolio_view, "_post", fake_post)
    settings = Settings(openrouter_api_key="x", t_invest_token="t")
    first = asyncio.run(portfolio_view.account_deals(settings, "acc"))
    again = asyncio.run(portfolio_view.account_deals(settings, "acc"))  # обе попытки упали — отдаём прошлый список

    assert first == again and first[0]["kind"] == "Пополнение" and first[0]["amount"] == 5000.0
    assert first[0]["name"] is None  # рубли — не бумага: строка без названия и логотипа
    assert calls["n"] == 3



def test_issuer_shares_flag_only_companies_over_the_limit():
    positions = [
        {"name": "Биннофарм Групп 001Р-06", "value": 500_000, "logo": "b.png"},
        {"name": "Биннофарм Групп 001Р-01", "value": 400_000, "logo": "b.png"},
        {"name": "ОФЗ 26236", "value": 60_000}, {"name": "ОФЗ 26232", "value": 30_000},
        {"name": "Автодор ГК БО-005Р-16", "value": 5_000},
        {"name": "Магаданская область ГО2023", "value": 5_000},
    ]
    from decimal import Decimal

    shares = portfolio_view.issuer_shares(positions, Decimal(1_000_000), limit_pct=8)

    assert [s["name"] for s in shares] == ["Биннофарм Групп", "ОФЗ", "Автодор ГК", "Магаданская область"]
    assert shares[0]["share_pct"] == 90.0 and shares[0]["over_limit"] is True
    assert shares[1]["share_pct"] == 9.0 and shares[1]["over_limit"] is False  # госбумаги лимитом не ограничены
    assert not any(s["over_limit"] for s in shares[2:])
    assert not any(s["over_limit"] for s in portfolio_view.issuer_shares(positions, Decimal(1_000_000)))  # правил нет


def test_deals_name_funds_and_mark_money_and_fee_rows(monkeypatch):
    ops = [
        {"id": "in", "date": "2026-11-19T19:40:00Z", "operationType": "OPERATION_TYPE_INPUT", "figi": "RUB000UTSTOM",
         "instrumentUid": "rub", "instrumentType": "currency", "payment": _money(1100)},
        {"id": "sell", "date": "2026-11-17T20:39:00Z", "operationType": "OPERATION_TYPE_SELL", "figi": "TCS70A10A1L8",
         "instrumentUid": "fund-uid", "instrumentType": "etf", "quantityDone": "1", "payment": _money(14)},
        {"id": "fee", "date": "2025-12-25T17:53:00Z", "operationType": "OPERATION_TYPE_BROKER_FEE", "figi": "TCS60A101X76",
         "instrumentUid": "", "instrumentType": "etf", "type": "Удержание комиссии за операцию", "payment": _money(-1)},
        {"id": "zero", "date": "2025-12-24T10:00:00Z", "operationType": "OPERATION_TYPE_BROKER_FEE", "figi": "TCS60A101X76",
         "payment": _money(0)},
    ]
    asked = []

    async def fake_post(settings, method, payload):
        return {"hasNext": False, "items": ops}

    async def fake_rest(settings, service, method, payload):
        asked.append((method, payload["idType"], payload["id"]))
        assert method == "GetInstrumentBy"  # фонд — не облигация: BondBy для него не вызываем
        names = {"fund-uid": ("Т-Капитал ОФЗ", "TOFZ.png"), "TCS60A101X76": ("Крупнейшие компании РФ", "TMOS.png")}
        name, logo = names[payload["id"]]
        return {"instrument": {"name": name, "brand": {"logoName": logo, "logoBaseColor": "#000000"}}}

    portfolio_view._deals_cache.clear(); portfolio_view._instrument_cache.clear()
    monkeypatch.setattr(portfolio_view, "_post", fake_post)
    monkeypatch.setattr(portfolio_view, "_rest", fake_rest)
    deals = asyncio.run(portfolio_view.account_deals(Settings(openrouter_api_key="x", t_invest_token="t"), "acc2"))

    assert [d["id"] for d in deals] == ["in", "sell", "fee"]  # нулевая комиссия в историю не попадает
    top_up, sell, fee = deals
    assert (top_up["icon"], top_up["name"], top_up["logo"]) == ("money_in", None, None)
    assert (sell["icon"], sell["name"], sell["logo"], sell["quantity"]) == (None, "Т-Капитал ОФЗ", "TOFZ.png", 1)
    assert (fee["icon"], fee["kind"], fee["name"]) == ("fee", "Комиссия за операцию", "Крупнейшие компании РФ")
    assert ("GetInstrumentBy", "INSTRUMENT_ID_TYPE_UID", "fund-uid") in asked
    assert ("GetInstrumentBy", "INSTRUMENT_ID_TYPE_FIGI", "TCS60A101X76") in asked
    assert not any(a[2] in {"rub", "RUB000UTSTOM"} for a in asked)  # рубли — не бумага
    # Разделы для фильтров экрана «Операции» и вид бумаги для заголовка строки.
    assert (top_up["category"], sell["category"], fee["category"]) == ("money_in", "trade", "fee")
    assert sell["instrument_type"] == "etf"


def test_sale_results_close_earliest_buys_without_fees():
    """Результат продажи — как в операциях брокера: выручка минус расход на самые ранние покупки, комиссии не входят."""

    def op(i, kind, date, qty, payment, paper="uid"):
        return {"id": i, "operationType": f"OPERATION_TYPE_{kind}", "date": date, "instrumentUid": paper,
                "quantityDone": str(qty), "payment": _money(payment)}

    ops = [
        op("b1", "BUY", "2026-11-01T10:00:00Z", 10, -376),
        op("fee", "BROKER_FEE", "2026-11-01T10:00:01Z", 0, -1.13),
        op("s1", "SELL", "2026-11-02T10:00:00Z", 10, 372),
        op("b2", "BUY", "2026-11-03T10:00:00Z", 2, -200), op("b3", "BUY", "2026-11-04T10:00:00Z", 2, -220),
        op("s2", "SELL", "2026-11-05T10:00:00Z", 3, 330),          # 2 шт по 100 и 1 шт по 110
        op("orphan", "SELL", "2026-11-06T10:00:00Z", 5, 500, paper="moved-in"),  # покупки нет: бумаги переведены
    ]
    results = portfolio_view.sale_results(ops)

    assert results["s1"] == (-4, 376)
    assert results["s2"] == (20, 310)
    assert "orphan" not in results and "b1" not in results


def test_deal_details_split_price_accrued_interest_fee_and_trades():
    """Окно операции: 969,92 ₽ за облигацию — это цена 966,3 ₽ и НКД 3,62 ₽; комиссия приходит отдельной операцией."""

    buy = {"id": "b", "operationType": "OPERATION_TYPE_BUY", "instrumentType": "bond", "date": "2026-11-28T19:11:00Z",
           # Отрицательная сумма у брокера приходит с отрицательными и рублями, и копейками.
           "quantityDone": "1", "payment": {"currency": "rub", "units": "-969", "nano": -920000000}, "price": _money(966.3),
           "trades": [{"dateTime": "2026-11-28T19:11:02Z", "quantity": "1", "price": _money(966.3)}]}
    details = portfolio_view.deal_details(buy, {"b": Decimal("2.9")})
    assert (details["price"], details["accrued_rub"], details["fee_rub"]) == (966.3, 3.62, 2.9)
    assert details["trades"] == [{"time": "2026-11-28T19:11:02Z", "quantity": 1, "price": 966.3}]

    sell = {"id": "s", "operationType": "OPERATION_TYPE_SELL", "instrumentType": "share", "date": "2026-11-28T14:34:00Z",
            "quantityDone": "10", "payment": _money(372), "price": _money(37.2)}
    details = portfolio_view.deal_details(sell, {})
    assert (details["price"], details["accrued_rub"], details["fee_rub"]) == (37.2, None, None)   # у акции НКД нет
    assert details["trades"] == [{"time": "2026-11-28T14:34:00Z", "quantity": 10, "price": 37.2}]   # разбивки нет — одна сделка

    assert portfolio_view.deal_details({"id": "f", "operationType": "OPERATION_TYPE_BROKER_FEE", "payment": _money(-2.9)}, {}) == {}


def test_deal_category_groups_operation_types():
    cat = portfolio_view.deal_category
    assert cat("OPERATION_TYPE_BUY") == cat("OPERATION_TYPE_SELL_CARD") == "trade"
    assert cat("OPERATION_TYPE_BROKER_FEE") == "fee" and cat("OPERATION_TYPE_BOND_TAX") == "tax"
    assert cat("OPERATION_TYPE_COUPON") == cat("OPERATION_TYPE_DIVIDEND") == cat("OPERATION_TYPE_BOND_REPAYMENT_FULL") == "income"
    assert cat("OPERATION_TYPE_ACCRUING_VARMARGIN") == "varmargin"
    assert cat("OPERATION_TYPE_INPUT") == "money_in" and cat("OPERATION_TYPE_OUTPUT") == "money_out"
    assert cat("OPERATION_TYPE_OVERNIGHT") == "other"


def test_history_rewinds_partial_sales_and_flows_at_candle_boundaries():
    from datetime import datetime, timedelta, timezone
    from decimal import Decimal

    first = datetime(2026, 1, 1, tzinfo=timezone.utc)
    sale = first + timedelta(days=1)
    deposit = sale + timedelta(days=1)
    end = deposit + timedelta(days=1)
    position = {"uid": "held", "quantity": 1, "average_price": 800, "nkd": 2}
    events = [
        {"date": deposit.isoformat(), "operationType": "OPERATION_TYPE_INPUT", "payment": _money(100)},
        {"date": sale.isoformat(), "operationType": "OPERATION_TYPE_SELL", "instrumentUid": "sold",
         "quantityDone": "1", "quantity": "3", "payment": _money(950)},
        {"date": sale.isoformat(), "operationType": "OPERATION_TYPE_BROKER_FEE", "payment": _money(-2)},
    ]
    prices = {"held": [(deposit, Decimal(90))], "sold": [(first, Decimal(95)), (sale, Decimal(96))]}
    chart = portfolio_view._history_series(first, end, Decimal(1048), [position], events,
                                            {"held": {}, "sold": {}}, prices)
    assert [(p["actual"], p["value"]) for p in chart] == [(1752, 1852), (1750, 1850), (1950, 1950)]


def test_history_of_new_account_starts_at_deposit_and_keeps_accrued_of_sold_bonds():
    """Ручной тест 3 декабря 2026: у счёта, открытого сегодня, «за месяц» было +379 ₽ при фактических −49 ₽.

    График начинался с первой часовой свечи, а проданные облигации оценивались без НКД, оплаченного при покупке.
    """
    from datetime import datetime, timedelta, timezone
    from decimal import Decimal

    opened = datetime(2026, 12, 3, 17, 51, tzinfo=timezone.utc)
    at = lambda minutes: (opened + timedelta(minutes=minutes)).isoformat()
    events = [
        {"date": at(0), "operationType": "OPERATION_TYPE_INPUT", "payment": _money(100000)},
        {"date": at(4), "operationType": "OPERATION_TYPE_BUY", "instrumentUid": "b", "quantityDone": "10",
         "payment": _money(-9550), "accruedInt": _money(50)},
        {"date": at(39), "operationType": "OPERATION_TYPE_SELL", "instrumentUid": "b", "quantityDone": "10",
         "payment": _money(9550), "accruedInt": _money(50)},
        {"date": at(39), "operationType": "OPERATION_TYPE_BROKER_FEE", "payment": _money(-10)},
        {"date": at(49), "operationType": "OPERATION_TYPE_INPUT", "payment": _money(10)},
    ]
    candle = opened.replace(minute=0) + timedelta(hours=1)
    chart = portfolio_view._history_series(opened, opened + timedelta(hours=1), Decimal(100000), [], events,
                                            {"b": {}}, {"b": [(candle, Decimal(95))]})
    assert chart[0]["t"] == opened.isoformat()
    assert [(p["actual"], p["value"]) for p in chart] == [(100000, 100010), (100000, 100010)]
    # Доход периода — стоимость сейчас минус первая точка: −10 ₽ комиссии, а не плюс.
    assert 100000 - chart[0]["value"] == -10


def test_overview_tells_the_rating_and_sector_of_each_bond(monkeypatch):
    import json

    from bond_agent import monitor

    async def fake_post(settings, method, payload):
        if method == "GetSandboxPortfolio":
            return {"totalAmountCurrencies": _money(1000), "positions": [
                {"instrumentType": "bond", "instrumentUid": uid, "quantity": {"units": "1", "nano": 0},
                 "currentPrice": _money(price), "currentNkd": _money(0), "averagePositionPrice": _money(1000)}
                for uid, price in (("u1", 990), ("u2", 1010), ("u3", 950))]}
        return {"hasNext": False, "items": []}

    names = {"u1": "ХК Новотранс 002Р-01", "u2": "ОФЗ 26238", "u3": "Неведомая компания 001Р-01"}

    async def fake_rest(settings, service, method, payload):
        if method == "BondBy":
            return {"instrument": {"name": names[payload["id"]], "nominal": _money(1000)}}
        return {"candles": []}

    class Knowledge:
        async def call(self, name, args):
            found = [{"object_name": "", "subject_name": "ХК Новотранс", "agency": "АКРА", "rating": "A+(RU)",
                      "date": "2026-09-01"}] if args["query"] == "ХК Новотранс" else []
            return json.dumps({"matches": found})

    portfolio_view._bond_cache.clear()
    monkeypatch.setattr(monitor, "_rating_cache", {})
    monkeypatch.setattr(portfolio_view, "_post", fake_post)
    monkeypatch.setattr(portfolio_view, "_rest", fake_rest)
    settings = Settings(openrouter_api_key="x", t_invest_token="t")
    d = asyncio.run(portfolio_view.portfolio_overview(settings, "acc", "all", knowledge=Knowledge()))
    traits = {p["name"]: (p["issuer"], p["rating"], p["sector"]) for p in d["positions"]}
    assert traits == {
        "ХК Новотранс 002Р-01": ("ХК Новотранс", "A+", "Транспорт"),
        "ОФЗ 26238": ("ОФЗ", None, "Государство"),                      # рейтинг ОФЗ не выдумываем
        "Неведомая компания 001Р-01": ("Неведомая компания", None, None),
    }
    assert [p["name"] for p in d["positions"]] == ["ОФЗ 26238", "ХК Новотранс 002Р-01", "Неведомая компания 001Р-01"]
    plain = asyncio.run(portfolio_view.portfolio_overview(settings, "acc", "all"))  # без репозитория рейтингов
    assert all(p["rating"] is None for p in plain["positions"])

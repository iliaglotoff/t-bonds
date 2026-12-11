"""Налоги по счёту: чистый налог за год, прогноз с купонов и налог при продаже считает код."""
import asyncio
import json
from datetime import date

import pytest

from bond_agent import taxes
from bond_agent.config import Settings

TODAY = date(2026, 11, 21)


@pytest.fixture(autouse=True)
def _empty_memory():
    """Память о купонах общая на процесс: каждый тест начинает с пустой."""
    for store in (taxes._cache, taxes._schedules, taxes._loading):
        store.clear()
    yield
    for store in (taxes._cache, taxes._schedules, taxes._loading):
        store.clear()


def money(value):
    units = int(value)
    return {"currency": "rub", "units": str(units), "nano": int(round((value - units) * 1_000_000_000))}


def test_tax_operations_net_refunds_and_split_coupons():
    withheld, coupon_tax, coupons, rows = taxes.tax_operations([
        {"operationType": "OPERATION_TYPE_COUPON", "payment": money(1000), "date": "2026-03-01T10:00:00Z"},
        {"operationType": "OPERATION_TYPE_BOND_TAX", "payment": money(-130), "date": "2026-03-01T10:00:01Z", "type": "Удержание налога по купонам"},
        {"operationType": "OPERATION_TYPE_TAX", "payment": money(-50), "date": "2026-06-01T10:00:00Z"},
        {"operationType": "OPERATION_TYPE_TAX_CORRECTION", "payment": money(20), "date": "2026-07-01T10:00:00Z"},
        {"operationType": "OPERATION_TYPE_BROKER_FEE", "payment": money(-5), "date": "2026-07-02T10:00:00Z"},
    ])
    assert (float(withheld), float(coupon_tax), float(coupons)) == (160.0, 130.0, 1000.0)
    assert [(r["title"], r["amount_rub"]) for r in rows] == [
        ("Возврат налога", -20.0), ("Удержание налога", 50.0), ("Удержание налога по купонам", 130.0)]


def test_undeclared_coupon_uses_last_known_and_window_is_one_year():
    events = [
        {"eventType": "EVENT_TYPE_CPN", "payDate": "2026-12-01T00:00:00Z", "eventDate": "2026-12-01", "payOneBond": {"value": "10"}},
        {"eventType": "EVENT_TYPE_CPN", "payDate": "2027-06-01T00:00:00Z", "eventDate": "2027-06-01", "payOneBond": {"value": "0"}},
        {"eventType": "EVENT_TYPE_CPN", "payDate": "2027-12-01T00:00:00Z", "eventDate": "2027-12-01", "payOneBond": {"value": "10"}},
        {"eventType": "EVENT_TYPE_CALL", "payDate": "2027-01-01T00:00:00Z", "eventDate": "2027-01-01"},
    ]
    assert float(taxes.coupons_within(events, TODAY, date(2027, 11, 21))) == 20.0


def test_summary_counts_sale_tax_only_on_gains(monkeypatch):
    async def account_read(settings, method, payload):
        if method == "GetSandboxOperationsByCursor":
            assert payload["from"] == "2020-01-01T00:00:00Z"   # продажам года нужны покупки прошлых лет
            return {"hasNext": False, "items": [{"operationType": "OPERATION_TYPE_COUPON", "payment": money(1000), "date": "2026-03-01T10:00:00Z"},
                                   {"operationType": "OPERATION_TYPE_BOND_TAX", "payment": money(-130), "date": "2026-03-01T10:00:01Z"}]}
        return {"positions": [
            {"instrumentType": "bond", "instrumentUid": "win", "quantity": money(10), "currentPrice": money(1000), "averagePositionPrice": money(900)},
            {"instrumentType": "bond", "instrumentUid": "loss", "quantity": money(10), "currentPrice": money(850), "averagePositionPrice": money(900)},
            {"instrumentType": "currency", "instrumentUid": "rub", "quantity": money(500)}]}

    async def bond(settings, uid):
        return {"name": f"Выпуск {uid}", "ticker": uid.upper(), "classCode": "TQCB", "brand": {"logoName": f"{uid}.png"}}

    class Gateway:
        def __init__(self, *args): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *exc): return False

        async def call(self, name, arguments):
            assert name == "invest_get_bond_events"
            if arguments["instrumentId"].startswith("LOSS"):
                raise TimeoutError
            return json.dumps({"structuredContent": {"events": [
                {"eventType": "EVENT_TYPE_CPN", "payDate": "2027-01-10T00:00:00Z", "eventDate": "2027-01-10", "payOneBond": {"value": "50"}}]}})

    monkeypatch.setattr(taxes, "_account_read", account_read)
    monkeypatch.setattr(taxes, "_bond", bond)
    monkeypatch.setattr(taxes, "TInvestMCPGateway", Gateway)
    data = asyncio.run(taxes.tax_summary(Settings(openrouter_api_key="x", t_invest_token="t"), "acc", today=TODAY))
    assert (data["withheld_rub"], data["coupon_tax_paid_rub"], data["coupons_received_rub"]) == (130.0, 130.0, 1000.0)
    assert (data["unrealized_gain_rub"], data["unrealized_tax_rub"]) == (500.0, 65.0)   # убыток уменьшает прибыль: налог с остатка
    win, loss = data["positions"]
    assert (win["name"], win["gain_tax_rub"], win["coupons_rub"], win["coupon_tax_rub"]) == ("Выпуск win", 130.0, 500.0, 65.0)
    assert (loss["gain_tax_rub"], loss["coupons_rub"]) == (0.0, None)
    assert data["forecast_coupons_rub"] is None   # по одной бумаге событий нет — общий прогноз не показываем


def test_coupons_are_split_by_year_because_the_rate_depends_on_it():
    events = [
        {"eventType": "EVENT_TYPE_CPN", "payDate": "2026-12-01T00:00:00Z", "eventDate": "2026-12-01", "payOneBond": {"value": "10"}},
        {"eventType": "EVENT_TYPE_CPN", "payDate": "2027-06-01T00:00:00Z", "eventDate": "2027-06-01", "payOneBond": {"value": "0"}},
        {"eventType": "EVENT_TYPE_CPN", "payDate": "2027-09-01T00:00:00Z", "eventDate": "2027-09-01", "payOneBond": {"value": "12"}},
    ]
    split = taxes.coupons_by_year(events, TODAY, date(2027, 11, 21))
    assert {year: float(v) for year, v in split.items()} == {2026: 10.0, 2027: 22.0}   # необъявленный — как последний
    assert float(taxes.coupons_within(events, TODAY, date(2027, 11, 21))) == 32.0


def test_summary_gives_the_scale_from_2027_and_coupons_by_year(monkeypatch):
    async def account_read(settings, method, payload):
        if method == "GetSandboxOperationsByCursor":
            return {"hasNext": False, "items": []}
        return {"positions": [{"instrumentType": "bond", "instrumentUid": "a", "quantity": money(2),
                               "currentPrice": money(1000), "averagePositionPrice": money(1000)}]}

    async def bond(settings, uid):
        return {"name": "Выпуск А", "ticker": "A", "classCode": "TQCB"}

    class Gateway:
        def __init__(self, *args): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *exc): return False

        async def call(self, name, arguments):
            return json.dumps({"structuredContent": {"events": [
                {"eventType": "EVENT_TYPE_CPN", "payDate": "2026-12-15T00:00:00Z", "eventDate": "2026-12-15", "payOneBond": {"value": "40"}},
                {"eventType": "EVENT_TYPE_CPN", "payDate": "2027-03-15T00:00:00Z", "eventDate": "2027-03-15", "payOneBond": {"value": "40"}},
                {"eventType": "EVENT_TYPE_CPN", "payDate": "2027-06-15T00:00:00Z", "eventDate": "2027-06-15", "payOneBond": {"value": "40"}}]}})

    monkeypatch.setattr(taxes, "_account_read", account_read)
    monkeypatch.setattr(taxes, "_bond", bond)
    monkeypatch.setattr(taxes, "TInvestMCPGateway", Gateway)
    data = asyncio.run(taxes.tax_summary(Settings(openrouter_api_key="x", t_invest_token="t"), "acc", today=TODAY))
    assert data["forecast_years"] == [{"year": 2026, "coupons_rub": 80.0}, {"year": 2027, "coupons_rub": 160.0}]
    assert data["positions"][0]["coupons_by_year"] == data["forecast_years"]
    assert (data["forecast_coupons_rub"], data["forecast_tax_rub"]) == (240.0, 31.2)  # брокер удержит 13% со всего
    assert data["progressive_from_year"] == 2027 and data["agent_rate_pct"] == 13.0
    assert [(b["from_rub"], b["to_rub"], b["rate_pct"]) for b in data["scale"]] == [
        (0.0, 2_400_000.0, 13.0), (2_400_000.0, 5_000_000.0, 15.0), (5_000_000.0, 20_000_000.0, 18.0),
        (20_000_000.0, 50_000_000.0, 20.0), (50_000_000.0, None, 22.0)]
    assert "24 ноября 2026" in data["law_note"]


def trade(kind, date_, uid, qty, payment, op_id=None, **extra):
    return {"operationType": f"OPERATION_TYPE_{kind}", "date": date_, "instrumentUid": uid, "id": op_id or f"{kind}-{date_}",
            "quantity": qty, "quantityRest": 0, "payment": money(payment) if payment >= 0 else
            {"currency": "rub", "units": str(int(payment)), "nano": int(round((payment - int(payment)) * 1_000_000_000))}, **extra}


def fee(parent, amount):
    return {"operationType": "OPERATION_TYPE_BROKER_FEE", "date": "2026-01-01T00:00:00Z", "parentOperationId": parent,
            "payment": {"currency": "rub", "units": str(-int(amount)), "nano": -int(round((amount - int(amount)) * 1_000_000_000))}}


def test_sales_close_the_earliest_buys_and_count_coupon_money_and_fees():
    ops = [
        trade("BUY", "2025-03-01T10:00:00Z", "a", 2, -2000, "b1"), fee("b1", 6),      # 1003 за штуку
        trade("BUY", "2026-02-01T10:00:00Z", "a", 1, -1100, "b2"), fee("b2", 3),      # 1103 за штуку
        trade("SELL", "2026-05-01T10:00:00Z", "a", 2, 2200, "s1"), fee("s1", 4),      # закрывает обе покупки 2025 года
        trade("SELL", "2025-06-01T10:00:00Z", "b", 1, 500, "old"),                    # продажа прошлого года — не в счёт
    ]
    result, complete = taxes.realized_sales(ops, 2026)
    assert float(result) == 2200 - 4 - 2006                                           # 190 ₽ прибыли
    assert complete is False                                                          # у бумаги b покупка не найдена
    loss, complete = taxes.realized_sales([trade("BUY", "2026-01-10T10:00:00Z", "c", 10, -400, "b3"),
                                           trade("SELL", "2026-11-28T10:00:00Z", "c", 10, 372, "s3"), fee("s3", 1.12)], 2026)
    assert (float(loss), complete) == (-29.12, True)


def test_redemption_closes_what_is_left_and_a_partial_sale_keeps_the_rest():
    ops = [trade("BUY", "2026-01-10T10:00:00Z", "a", 3, -2700, "b1"),
           trade("SELL", "2026-03-10T10:00:00Z", "a", 1, 950, "s1"),
           trade("BOND_REPAYMENT_FULL", "2026-09-10T10:00:00Z", "a", 0, 2000, "r1")]
    result, complete = taxes.realized_sales(ops, 2026)
    assert (float(result), complete) == (50 + 200, True)


def test_a_loss_on_sales_this_year_lowers_the_tax_on_selling_today(monkeypatch):
    async def account_read(settings, method, payload):
        if method == "GetSandboxOperationsByCursor":
            return {"hasNext": False, "items": [
                trade("BUY", "2026-01-10T10:00:00Z", "gone", 10, -400, "b1"),
                trade("SELL", "2026-06-10T10:00:00Z", "gone", 10, 300, "s1"),         # убыток 100 ₽
                {"operationType": "OPERATION_TYPE_COUPON", "payment": money(1000), "date": "2026-03-01T10:00:00Z"},
                {"operationType": "OPERATION_TYPE_BOND_TAX", "payment": {"currency": "rub", "units": "-130", "nano": 0}, "date": "2026-03-01T10:00:01Z"},
                {"operationType": "OPERATION_TYPE_TAX", "payment": {"currency": "rub", "units": "-20", "nano": 0}, "date": "2026-07-01T10:00:00Z"},
                {"operationType": "OPERATION_TYPE_COUPON", "payment": money(500), "date": "2025-03-01T10:00:00Z"},   # прошлый год
            ]}
        return {"positions": [{"instrumentType": "bond", "instrumentUid": "a", "quantity": money(10),
                               "currentPrice": money(1000), "averagePositionPrice": money(950)}]}

    async def bond(settings, uid):
        return {"name": "Выпуск А", "ticker": "A", "classCode": "TQCB"}

    class Gateway:
        def __init__(self, *args): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *exc): return False
        async def call(self, name, arguments): return json.dumps({"structuredContent": {"events": []}})

    monkeypatch.setattr(taxes, "_account_read", account_read)
    monkeypatch.setattr(taxes, "_bond", bond)
    monkeypatch.setattr(taxes, "TInvestMCPGateway", Gateway)
    data = asyncio.run(taxes.tax_summary(Settings(openrouter_api_key="x", t_invest_token="t"), "acc", today=TODAY))
    assert (data["coupons_received_rub"], data["withheld_rub"], data["coupon_tax_paid_rub"]) == (1000.0, 150.0, 130.0)
    assert (data["realized_gain_rub"], data["sale_tax_paid_rub"]) == (-100.0, 20.0)
    assert data["unrealized_gain_rub"] == 500.0
    assert data["unrealized_tax_rub"] == 32.0                                         # 13% от 500 − 100, минус уже удержанные 20


def test_a_gain_on_sales_this_year_is_taxed_together_with_selling_today(monkeypatch):
    async def account_read(settings, method, payload):
        if method == "GetSandboxOperationsByCursor":
            return {"hasNext": False, "items": [trade("BUY", "2026-01-10T10:00:00Z", "gone", 10, -400, "b1"),
                                   trade("SELL", "2026-06-10T10:00:00Z", "gone", 10, 600, "s1")]}   # прибыль 200 ₽
        return {"positions": [{"instrumentType": "bond", "instrumentUid": "a", "quantity": money(10),
                               "currentPrice": money(1000), "averagePositionPrice": money(950)}]}

    async def bond(settings, uid):
        return {"name": "Выпуск А", "ticker": "A", "classCode": "TQCB"}

    class Gateway:
        def __init__(self, *args): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *exc): return False
        async def call(self, name, arguments): return json.dumps({"structuredContent": {"events": []}})

    monkeypatch.setattr(taxes, "_account_read", account_read)
    monkeypatch.setattr(taxes, "_bond", bond)
    monkeypatch.setattr(taxes, "TInvestMCPGateway", Gateway)
    data = asyncio.run(taxes.tax_summary(Settings(openrouter_api_key="x", t_invest_token="t"), "acc", today=TODAY))
    assert (data["realized_gain_rub"], data["unrealized_gain_rub"], data["sale_tax_paid_rub"]) == (200.0, 500.0, 0.0)
    assert data["unrealized_tax_rub"] == 91.0                                         # 13% от итога года 700 ₽


def _schedule_gateway(monkeypatch, *, delay=0.0, broken=()):
    """Подменный брокер: считает соединения и запросы купонов."""
    log = {"sessions": 0, "calls": []}

    class Gateway:
        def __init__(self, *args): pass
        async def __aenter__(self):
            log["sessions"] += 1
            return self
        async def __aexit__(self, *exc): return False
        async def call(self, name, arguments):
            log["calls"].append(arguments["instrumentId"])
            await asyncio.sleep(delay)
            if arguments["instrumentId"] in broken:
                return json.dumps({"isError": True, "content": [{"type": "text", "text": "{\"type\": \"UNAVAILABLE\"}"}]})
            return json.dumps({"structuredContent": {"events": [
                {"eventType": "EVENT_TYPE_CPN", "payDate": "2027-01-10T00:00:00Z", "eventDate": "2027-01-10", "payOneBond": {"value": "50"}}]}})

    monkeypatch.setattr(taxes, "TInvestMCPGateway", Gateway)
    return log


def _settings():
    return Settings(openrouter_api_key="x", t_invest_token="t")


def test_coupon_schedules_are_read_from_the_broker_only_once(monkeypatch):
    log = _schedule_gateway(monkeypatch)

    async def run():
        first = await taxes.coupon_schedules(_settings(), "acc", ["A_TQCB", "B_TQCB"], TODAY)
        second = await taxes.coupon_schedules(_settings(), "other", ["A_TQCB", "B_TQCB"], TODAY)   # график общий для всех
        third = await taxes.coupon_schedules(_settings(), "acc", ["A_TQCB", "C_TQCB"], TODAY)      # новая бумага — только она
        return first, second, third

    first, second, third = asyncio.run(run())
    assert first == second == {"A_TQCB": {2027: 50}, "B_TQCB": {2027: 50}}
    assert set(third) == {"A_TQCB", "C_TQCB"}
    assert sorted(log["calls"]) == ["A_TQCB", "B_TQCB", "C_TQCB"] and log["sessions"] == 2


def test_parallel_openings_share_one_load_and_an_abandoned_load_finishes(monkeypatch):
    log = _schedule_gateway(monkeypatch, delay=0.05)

    async def run():
        both = await asyncio.gather(*[taxes.coupon_schedules(_settings(), "acc", ["A_TQCB"], TODAY) for _ in range(3)])
        with pytest.raises(asyncio.TimeoutError):   # экран перестал ждать
            await asyncio.wait_for(taxes.coupon_schedules(_settings(), "acc", ["B_TQCB"], TODAY), 0.01)
        await asyncio.sleep(0.1)                    # а загрузка дошла до конца
        return both, await taxes.coupon_schedules(_settings(), "acc", ["B_TQCB"], TODAY)

    both, later = asyncio.run(run())
    assert both == [{"A_TQCB": {2027: 50}}] * 3 and later == {"B_TQCB": {2027: 50}}
    assert log["calls"] == ["A_TQCB", "B_TQCB"]


def test_broker_error_is_not_remembered_as_no_coupons(monkeypatch):
    log = _schedule_gateway(monkeypatch, broken=("BAD_TQCB",))

    async def run():
        first = await taxes.coupon_schedules(_settings(), "acc", ["A_TQCB", "BAD_TQCB"], TODAY)
        await taxes.coupon_schedules(_settings(), "acc", ["A_TQCB", "BAD_TQCB"], TODAY)    # сразу не повторяем
        for key, (_, value) in list(taxes._schedules.items()):
            if value is None:
                taxes._schedules[key] = (0.0, None)                                        # прошла минута
        await taxes.coupon_schedules(_settings(), "acc", ["A_TQCB", "BAD_TQCB"], TODAY)
        return first

    assert asyncio.run(run()) == {"A_TQCB": {2027: 50}}
    assert log["calls"].count("BAD_TQCB") == 2 and log["calls"].count("A_TQCB") == 1


def test_overview_warms_coupons_without_waiting(monkeypatch):
    log = _schedule_gateway(monkeypatch, delay=0.02)

    async def run():
        taxes.warm_coupons(_settings(), "acc", ["A_TQCB"])
        assert log["calls"] == []                   # ответ портфеля не ждёт купонов
        await asyncio.sleep(0.08)
        taxes.warm_coupons(_settings(), "acc", ["A_TQCB"])
        await asyncio.sleep(0.03)

    asyncio.run(run())
    assert log["calls"] == ["A_TQCB"]


def test_schedule_memory_is_bounded(monkeypatch):
    _schedule_gateway(monkeypatch)
    monkeypatch.setattr(taxes, "MAX_SCHEDULES", 10)
    asyncio.run(taxes.coupon_schedules(_settings(), "acc", [f"P{i}_TQCB" for i in range(40)], TODAY))
    assert len(taxes._schedules) <= 10

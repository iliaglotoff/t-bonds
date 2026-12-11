"""Сбой T‑Invest при отправке корзины (финальный тест 3 декабря 2026: 5 из 12 заявок — «Unexpected error during the API call»).

Заявка повторяется сама, но только после сверки со счётом: у invest_create_order нет ключа идемпотентности.
"""
import asyncio
from datetime import datetime, timezone

import httpx
import pytest

import mobile_api
from bond_agent import basket_submit
from bond_agent.basket import Basket, BasketLeg, BasketStore
from bond_agent.basket_submit import Identity, ReconcileError, is_transient, submit_leg
from bond_agent.config import Settings
from bond_agent.orders import SandboxBuyOrder
from bond_agent.trading import TradeRejected, friendly_trade_error
from test_mobile_api import client, _login  # noqa: F401

UNEXPECTED = TradeRejected("Отправка заявки", "Unexpected error during the API call")


def _basket(account="acc", statuses=("pending",)):
    legs = [BasketLeg(instrument_id=f"RU000A10FG7{i}_TQCB", name=f"Выпуск {i}", quantity=8, lots=8,
                      price_pct=100, amount_rub=8000, status=st) for i, st in enumerate(statuses)]
    return Basket(account_id=account, title="Портфель", budget_rub=100000, cash_rub=100000,
                  total_rub=8000 * len(legs), cash_left_rub=0, legs=legs, environment="sandbox",
                  order_type="ORDER_TYPE_MARKET", created_at=datetime(2026, 12, 3, 7, 37, tzinfo=timezone.utc))


def _order():
    return SandboxBuyOrder(account_id="acc", instrument_id="RU000A10FG70_TQCB", instrument_name="Выпуск 0",
                           quantity=8, environment="sandbox", order_type="ORDER_TYPE_MARKET", status="submitting", rationale="Портфель")


async def _no_sleep(_):
    return None


def _run(coro):
    return asyncio.run(coro)


def test_only_broker_outages_are_retried():
    assert is_transient(UNEXPECTED)
    assert is_transient(httpx.ConnectTimeout("t"))
    assert not is_transient(TradeRejected("Отправка заявки", "Not enough assets 30042"))
    assert not is_transient(PermissionError("Цена выросла"))
    assert friendly_trade_error(UNEXPECTED) == "У T‑Invest временный сбой, заявка не прошла. Повторите через минуту."


def test_transient_failure_is_retried_silently_after_checking_the_account(monkeypatch):
    calls, checks = [], []

    async def submit(settings, order):
        calls.append(order)
        if len(calls) < 3:
            raise UNEXPECTED
        return {"orderId": "ok"}

    async def reconcile(settings, basket, leg):
        checks.append(leg.instrument_id)
        return None

    monkeypatch.setattr(basket_submit, "reconcile_leg", reconcile)
    b = _basket()
    result = _run(submit_leg(Settings(openrouter_api_key="x", t_invest_token="t"), b, b.legs[0], _order(), submit, deadline=1e12, sleep=_no_sleep))
    assert result == {"orderId": "ok"} and len(calls) == 3 and len(checks) == 2


def test_order_found_on_the_account_is_never_sent_again(monkeypatch):
    calls = []

    async def submit(settings, order):
        calls.append(order)
        raise UNEXPECTED

    async def reconcile(settings, basket, leg):
        return "broker-order"

    monkeypatch.setattr(basket_submit, "reconcile_leg", reconcile)
    b = _basket()
    assert _run(submit_leg(Settings(openrouter_api_key="x", t_invest_token="t"), b, b.legs[0], _order(), submit, deadline=1e12, sleep=_no_sleep)) == {"orderId": "broker-order"}
    assert len(calls) == 1


def test_no_resend_when_the_account_cannot_be_checked(monkeypatch):
    calls = []

    async def submit(settings, order):
        calls.append(order)
        raise UNEXPECTED

    async def reconcile(settings, basket, leg):
        raise ReconcileError()

    monkeypatch.setattr(basket_submit, "reconcile_leg", reconcile)
    b = _basket()
    with pytest.raises(ReconcileError):
        _run(submit_leg(Settings(openrouter_api_key="x", t_invest_token="t"), b, b.legs[0], _order(), submit, deadline=1e12, sleep=_no_sleep))
    assert len(calls) == 1


def test_four_attempts_then_error_and_definite_rejections_are_not_retried(monkeypatch):
    async def reconcile(settings, basket, leg):
        return None

    monkeypatch.setattr(basket_submit, "reconcile_leg", reconcile)
    b = _basket()
    for error, expected in ((UNEXPECTED, 4), (TradeRejected("Отправка заявки", "Not enough assets"), 1)):
        calls = []

        async def submit(settings, order):
            calls.append(order)
            raise error

        with pytest.raises(TradeRejected):
            _run(submit_leg(Settings(openrouter_api_key="x", t_invest_token="t"), b, b.legs[0], _order(), submit, deadline=1e12, sleep=_no_sleep))
        assert len(calls) == expected


def test_retries_stop_at_the_basket_deadline(monkeypatch):
    calls = []

    async def submit(settings, order):
        calls.append(order)
        raise UNEXPECTED

    b = _basket()
    with pytest.raises(TradeRejected):
        _run(submit_leg(Settings(openrouter_api_key="x", t_invest_token="t"), b, b.legs[0], _order(), submit, deadline=0, sleep=_no_sleep, clock=lambda: 10.0))
    assert len(calls) == 1


def test_account_match_by_uid_figi_or_ticker():
    ident = Identity("RU000A10FG76", "TQCB", "uid-1", "figi-1")
    assert ident.matches({"instrumentUid": "uid-1"})
    assert ident.matches({"figi": "figi-1"})
    assert ident.matches({"ticker": "RU000A10FG76", "classCode": "TQCB"})
    assert not ident.matches({"ticker": "RU000A10FG76", "classCode": "TQOB", "instrumentUid": "other"})


def test_existing_buy_reads_active_orders_and_operations(monkeypatch):
    ident = Identity("T", "TQCB", "uid-1", "figi-1")
    seen = []

    async def account_read(settings, method, payload):
        seen.append(method)
        if method == "GetSandboxOrders":
            return {"orders": [{"direction": "ORDER_DIRECTION_SELL", "instrumentUid": "uid-1", "orderId": "sell"}]}
        return {"operations": [
            {"operationType": "OPERATION_TYPE_BUY", "state": "OPERATION_STATE_CANCELED", "instrumentUid": "uid-1", "id": "x"},
            {"operationType": "OPERATION_TYPE_BUY", "state": "OPERATION_STATE_EXECUTED", "instrumentUid": "uid-1",
             "parentOperationId": "buy-1"},
        ]}

    monkeypatch.setattr(basket_submit, "_account_read", account_read)
    since = datetime(2026, 12, 3, tzinfo=timezone.utc)
    assert _run(basket_submit.existing_buy(Settings(openrouter_api_key="x", t_invest_token="t"), "acc", ident, since)) == "buy-1"
    assert seen == ["GetSandboxOrders", "GetSandboxOperations"]


def test_manual_retry_marks_legs_found_on_the_account_and_resends_only_the_rest(client, monkeypatch):  # noqa: F811
    headers = _login(client)
    c = mobile_api.ctx(headers["Authorization"])
    c.store.assign_sandbox_account(c.user.user_id, "sb-qa")
    c.store.set_sandbox_account(c.user.user_id, "sb-qa")
    c = mobile_api.ctx(headers["Authorization"])
    b = _basket(account=c.settings.sandbox_account_id, statuses=("submitted", "failed", "failed"))
    b.status = "partial"
    b.profile_revision = None
    BasketStore(c.settings.basket_path).save(b)
    sent = []

    async def reconcile(settings, basket, leg):
        return "already-there" if leg.instrument_id.endswith("1_TQCB") else None

    async def submit(settings, order):
        sent.append(order.instrument_id)
        return {"orderId": "new"}

    monkeypatch.setattr(mobile_api, "reconcile_leg", reconcile)
    monkeypatch.setattr(basket_submit, "reconcile_leg", reconcile)
    monkeypatch.setattr(mobile_api, "submit_confirmed_order", submit)
    monkeypatch.setattr(mobile_api.DeclarationStore, "get", lambda self: None)
    response = client.post("/v1/basket/confirm", headers=headers, json={"request_id": b.request_id, "confirm": True})
    assert response.status_code == 200, response.text
    assert sent == ["RU000A10FG72_TQCB"]
    assert response.json()["basket"]["status"] == "submitted"


def test_manual_retry_is_refused_when_the_account_cannot_be_checked(client, monkeypatch):  # noqa: F811
    headers = _login(client)
    c = mobile_api.ctx(headers["Authorization"])
    c.store.assign_sandbox_account(c.user.user_id, "sb-qa")
    c.store.set_sandbox_account(c.user.user_id, "sb-qa")
    c = mobile_api.ctx(headers["Authorization"])
    b = _basket(account=c.settings.sandbox_account_id, statuses=("submitted", "failed"))
    b.status = "partial"
    BasketStore(c.settings.basket_path).save(b)
    sent = []

    async def reconcile(settings, basket, leg):
        raise ReconcileError()

    async def submit(settings, order):
        sent.append(order)
        return {}

    monkeypatch.setattr(mobile_api, "reconcile_leg", reconcile)
    monkeypatch.setattr(mobile_api, "submit_confirmed_order", submit)
    response = client.post("/v1/basket/confirm", headers=headers, json={"request_id": b.request_id, "confirm": True})
    assert response.status_code == 502 and not sent


def _feed_event(account, kind, subject, status="new"):
    from bond_agent.monitor_store import MonitorEvent
    return MonitorEvent(kind=kind, subject=subject, title=f"{kind} {subject}", text="", status=status, account_id=account)


def test_spent_money_proposals_leave_the_feed_and_others_stay(tmp_path):
    """Ручной тест 3 декабря 2026: после покупки портфеля в мониторинге висело «Свободно 11 985 ₽ — купить…»."""
    from bond_agent import monitor_store
    from bond_agent.monitor_store import MonitorState, MonitorStore

    store = MonitorStore(tmp_path / "monitor.json")
    events = [_feed_event("acc", "cash", "cash"), _feed_event("acc", "gov_share", "ofz", status="info"),
              _feed_event("acc", "rating", "RU1"), _feed_event("acc", "cash", "cash", status="confirmed"),
              _feed_event("other", "cash", "cash"), _feed_event("acc", "gov_share", "ofz2")]
    store._save(MonitorState(events=events))
    monitor_store.claim(events[-1].id)  # это предложение сейчас отправляется — не трогаем
    try:
        assert store.drop_spent("acc") == 2
    finally:
        monitor_store.release(events[-1].id)
    left = {(e.account_id, e.kind, e.status) for e in store._load().events}
    assert left == {("acc", "rating", "new"), ("acc", "cash", "confirmed"), ("other", "cash", "new"), ("acc", "gov_share", "new")}
    assert store.drop_spent("acc") == 1


@pytest.mark.parametrize("outcome, cleared", [("ok", True), ("rejected", False)])
def test_sent_basket_clears_the_offer_to_invest_the_same_money(client, monkeypatch, outcome, cleared):  # noqa: F811
    from bond_agent.monitor_store import MonitorState, MonitorStore

    headers = _login(client)
    c = mobile_api.ctx(headers["Authorization"])
    c.store.assign_sandbox_account(c.user.user_id, "sb-qa")
    c.store.set_sandbox_account(c.user.user_id, "sb-qa")
    c = mobile_api.ctx(headers["Authorization"])
    account = c.settings.sandbox_account_id
    b = _basket(account=account, statuses=("pending", "pending"))
    b.profile_revision = None
    BasketStore(c.settings.basket_path).save(b)
    feed = MonitorStore(c.settings.monitor_path)
    feed._save(MonitorState(events=[_feed_event(account, "cash", "cash"), _feed_event(account, "rating", "RU1")]))

    async def submit(settings, order):
        if outcome == "rejected":
            raise TradeRejected("Отправка заявки", "Недостаточно средств")
        return {"orderId": "new"}

    monkeypatch.setattr(mobile_api, "submit_confirmed_order", submit)
    monkeypatch.setattr(mobile_api.DeclarationStore, "get", lambda self: None)
    response = client.post("/v1/basket/confirm", headers=headers, json={"request_id": b.request_id, "confirm": True})
    assert response.status_code == 200, response.text
    kinds = {e["kind"] for e in client.get("/v1/agent/feed", headers=headers).json()["events"]}
    assert ("cash" not in kinds) is cleared
    assert "rating" in kinds

import asyncio
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

import pytest

import mobile_api
from bond_agent.declaration import DeclarationStore
from bond_agent.monitor import Account, Holding
from bond_agent.monitor_store import EventAction, Finding, MonitorStore, utc_now
from bond_agent.rebalance import is_rebalance_request, prepare_rebalance, validate_rebalance
from bond_agent.rebalance_policy import BondSnapshot
from bond_agent.rebalance_sources import RebalanceInputs
from test_mobile_api import client, _login
from test_trade_intent_routes import make_agent


def setup(settings, monkeypatch):
    profile = DeclarationStore(settings.declaration_path)
    profile.save_draft({"max_issuer_share_pct": 10})
    profile.confirm()
    account = Account(settings.sandbox_account_id, Decimal(600), [
        Holding(uid="bond", name="Компания 001Р-01", instrument_id="BOND_TQCB", quantity=4, unit=Decimal(100)),
    ])
    calls = []

    async def read(s, account_id):
        assert account_id == settings.sandbox_account_id
        return account

    async def load(s, snapshot, declaration):
        account_id = snapshot.account_id
        calls.append("check")
        # Two checks recommend reducing the same position. A combined plan
        # must use the larger sale, never add them and exceed the holdings.
        findings = [Finding(kind=kind, subject="company", title="Лимит", text="Доля компании выше лимита",
                            actions=[EventAction(side="sell", name="Компания 001Р-01", instrument_id="BOND_TQCB",
                                                 quantity=qty, lots=qty, amount_rub=qty * 100)])
                    for kind, qty in [("issuer_limit", 3), ("rating", 2)]]
        MonitorStore(s.monitor_path).reconcile(account_id, findings, {"issuer_limit", "rating"})
        return RebalanceInputs(bonds=[BondSnapshot(instrument_id="BOND_TQCB", name="Компания 001Р-01", issuer="компания",
            rating="A", maturity=date.today() + timedelta(days=365), nominal=Decimal(100), accrued=Decimal(0),
            bid_pct=Decimal(100), ask_pct=Decimal(100), bid_lots=100, ask_lots=100,
            daily_volume_lots=Decimal(1000), quoted_at=datetime.now(timezone.utc), yield_pct=18)])

    async def no_orders(*args):
        pass

    monkeypatch.setattr("bond_agent.rebalance.read_account", read)
    monkeypatch.setattr("bond_agent.rebalance.load_rebalance_inputs", load)
    monkeypatch.setattr("bond_agent.rebalance.require_no_active_orders", no_orders)
    return account, calls


@pytest.mark.parametrize("text", ["Сделай ребалансировку моего портфеля по профилю. Покажи план сделок для подтверждения.",
                                  "Ребалансируй мой портфель", "Подготовь ребалансировку",
                                  "Сделай план ребалансировки, не отправляй заявки без подтверждения"])
def test_explicit_rebalance_request(text):
    assert is_rebalance_request(text)


@pytest.mark.parametrize("text", ["Что такое ребалансировка?", "Стоит ли делать ребалансировку?",
                                  "Не делай ребалансировку", "Отмени ребалансировку", "Сводка ребалансировки"])
def test_information_cancellation_and_status_are_not_new_plans(text):
    assert not is_rebalance_request(text)


def test_plan_groups_duplicate_sales_and_reuses_pending_identity(tmp_path, monkeypatch):
    agent = make_agent(tmp_path)
    _, checks = setup(agent.settings, monkeypatch)
    text, plan = asyncio.run(prepare_rebalance(agent.settings))
    assert "До подтверждения" in text
    assert [row["label"] for row in plan["event"]["facts"]] == ["Цель", "Резерв"]
    assert "профиля" in plan["event"]["facts"][0]["value"] and "расходы около" in plan["event"]["facts"][1]["value"]
    assert len(plan["event"]["actions"]) == 1
    assert plan["event"]["actions"][0]["quantity"] == 3
    store = MonitorStore(agent.settings.monitor_path)
    event = store.get(agent.settings.sandbox_account_id, plan["event"]["id"])
    assert len(event.source_event_ids) == 2
    assert all(store.get(event.account_id, i).status == "dismissed" for i in event.source_event_ids)
    _, again = asyncio.run(prepare_rebalance(agent.settings))
    assert again["event"]["id"] == event.id and len(checks) == 1


def test_explicit_request_rechecks_current_limit_with_fresh_execution_quotes(tmp_path, monkeypatch):
    agent = make_agent(tmp_path)
    _, checks = setup(agent.settings, monkeypatch)
    _, plan = asyncio.run(prepare_rebalance(agent.settings))
    assert plan["event"]["actions"][0]["quantity"] == 3
    assert len(checks) == 1
    assert "Лимит" in plan["event"]["actions"][0]["message"]
    assert MonitorStore(agent.settings.monitor_path).get(agent.settings.sandbox_account_id, plan["event"]["id"]) is not None


@pytest.mark.parametrize("bid_lots", [0, 3])
def test_ofz_limit_visible_in_chat_with_or_without_executable_lots(tmp_path, monkeypatch, bid_lots):
    settings = make_agent(tmp_path).settings
    declaration = DeclarationStore(settings.declaration_path)
    declaration.save_draft({"min_gov_share_pct": 20, "max_gov_share_pct": 50})
    declaration.confirm()
    b = BondSnapshot(instrument_id="SU26241_TQOB", name="ОФЗ 26241", issuer="офз", government=True, rating="AAA",
                     maturity=date.today() + timedelta(days=365), nominal=Decimal(1000), accrued=Decimal(0),
                     ask_pct=Decimal(100), bid_pct=Decimal(100), ask_lots=10, bid_lots=bid_lots,
                     daily_volume_lots=Decimal(100000), quoted_at=datetime.now(timezone.utc), yield_pct=15)
    account = Account(settings.sandbox_account_id, Decimal(10000), [
        Holding("ofz", b.name, b.instrument_id, 90, Decimal(1000)),
    ])

    async def read(*args):
        return account

    async def load(*args):
        return RebalanceInputs(bonds=[b])

    monkeypatch.setattr("bond_agent.rebalance.read_account", read)
    monkeypatch.setattr("bond_agent.rebalance.load_rebalance_inputs", load)
    text, card = asyncio.run(prepare_rebalance(settings))
    if bid_lots:
        action, = card["event"]["actions"]
        assert action["side"] == "sell" and action["quantity"] == bid_lots * b.lot
        text = card["event"]["text"]
    else:
        assert card is None
    assert "90,00%" in text and "50,00%" in text and "спрос" in text


@pytest.mark.parametrize("old_version", ["profile-band-v2", "profile-band-v3"])
def test_previous_profile_policy_plan_must_be_recalculated_before_confirmation(tmp_path, monkeypatch, old_version):
    settings = make_agent(tmp_path).settings
    account, checks = setup(settings, monkeypatch)
    _, plan = asyncio.run(prepare_rebalance(settings))
    store = MonitorStore(settings.monitor_path)
    old = store.get(account.account_id, plan["event"]["id"])
    old.subject = old_version
    store.save_event(old, "previous_policy")

    with pytest.raises(ValueError, match="Правила расчёта обновились"):
        asyncio.run(validate_rebalance(settings, old))
    _, fresh = asyncio.run(prepare_rebalance(settings))
    assert len(checks) == 2
    assert store.get(account.account_id, old.id).status == "dismissed"
    assert fresh["event"]["id"] != old.id
    asyncio.run(validate_rebalance(settings, store.get(account.account_id, fresh["event"]["id"])))


def test_concurrent_chat_requests_share_one_executable_plan(tmp_path, monkeypatch):
    from bond_agent import rebalance
    agent = make_agent(tmp_path)
    _, checks = setup(agent.settings, monkeypatch)
    original = rebalance.load_rebalance_inputs
    async def slow(*args):
        await asyncio.sleep(0.01)
        return await original(*args)
    monkeypatch.setattr(rebalance, "load_rebalance_inputs", slow)
    async def both():
        return await asyncio.gather(prepare_rebalance(agent.settings), prepare_rebalance(agent.settings))
    first, second = asyncio.run(both())
    assert first[1]["event"]["id"] == second[1]["event"]["id"] and len(checks) == 1


@pytest.mark.parametrize("change", ["quantity", "cash", "profile", "mode", "expired", "quotes_expired", "missing_limit"])
def test_stale_plan_cannot_be_confirmed(tmp_path, monkeypatch, change):
    agent = make_agent(tmp_path)
    account, _ = setup(agent.settings, monkeypatch)
    _, plan = asyncio.run(prepare_rebalance(agent.settings))
    event = MonitorStore(agent.settings.monitor_path).get(account.account_id, plan["event"]["id"])
    settings = agent.settings
    if change == "quantity": account.holdings[0].quantity = 3
    if change == "cash": account.cash += 1
    if change == "profile": DeclarationStore(settings.declaration_path).save_draft({"max_issuer_share_pct": 5})
    if change == "mode": event.environment = "production"
    if change == "expired": event.created_at = utc_now() - timedelta(minutes=6)
    if change == "quotes_expired": event.execution_expires_at = utc_now() - timedelta(seconds=1)
    if change == "missing_limit": event.actions[0].limit_price_pct = None
    with pytest.raises(ValueError):
        asyncio.run(validate_rebalance(settings, event))


def test_chat_confirmation_summary_and_history_use_same_plan(client, monkeypatch, tmp_path):
    headers = _login(client)
    ctx = mobile_api.ctx(headers["Authorization"])
    ctx.store.assign_sandbox_account(ctx.user.user_id, "qa-rebalance")
    ctx.store.set_sandbox_account(ctx.user.user_id, "qa-rebalance")
    settings = mobile_api.ctx(headers["Authorization"]).settings
    account, _ = setup(settings, monkeypatch)
    monkeypatch.setattr(mobile_api, "BondAgent", lambda s: make_agent(tmp_path, s))
    sent = []

    async def submit(s, order):
        assert order.order_type == "ORDER_TYPE_LIMIT" and order.price == Decimal(100)
        sent.append(order)
        account.holdings[0].quantity -= order.quantity
        account.cash += order.quantity * 100
        return {"orderId": "qa-order", "executionReportStatus": "EXECUTION_REPORT_STATUS_FILL"}

    monkeypatch.setattr(mobile_api, "submit_confirmed_order", submit)
    result = client.post("/v1/chat", headers=headers, json={"messages": [{"role": "user", "content": "Сделай ребалансировку моего портфеля"}]})
    assert result.status_code == 200, result.text
    plan = result.json()["rebalance"]
    event_id = plan["event"]["id"]
    assert not sent and plan["account_id"] == "qa-rebalance"
    endpoint = f"/v1/agent/events/{event_id}/confirm"
    assert client.post(endpoint, headers=headers, json={"confirm": False}).status_code == 400
    result = client.post(endpoint, headers=headers, json={"confirm": True})
    assert result.status_code == 200, result.text
    event = result.json()["event"]
    assert event["status"] == "confirmed" and len(sent) == 1
    assert event["text"].startswith("Отправили 1 заявку на продажу.")
    assert "были 600,00\u00a0₽, стали 900,00\u00a0₽" in event["text"]
    assert client.post(endpoint, headers=headers, json={"confirm": True}).status_code == 409
    assert len(sent) == 1
    saved = client.get("/v1/chat/history", headers=headers).json()["messages"][-1]["rebalance"]
    assert saved["event"]["status"] == "confirmed" and saved["event"]["text"] == event["text"]
    ctx.store.assign_sandbox_account(ctx.user.user_id, "other-account")
    ctx.store.set_sandbox_account(ctx.user.user_id, "other-account")
    assert client.post(endpoint, headers=headers, json={"confirm": True}).status_code == 404

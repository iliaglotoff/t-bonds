import asyncio
import json
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

import pytest

import mobile_api
from bond_agent import portfolio_commands as commands
from bond_agent.declaration import DeclarationStore
from bond_agent.monitor import Account, Holding
from bond_agent.monitor_store import Finding, MonitorStore
from bond_agent.rebalance_sources import RebalanceInputs
from test_mobile_api import _login, client
from test_rebalance_policy import bond


def issue(uid="uid-ofz", name="ОФЗ 26241", **kwargs):
    return Holding(uid, name, f"{uid}_TQOB", 3, Decimal(1000), **kwargs)


def message(text):
    return {"messages": [{"role": "user", "content": text}]}


@pytest.mark.parametrize("stream", [False, True])
def test_three_reports_use_selected_account_and_preserve_pending_drafts(client, monkeypatch, stream):
    headers = _login(client)
    c = mobile_api.ctx(headers["Authorization"])
    account_id = "personal-sandbox"
    c.store.assign_sandbox_account(c.user.user_id, account_id)
    c.store.set_sandbox_account(c.user.user_id, account_id)
    c = mobile_api.ctx(headers["Authorization"])
    declaration = DeclarationStore(c.settings.declaration_path)
    declaration.save_draft({"min_gov_share_pct": 0, "max_gov_share_pct": 80})
    declaration.confirm()
    store = MonitorStore(c.settings.monitor_path)
    store.reconcile(account_id, [Finding(kind="issuer_limit", subject="keep", title="Лимит", text="До команды")], {"issuer_limit"})
    before = store.open_events(account_id)
    assert before
    reads = []
    today = date(2026, 12, 3)

    async def account(settings, selected):
        assert settings.is_sandbox and settings.sandbox_account_id == selected == account_id
        reads.append(selected)
        return Account(selected, Decimal(97000), [issue()])

    async def schedule(settings, service, method, payload):
        assert (service, method, payload["instrumentId"]) == ("InstrumentsService", "GetBondCoupons", "uid-ofz")
        return {"events": [{"couponDate": "2026-12-10T00:00:00Z", "payOneBond": {"units": "25", "currency": "rub"}}]}

    async def market(settings, snapshot, profile):
        assert snapshot.account_id == account_id and profile.confirmed
        now = datetime.now(timezone.utc)
        return RebalanceInputs(bonds=[bond(1, quoted_at=now, maturity=now.date() + timedelta(days=365))])

    def forbidden(*args, **kwargs):
        pytest.fail("A portfolio report entered the conversational agent or accessed an executable artifact")

    monkeypatch.setattr(commands, "read_account", account)
    monkeypatch.setattr(commands, "read", schedule)
    monkeypatch.setattr(commands, "load_rebalance_inputs", market)
    monkeypatch.setattr(commands, "market_today", lambda: today)
    for name in ("BondAgent", "_orders", "_baskets", "submit_confirmed_order"):
        monkeypatch.setattr(mobile_api, name, forbidden)

    for command, expected in [("/portfolio_review", "3,00%"), ("/payout_calendar", "75,00 RUB"), ("/rebalance_check", "Покупка")]:
        path = "/v1/chat/stream" if stream else "/v1/chat"
        response = client.post(path, headers=headers, json=message(command))
        assert response.status_code == 200
        if stream:
            frames = [json.loads(line[6:]) for line in response.text.splitlines() if line.startswith("data: ")]
            assert any(f.get("text") == commands.COMMANDS[command] for f in frames)
            assert frames[-1]["type"] == "done"
            reply = frames[-1]["result"]
        else:
            reply = response.json()
        assert not reply["failed"] and expected in reply["reply"]
        if command == "/rebalance_check":
            assert "лот." in reply["reply"] and "Расходы около" in reply["reply"]
            assert "Издержки: комиссия" not in reply["reply"]
        assert all(reply.get(key) is None for key in ("order", "basket", "rebalance", "instruction"))
        assert store.open_events(account_id) == before
    assert len(reads) == 3
    history = client.get("/v1/chat/history", headers=headers).json()["messages"]
    assert len(history) == 6 and not any(m.get("rebalance") for m in history)


def test_menu_unknown_command_and_missing_account_do_not_read_broker(client, monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("Unexpected account or agent call")

    monkeypatch.setattr(commands, "read_account", forbidden)
    monkeypatch.setattr(mobile_api, "BondAgent", forbidden)
    headers = _login(client)
    for value in ("/", "/buy", "/rebalance_check купи всё"):
        reply = client.post("/v1/chat", headers=headers, json=message(value)).json()
        assert not reply["failed"] and all(cmd in reply["reply"] for cmd in commands.COMMANDS)
    assert "выберите счёт" in client.post("/v1/chat", headers=headers, json=message("/portfolio_review")).json()["reply"]


def test_check_requires_confirmed_profile_and_rejects_foreign_account(client, monkeypatch):
    headers = _login(client)
    c = mobile_api.ctx(headers["Authorization"])
    c.store.assign_sandbox_account(c.user.user_id, "personal")
    c.store.set_sandbox_account(c.user.user_id, "personal")
    monkeypatch.setattr(commands, "read_account", lambda *args: pytest.fail("Unexpected account read"))
    assert "подтвердите инвестиционный профиль" in client.post("/v1/chat", headers=headers, json=message("/rebalance_check")).json()["reply"]
    monkeypatch.setattr(type(c.store), "list_sandbox_accounts", lambda *_: [])
    result = client.post("/v1/chat", headers=headers, json=message("/portfolio_review")).json()
    assert result["failed"] and "нет доступа" in result["reply"] and result.get("order") is None


def test_calendar_handles_boundaries_currencies_duplicates_and_partial_outage(monkeypatch):
    start = date(2026, 12, 3)
    end = start + timedelta(days=89)
    def event(day, amount):
        return {"couponDate": f"{day}T00:00:00Z", "payOneBond": amount}

    async def read(settings, service, method, payload):
        assert payload["from"].startswith(str(start)) and payload["to"].startswith(str(end))
        if payload["instrumentId"] == "missing":
            raise TimeoutError
        coupon = event(end, {"units": "2", "nano": 500000000, "currency": "usd"})
        return {"events": [coupon, coupon, event(start, {}), event(end + timedelta(days=1), {})]}

    monkeypatch.setattr(commands, "read", read)
    result = asyncio.run(commands.payout_calendar(None, Account("s", Decimal(0), [issue(), issue("missing", "Другой выпуск")]), start))
    assert result.index("сумма пока неизвестна") < result.index("7,50 USD")
    assert result.count("7,50 USD") == 1 and "Другой выпуск" in result
    assert (end + timedelta(days=1)).strftime("%d.%m.%Y") not in result


def test_mixed_currency_review_does_not_sum_nominals_as_rubles():
    result = commands.portfolio_review(Account("s", Decimal(100), [issue(nominal_currency="usd")]), None)
    assert "3 шт." in result and "курсы валют" in result and "3 100" not in result

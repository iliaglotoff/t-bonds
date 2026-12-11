"""Пуш о предложении со сделками по боевому счёту: кому, когда и что открывается по нажатию."""
import time

import pytest

from bond_agent import proposal_push
from bond_agent.alerts import AlertStore
from bond_agent.api_v1 import MonitoringSettings
from bond_agent.auth import AuthStore
from bond_agent.config import PRODUCTION_MCP_URL, Settings
from bond_agent.monitor_store import EventAction, MonitorEvent, MonitorStore
from bond_agent.monitoring_preferences import MonitoringPreferencesStore

ACCOUNT = "prod-one"


def _proposal(subject: str = "вис финанс", status: str = "new", actions: bool = True) -> MonitorEvent:
    legs = [EventAction(side="sell", name="ВИС ФИНАНС БО-П13", instrument_id="RU000A_TQCB", quantity=1, amount_rub=964, lots=1)]
    return MonitorEvent(kind="issuer_limit", title="ВИС ФИНАНС — 19,3% счёта", text="Доля выше лимита.", status=status,
                        actions=legs if actions else [], account_id=ACCOUNT, subject=subject)


def _owner(tmp_path, *, subscribed: bool = True, device: bool = True):
    auth = AuthStore(tmp_path / "auth.db")
    user = auth.register("investor", "Example-pass-123")
    session = auth.authenticate("investor", "Example-pass-123")
    auth.assign_production_account(user.user_id, ACCOUNT)
    alerts = AlertStore(auth)
    if device:
        alerts.devices(user.user_id, session.token, "test-installation", "ab" * 32, "production")
    settings = MonitoringSettings(enabled=True, push_enabled=True)
    settings.schedule.quiet_hours_enabled = False
    if subscribed:
        MonitoringPreferencesStore(auth, user.user_id, "production", ACCOUNT).save(settings.model_dump(), 0, True)
    return auth, alerts, user


def _worker_env(monkeypatch) -> None:
    """Окружение воркера доставки: он читает владельца из настроек сервера."""
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-test-secret")
    monkeypatch.setenv("T_INVEST_TOKEN", "t-test-secret")
    monkeypatch.setenv("PRODUCTION_OWNER_USERNAME", "investor")


def _outbox(auth) -> list[str]:
    with auth._connect() as db:
        return [row["status"] for row in db.execute("SELECT status FROM alert_outbox ORDER BY due_at,id").fetchall()]


def test_one_push_per_new_proposal_only_for_the_subscribed_owner(tmp_path):
    auth, alerts, user = _owner(tmp_path)
    now = time.time()
    first = _proposal()
    assert proposal_push.sync(alerts, user.user_id, ACCOUNT, "someone_else", [first], now) == 0     # не владелец
    assert proposal_push.sync(alerts, user.user_id, "foreign-account", "investor", [first], now) == 0  # чужой счёт
    assert _outbox(auth) == []

    assert proposal_push.sync(alerts, user.user_id, ACCOUNT, "Investor", [first], now) == 1
    assert proposal_push.sync(alerts, user.user_id, ACCOUNT, "investor", [first], now + 900) == 0    # то же предложение
    assert _outbox(auth) == ["pending"]

    # Сведения без сделок и предложения, по которым клиент уже действовал, пуша не дают.
    quiet = [_proposal("другое", status="info", actions=False), _proposal("третье", status="partial")]
    assert proposal_push.sync(alerts, user.user_id, ACCOUNT, "investor", [first, *quiet], now + 1000) == 0
    assert _outbox(auth) == ["pending"]
    # Носитель пуша в ленту не попадает: клиент видит само предложение.
    assert alerts.feed(user.user_id, ACCOUNT, "production")[0] == []


def test_no_push_without_subscription_or_when_the_owner_already_looked(tmp_path):
    auth, alerts, user = _owner(tmp_path, subscribed=False)
    now = time.time()
    assert proposal_push.sync(alerts, user.user_id, ACCOUNT, "investor", [_proposal()], now) == 0
    assert _outbox(auth) == []

    auth, alerts, user = _owner(tmp_path / "second")
    seen = _proposal()
    # Владелец сам запросил сверку и видит предложение: пуша о нём нет и при следующем фоновом проходе.
    assert proposal_push.sync(alerts, user.user_id, ACCOUNT, "investor", [seen], now, notify=False) == 0
    assert proposal_push.sync(alerts, user.user_id, ACCOUNT, "investor", [seen], now + 900) == 0
    assert _outbox(auth) == []


def test_a_rebuilt_proposal_does_not_push_again_within_a_day(tmp_path):
    auth, alerts, user = _owner(tmp_path)
    now = time.time()
    assert proposal_push.sync(alerts, user.user_id, ACCOUNT, "investor", [_proposal()], now) == 1
    assert proposal_push.sync(alerts, user.user_id, ACCOUNT, "investor", [], now + 900) == 0          # условие исчезло
    rebuilt = _proposal()                                                                             # и появилось снова
    assert proposal_push.sync(alerts, user.user_id, ACCOUNT, "investor", [rebuilt], now + 1800) == 0
    assert proposal_push.sync(alerts, user.user_id, ACCOUNT, "investor", [], now + 2700) == 0
    assert proposal_push.sync(alerts, user.user_id, ACCOUNT, "investor", [_proposal()], now + 90_000) == 1
    other = _proposal("пгк")                                                                          # другой предмет — свой пуш
    assert proposal_push.sync(alerts, user.user_id, ACCOUNT, "investor", [other], now + 90_100) == 1


def test_delivery_rechecks_the_owner_the_subscription_and_the_proposal(tmp_path, monkeypatch):
    _worker_env(monkeypatch)
    auth, alerts, user = _owner(tmp_path)
    now = time.time()
    event = _proposal()
    assert proposal_push.sync(alerts, user.user_id, ACCOUNT, "investor", [event], now) == 1
    row = alerts.next_delivery(now + 1)
    assert row and row["kind"] == "trade_proposal" and row["account_id"] == ACCOUNT
    alerts.finish_delivery(row, "accepted", now + 2)
    assert _outbox(auth) == ["accepted"]

    # Предложение подтверждено или отклонено раньше, чем ушёл отложенный пуш: он не отправляется.
    second = _proposal("пгк")
    assert proposal_push.sync(alerts, user.user_id, ACCOUNT, "investor", [event, second], now + 10) == 1
    assert proposal_push.sync(alerts, user.user_id, ACCOUNT, "investor", [event], now + 20) == 0
    assert alerts.next_delivery(now + 30) is None
    assert sorted(_outbox(auth)) == ["accepted", "skipped"]

    # Пуши выключены после постановки в очередь.
    third = _proposal("сегежа")
    assert proposal_push.sync(alerts, user.user_id, ACCOUNT, "investor", [event, third], now + 40) == 1
    store = MonitoringPreferencesStore(auth, user.user_id, "production", ACCOUNT)
    off = MonitoringSettings.model_validate(store.read().settings)
    off.push_enabled = False
    store.save(off.model_dump(), store.read().revision, None)
    assert alerts.next_delivery(now + 50) is None
    assert sorted(_outbox(auth)) == ["accepted", "skipped", "skipped"]


def test_delivery_is_skipped_when_the_user_is_not_the_configured_owner(tmp_path, monkeypatch):
    _worker_env(monkeypatch)
    auth, alerts, user = _owner(tmp_path)
    now = time.time()
    assert proposal_push.sync(alerts, user.user_id, ACCOUNT, "investor", [_proposal()], now) == 1
    monkeypatch.setenv("PRODUCTION_OWNER_USERNAME", "another")
    assert alerts.next_delivery(now + 1) is None
    assert _outbox(auth) == ["skipped"]


def test_push_text_names_no_papers_or_amounts():
    assert not any(ch.isdigit() for ch in proposal_push.TITLE + proposal_push.BODY)
    assert "ВИС" not in proposal_push.BODY


def test_tap_opens_the_proposal_only_for_the_owner_on_the_originating_account(tmp_path):
    import mobile_api
    from fastapi.testclient import TestClient
    from unittest.mock import patch

    auth, alerts, owner = _owner(tmp_path)
    other = auth.register("another", "Example-pass-456")
    settings = Settings(_env_file=None, t_invest_token="test", openrouter_api_key="test", production_t_invest_token="test",
                        allow_production_mcp=True, production_owner_username="investor", t_invest_mcp_url=PRODUCTION_MCP_URL,
                        sandbox_account_id=ACCOUNT, monitor_path=tmp_path / "monitor.json")
    store = MonitorStore(settings.monitor_path)
    event = _proposal()
    store._save(store._load().model_copy(update={"events": [event]}))
    now = time.time()
    assert proposal_push.sync(alerts, owner.user_id, ACCOUNT, "investor", [event], now) == 1
    with auth._connect() as db:
        carrier = db.execute("SELECT id FROM alert_events WHERE kind='trade_proposal'").fetchone()["id"]

    def get(user, active: Settings):
        mobile_api.app.dependency_overrides[mobile_api.ctx] = lambda: mobile_api.Ctx(user, active, auth)
        return TestClient(mobile_api.app).get("/v1/agent/alerts/" + carrier)

    with patch.object(mobile_api, "base_settings", return_value=settings):
        try:
            opened = get(owner, settings)
            assert opened.status_code == 200
            body = opened.json()["event"]
            # Клиент получает само предложение: его номер, сделки и статус «ждёт решения».
            assert body["id"] == event.id and body["status"] == "new"
            assert [a["side"] for a in body["actions"]] == ["sell"]
            assert "lots" not in body["actions"][0] and "order_id" not in body["actions"][0]

            assert get(other, settings).status_code in (403, 404)                                     # чужой пользователь
            assert get(owner, settings.model_copy(update={"sandbox_account_id": "prod-two"})).status_code == 404  # другой счёт
            sandbox = Settings(_env_file=None, t_invest_token="test", openrouter_api_key="test",
                               sandbox_account_id=ACCOUNT, monitor_path=settings.monitor_path)
            assert get(owner, sandbox).status_code == 404                                              # владелец в песочнице

            # Владелец отклонил предложение: пуш больше ничего не открывает.
            event.status = "dismissed"
            store.save_event(event)
            assert get(owner, settings).status_code == 404
            assert proposal_push.sync(alerts, owner.user_id, ACCOUNT, "investor", [], now + 60) == 0
            assert proposal_push.source_event(alerts, owner.user_id, carrier, ACCOUNT, "investor") is None
        finally:
            mobile_api.app.dependency_overrides.pop(mobile_api.ctx, None)


@pytest.mark.parametrize("value", ["production:not-json", "production:[1,2,3]", "production:[\"a\",\"b\"]", ""])
def test_unreadable_subject_is_ignored(value):
    assert proposal_push.parse(value) is None

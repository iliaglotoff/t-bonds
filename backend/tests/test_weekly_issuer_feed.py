from datetime import datetime, timedelta, timezone
from decimal import Decimal
import time

from bond_agent.alerts import AlertStore
from bond_agent.api_v1 import MonitoringSettings
from bond_agent.auth import AuthStore
from bond_agent.monitor import Holding
from bond_agent.monitoring_preferences import MonitoringPreferencesStore
from bond_agent.weekly.delivery import project
from bond_agent.weekly.signals import last_closed_friday


def test_held_issues_per_account_single_subscribed_push_per_owner(tmp_path):
    auth = AuthStore(tmp_path / "auth.db")
    uid = auth.register("investor", "Example-pass-123").user_id
    session = auth.authenticate("investor", "Example-pass-123")
    alerts = AlertStore(auth)
    auth.assign_sandbox_account(uid, "sandbox-one")
    auth.assign_production_account(uid, "prod-one")
    now = time.time()
    alerts.devices(uid, session.token, "test-installation", "ab" * 32, "production")
    settings = MonitoringSettings(enabled=True, push_enabled=True)
    settings.schedule.quiet_hours_enabled = False
    for mode, account in [("sandbox", "sandbox-one"), ("production", "prod-one")]:
        MonitoringPreferencesStore(auth, uid, mode, account).save(settings.model_dump(), 0, True)
    held = Holding("uid", "Мой выпуск", "TICKER_TQCB", 1, Decimal("100"), isin="held")
    state = {"directory": {"inn": {"name": "Эмитент", "securities": ["held", "other"]}},
             "watch": {"inn": {"notify": True, "rule": True, "model": False, "spread": 1200, "isin": "other", "high": True, "growing": False}}}
    # Use midday Moscow to keep seven-day increments on an identical weekday.
    now = datetime.now(timezone.utc).replace(hour=12, minute=0, second=0, microsecond=0).timestamp()
    for delta in [0, 7, 28]:
        stamp = now + timedelta(days=delta).total_seconds()
        state["date"] = str(last_closed_friday(datetime.fromtimestamp(stamp, timezone.utc).date()))
        assert project(alerts, uid, "prod-one", "production", "someone_else", [held], state, stamp) == 0
        assert project(alerts, uid, "sandbox-one", "sandbox", "investor", [], state, stamp) == 0
        for mode, account in [("sandbox", "sandbox-one"), ("production", "prod-one")]:
            assert project(alerts, uid, account, mode, "investor", [held], state, stamp) == 1
            assert project(alerts, uid, account, mode, "investor", [held], state, stamp) == 0
            event = alerts.feed(uid, account, mode)[0][0]
            assert event["kind"] == "issuer_weekly_risk" and event["actions"] == []
            assert event["title"] == "Эмитент — риск снижения рейтинга"
            facts = {f["label"]: f["value"] for f in event["facts"]}
            assert facts["Спред к ОФЗ"] == "1 200 б.п." and facts["Горизонт риска"] == "30–60 дней"
            assert facts["Основание"] == "высокий спред к ОФЗ" and facts["Источник сигнала"] == "правило изменения спреда"
            # Дата словами, кода выпуска в строках нет; выпуск измерения не на счёте клиента — строку не показываем.
            assert len(facts["Дата наблюдения"]) == 10 and facts["Дата наблюдения"][2] == "."
            assert "Измерено по выпуску" not in facts and not any("other" in v for v in facts.values())
            assert [i["name"] for i in event["instruments"]] == ["Мой выпуск"]
            assert alerts.event(uid, event["id"], mode, account) == event
            assert alerts.event(uid, event["id"], "production", "wrong") is None
            assert alerts.weekly_detail(uid, event["id"], "investor") == event
            assert alerts.weekly_detail("wrong-user", event["id"], "investor") is None
            if mode == "production":
                assert alerts.weekly_detail(uid, event["id"], "wrong-owner") is None
        with auth._connect() as db:
            total = db.execute("SELECT COUNT(*) AS n FROM alert_outbox").fetchone()["n"]
            assert total == (2 if delta == 28 else 1)


def test_deep_link_is_read_only_when_broker_account_changes(tmp_path):
    import mobile_api
    from fastapi.testclient import TestClient
    from bond_agent.config import Settings
    from bond_agent.monitor_store import Finding

    auth = AuthStore(tmp_path / "auth.sqlite")
    owner = auth.register("investor", "Example-pass-123")
    other = auth.register("another", "Example-pass-456")
    auth.assign_production_account(owner.user_id, "prod-one")
    settings = Settings(_env_file=None, t_invest_token="test", openrouter_api_key="test",
                        production_t_invest_token="test", allow_production_mcp=True,
                        production_owner_username="investor")
    alerts = AlertStore(auth)
    with auth._connect() as db:
        event = alerts._insert(db, owner.user_id, "prod-one", Finding("issuer_weekly_risk",
                               "production:123:2026-11-27", "Кредитный риск", "Тест"), time.time(), None)
    from unittest.mock import patch
    with patch.object(mobile_api, "base_settings", return_value=settings):
        try:
            mobile_api.app.dependency_overrides[mobile_api.ctx] = lambda: mobile_api.Ctx(owner, settings, auth)
            client = TestClient(mobile_api.app)
            assert client.get("/v1/agent/alerts/" + event).json()["event"]["actions"] == []
            mobile_api.app.dependency_overrides[mobile_api.ctx] = lambda: mobile_api.Ctx(other, settings, auth)
            assert client.get("/v1/agent/alerts/" + event).status_code == 404
        finally:
            mobile_api.app.dependency_overrides.pop(mobile_api.ctx, None)

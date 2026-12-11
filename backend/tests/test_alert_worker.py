import asyncio
import json
import os
import time
from uuid import uuid4

import httpx
import pytest

import mobile_api
from bond_agent.alerts import AlertStore, notification_time
from bond_agent.alert_worker import check_account
from bond_agent.api_v1 import MonitoringSettings
from bond_agent.auth import AuthStore
from bond_agent.migrate_database import migrate
from bond_agent.monitor import Account, Holding
from bond_agent.monitoring_preferences import MonitoringPreferencesStore
from test_mobile_api import client, _login


INSTALLATION = "11111111-1111-4111-8111-111111111111"
DEVICE_TOKEN = "ab" * 32
PATH = "/v1/accounts/account-one/monitoring-settings?environment=sandbox"


def setup_account(auth, user_id):
    auth.assign_sandbox_account(user_id, "account-one")
    auth.set_sandbox_account(user_id, "account-one")


@pytest.fixture(params=["sqlite", "postgres"])
def configured_client(request, client, monkeypatch):
    if request.param == "sqlite":
        yield client
        return
    dsn = os.getenv("TEST_ALERT_POSTGRES_DSN")
    if not dsn:
        pytest.skip("Set TEST_ALERT_POSTGRES_DSN to exercise PostgreSQL")
    import psycopg
    from psycopg.conninfo import make_conninfo
    schema = "alert_test_" + uuid4().hex
    with psycopg.connect(dsn, autocommit=True) as db:
        db.execute(f"CREATE SCHEMA {schema}")
        isolated = make_conninfo(dsn, options=f"-csearch_path={schema}")
        monkeypatch.setenv("DATABASE_URL", isolated)
        mobile_api.base_settings.cache_clear()
        try:
            yield client
        finally:
            mobile_api._postgres_auth.cache_clear()
            mobile_api.base_settings.cache_clear()
            db.execute(f"DROP SCHEMA {schema} CASCADE")


def test_sandbox_draft_needs_consent_then_worker_populates_feed(configured_client, monkeypatch, tmp_path):
    from datetime import date
    from decimal import Decimal
    from bond_agent.declaration import DeclarationStore

    client = configured_client
    headers = _login(client)
    ctx = mobile_api.ctx(headers["Authorization"])
    setup_account(ctx.store, ctx.user.user_id)
    alerts = AlertStore(ctx.store)
    now = time.time()
    alerts.heartbeat(False, now)
    assert client.put(PATH, headers=headers, json={
        "revision": 0, "settings": {"enabled": True},
    }).json()["activation_status"] == "draft"
    assert alerts.due_checks(now) == []
    response = client.put(PATH, headers=headers, json={
        "revision": 1, "settings": {"enabled": True}, "start_monitoring": True,
    })
    assert response.status_code == 200, response.text
    assert response.json()["background_active"]
    profile = DeclarationStore(ctx.settings.declaration_path)
    profile.save_draft({"min_rating": "AA-"})
    profile.confirm()

    class Source:
        async def account(self):
            return Account(account_id="account-one", cash=Decimal(100), holdings=[
                Holding(uid="bond-one", instrument_id="ISIN_TQCB", name="Тестовый эмитент", quantity=2,
                        unit=Decimal(1000), maturity=date(2030, 1, 1)),
            ])

        async def offers(self, holdings, today):
            return {}, True

        async def ratings(self, holdings):
            return {"bond-one": {"rating": "A", "agency": "АКРА"}}, True

        async def aclose(self):
            pass

    from datetime import datetime, timezone
    stamp = datetime.now(timezone.utc).isoformat()
    radar = tmp_path / "radar.json"
    radar.write_text(json.dumps({
        "created_at": stamp, "sources": [{"available": True}], "entries": [{
            "tickers": ["ISIN"], "article": {"id": "public-article", "title": "Погашение облигаций",
                "published_at": stamp, "source": "Финмаркет", "url": "https://www.finmarket.ru/news/12"},
        }],
    }))
    monkeypatch.setenv("NEWS_RADAR_PATH", str(radar))
    token = headers["Authorization"].removeprefix("Bearer ")
    ctx.store.logout(token)
    assert client.get("/v1/agent/feed", headers=headers).status_code == 401
    check, = alerts.due_checks(time.time())
    assert alerts.due_checks(time.time()) == []
    asyncio.run(check_account(alerts, ctx.settings, check, sources=Source()))
    session = ctx.store.authenticate("demo_user", "Demo-pass-123")
    headers = {"Authorization": f"Bearer {session.token}"}
    response = client.get("/v1/agent/feed", headers=headers)
    assert response.status_code == 200, response.text
    rating = next(event for event in response.json()["events"] if event["kind"] == "rating")
    news, = [e for e in response.json()["events"] if e["kind"] == "issuer_news"]
    assert "finmarket.ru/news/12" in news["text"] and news["actions"] == []
    assert rating["actions"] == [] and rating["status"] == "info"
    assert "AA-" in rating["text"]
    with ctx.store._connect() as db:
        saved = db.execute("SELECT kind,payload FROM alert_events WHERE id=?", (rating["id"],)).fetchone()
    from bond_agent import push_text
    assert push_text.alert(saved["kind"], saved["payload"]) == (
        "Тестовый эмитент", "Рейтинг A ниже минимума AA- из вашего профиля. Решите, держать бумагу или продать.")
    assert alerts.due_checks(time.time()) == []
    assert client.post(f"/v1/agent/events/{rating['id']}/dismiss", headers=headers).status_code == 200
    assert rating["id"] not in {e["id"] for e in client.get("/v1/agent/feed", headers=headers).json()["events"]}


def test_sandbox_feed_and_signed_apns_delivery(configured_client, tmp_path):
    import jwt
    from cryptography.hazmat.primitives.asymmetric.ec import SECP256R1, generate_private_key
    from cryptography.hazmat.primitives.serialization import Encoding, NoEncryption, PrivateFormat
    from bond_agent.apns import APNs

    client = configured_client
    headers = _login(client)
    ctx = mobile_api.ctx(headers["Authorization"])
    setup_account(ctx.store, ctx.user.user_id)
    alerts = AlertStore(ctx.store)
    alerts.heartbeat(True, time.time())
    payload = {"installation_id": INSTALLATION, "token": DEVICE_TOKEN, "environment": "production"}
    assert client.put("/v1/push/device", json=payload).status_code == 401
    assert client.put("/v1/push/device", json=payload, headers=headers).status_code == 200
    url = "/v1/accounts/account-one/test-alert"
    response = client.post(url, headers=headers, json={"installation_id": INSTALLATION})
    assert response.status_code == 200, response.text
    scheduled = response.json()
    assert client.post(url, headers=headers, json={"installation_id": INSTALLATION}).status_code == 409
    feed = client.get("/v1/agent/feed", headers=headers).json()["events"]
    assert feed[0]["id"] == scheduled["event_id"] and feed[0]["kind"] == "monitor_test"
    assert feed[0]["actions"] == []
    detail = "/v1/agent/alerts/" + scheduled["event_id"]
    assert client.get(detail, headers=headers).json()["event"] == feed[0]
    assert alerts.next_delivery(scheduled["deliver_after"] - 1) is None
    row = alerts.next_delivery(scheduled["deliver_after"])
    assert row is not None
    assert json.loads(row["payload"])["id"] == scheduled["event_id"]
    assert alerts.next_delivery(scheduled["deliver_after"]) is None
    key = generate_private_key(SECP256R1())
    key_path = tmp_path / "synthetic-key.p8"
    key_path.write_bytes(key.private_bytes(Encoding.PEM, PrivateFormat.PKCS8, NoEncryption()))
    settings = ctx.settings.model_copy(update={"apns_key_id": "test-key", "apns_team_id": "test-team", "apns_key_path": key_path})
    requests = []

    def mock_apns(request):
        requests.append(request)
        assert request.url.host == "api.push.apple.com" and request.url.path.endswith("/" + DEVICE_TOKEN)
        assert request.headers["apns-push-type"] == "alert"
        assert request.headers["apns-topic"] == "com.tbonds.app"
        assert request.headers["apns-collapse-id"] == scheduled["event_id"]
        token = request.headers["authorization"].split()[1]
        assert jwt.decode(token, key.public_key(), algorithms=["ES256"])["iss"] == "test-team"
        body = json.loads(request.content)
        assert body["event_id"] == scheduled["event_id"] and "account-one" not in request.content.decode()
        assert body["aps"]["alert"] == {"title": "Тестовое уведомление T-Bonds", "body": "Откройте ленту событий."}
        return httpx.Response(200)

    async def send():
        async with httpx.AsyncClient(http2=True, transport=httpx.MockTransport(mock_apns)) as conn:
            return await APNs(settings, conn).send(row)

    status, retry = asyncio.run(send())
    assert status == "accepted" and retry is None and len(requests) == 1
    alerts.finish_delivery(row, status, scheduled["deliver_after"])
    assert alerts.next_delivery(scheduled["deliver_after"] + 300) is None


def test_sqlite_migration_preserves_user_session_account_and_settings(configured_client, tmp_path):
    if not mobile_api.base_settings().auth_dsn:
        pytest.skip("Migration is exercised against real PostgreSQL")
    path = tmp_path / "source.sqlite3"
    source = AuthStore(path)
    user = source.register("demo_user", "Demo-pass-123")
    session = source.authenticate(user.username, "Demo-pass-123")
    setup_account(source, user.user_id)
    source.assign_production_account(user.user_id, "production-one")
    source.set_production_account(user.user_id, "production-one")
    source.write_state(user.user_id, {"opaque": {"nested": [1, True]}}, 0)
    MonitoringPreferencesStore(source, user.user_id, "sandbox", "account-one").save(
        MonitoringSettings(enabled=True).model_dump(), 0)
    dsn = mobile_api.base_settings().auth_dsn
    with source._connect() as db:
        db.execute("INSERT INTO weekly_push_clock VALUES (?,?,?)", (user.user_id, "issuer-test", 123456789))
    counts = migrate(path, dsn)
    assert counts == {"users": 1, "user_sessions": 1, "user_preferences": 1, "user_sandbox_accounts": 1,
                      "sandbox_provisioning": 1, "user_production_accounts": 1, "user_state": 2,
                      "weekly_push_clock": 1, "alert_checks": 0, "alert_events": 0, "push_devices": 0, "alert_outbox": 0}
    assert migrate(path, dsn) == {}
    headers = {"Authorization": f"Bearer {session.token}"}
    result = configured_client.get("/v1/state", headers=headers)
    assert result.json()["state"] == {"opaque": {"nested": [1, True]}}
    assert configured_client.get(PATH, headers=headers).json()["settings"]["enabled"]
    assert configured_client.get(PATH, headers=headers).json()["activation_status"] == "draft"
    target = AuthStore(path, dsn)
    assert target.list_production_accounts(user.user_id) == ["production-one"]
    with target._connect() as db:
        clock = db.execute("SELECT due_at FROM weekly_push_clock WHERE user_id=? AND inn=?",
                           (user.user_id, "issuer-test")).fetchone()
        assert clock["due_at"] == 123456789
    assert source.user_count() == target.user_count() == 1


def test_quiet_hours_cross_midnight():
    from datetime import datetime
    from zoneinfo import ZoneInfo
    settings = MonitoringSettings().model_dump()
    zone = ZoneInfo("Europe/Moscow")
    now = datetime(2026, 11, 25, 23, 0, tzinfo=zone).timestamp()
    desired = datetime(2026, 11, 26, 8, 0, tzinfo=zone).timestamp()
    assert notification_time(settings, now) == desired


def test_feed_hides_events_resolved_by_a_later_check(configured_client):
    """Ручной тест 3 декабря 2026: бумагу продали, проверка закрыла сигнал, а лента всё ещё держала её «под наблюдением»."""
    from bond_agent.monitor_store import Finding

    headers = _login(configured_client)
    ctx = mobile_api.ctx(headers["Authorization"])
    setup_account(ctx.store, ctx.user.user_id)
    alerts = AlertStore(ctx.store)
    finding = Finding("issuer_limit", "вск", "ВСК — 10,0% счёта", "Доля компании выше порога уведомления 10%.")
    with ctx.store._connect() as db:
        event_id = alerts._insert(db, ctx.user.user_id, "account-one", finding, time.time(), None)
    assert [e["id"] for e in alerts.feed(ctx.user.user_id, "account-one")[0]] == [event_id]
    with ctx.store._connect() as db:
        db.execute("UPDATE alert_events SET resolved=1 WHERE id=?", (event_id,))
    assert alerts.feed(ctx.user.user_id, "account-one")[0] == []
    assert all(e["id"] != event_id for e in configured_client.get("/v1/agent/feed", headers=headers).json()["events"])

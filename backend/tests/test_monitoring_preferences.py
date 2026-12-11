"""Monitoring drafts: ownership, revisions, validation, and no execution side effects."""
from concurrent.futures import ThreadPoolExecutor

import pytest

import mobile_api
from bond_agent.auth import AuthError
from bond_agent.monitoring_preferences import MonitoringPreferencesStore
from test_mobile_api import client, _login


def url(account="account-one", environment="sandbox"):
    return f"/v1/accounts/{account}/monitoring-settings?environment={environment}"


def setup(client):
    headers = _login(client)
    context = mobile_api.ctx(headers["Authorization"])
    context.store.assign_sandbox_account(context.user.user_id, "account-one")
    context.store.assign_sandbox_account(context.user.user_id, "account-two")
    context.store.set_sandbox_account(context.user.user_id, "account-one")
    return headers, context


@pytest.fixture(autouse=True)
def no_external_services(monkeypatch):
    import httpx
    def forbidden(*args, **kwargs):
        pytest.fail("Editing preferences must not call T-Invest, OpenRouter, or any delivery service")
    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", forbidden)
    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", forbidden)
    monkeypatch.setattr(mobile_api, "run_monitor", forbidden)
    monkeypatch.setattr(mobile_api, "submit_confirmed_order", forbidden)


def test_auth_ownership_and_safe_defaults(client):
    assert client.get(url()).status_code == 401
    assert client.put(url(), json={"revision": 0, "settings": {}}).status_code == 401
    headers, _ = setup(client)
    assert client.get(url("someone-else"), headers=headers).status_code == 403
    assert client.put(url("someone-else"), headers=headers,
                      json={"revision": 0, "settings": {}}).status_code == 403
    result = client.get(url(), headers=headers)
    assert result.status_code == 200, result.text
    value = result.json()
    assert value["revision"] == 0 and value["updated_at"] == 0
    assert not value["settings"]["enabled"] and not value["settings"]["push_enabled"]
    assert not value["settings"]["permissions"]["analyze"]
    assert value["settings"]["hide_sensitive"]
    assert value["activation_status"] == "draft" and not value["background_active"]
    assert not value["push_available"] and not value["autonomous_trading"]
    assert value["confirmation_required"]


def test_save_reload_isolated_from_other_accounts_users_and_profile(client):
    headers, context = setup(client)
    profile = {"nested_unknown": {"future": [1, {"x": True}]}}
    context.store.write_state(context.user.user_id, profile, 0)
    settings = client.get(url(), headers=headers).json()["settings"]
    settings["enabled"] = True
    settings["push_enabled"] = True
    settings["schedule"].update(timezone="Asia/Vladivostok", quiet_start="23:00", quiet_end="07:30")
    settings["permissions"].update(analyze=True, prepare_proposals=True, daily_ai_budget_rub=50)
    settings["thresholds"]["free_cash_rub"] = 50000
    result = client.put(url(), headers=headers, json={"revision": 0, "settings": settings})
    assert result.status_code == 200, result.text
    value = result.json()
    assert value["settings"] == settings and value["revision"] == 1 and value["updated_at"] > 0
    assert value["activation_status"] == "draft" and not value["background_active"]
    assert client.get(url(), headers=headers).json() == value
    assert client.get(url("account-two"), headers=headers).json()["revision"] == 0
    assert context.store.read_state(context.user.user_id)["state"] == profile
    assert context.store.get_sandbox_account(context.user.user_id) == "account-one"
    other = client.post("/v1/auth/register", json={"username": "other_user", "password": "Another-pass-123"}).json()
    other_headers = {"Authorization": f"Bearer {other['token']}"}
    assert client.get(url(), headers=other_headers).status_code == 403
    assert client.put(url(), headers=other_headers, json={"revision": 1, "settings": {}}).status_code == 403


def test_stale_revision_and_repeated_save_do_not_overwrite(client):
    headers, _ = setup(client)
    body = {"revision": 0, "settings": {"enabled": True}}
    assert client.put(url(), headers=headers, json=body).status_code == 200
    assert client.put(url(), headers=headers, json=body).status_code == 409
    assert client.put(url(), headers=headers, json={"revision": 0, "settings": {}}).status_code == 409
    current = client.get(url(), headers=headers).json()
    assert current["revision"] == 1 and current["settings"]["enabled"]
    result = client.put(url(), headers=headers, json={"revision": 1, "settings": {"enabled": False}})
    assert result.status_code == 200 and result.json()["revision"] == 2
    assert not result.json()["settings"]["enabled"]


def test_concurrent_devices_cannot_both_commit(client):
    _, context = setup(client)
    def save(enabled):
        store = MonitoringPreferencesStore(context.store, context.user.user_id, "sandbox", "account-one")
        try:
            store.save({"enabled": enabled}, 0)
            return True
        except AuthError:
            return False
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(save, [True, False])) == [False, True]


def test_environment_is_explicit_and_production_is_owner_only(client, monkeypatch):
    headers, context = setup(client)
    assert client.get("/v1/accounts/account-one/monitoring-settings", headers=headers).status_code == 422
    assert client.get(url(environment="production"), headers=headers).status_code == 409
    assert client.put(url(), headers=headers, json={"revision": 0, "settings": {"enabled": True}}).status_code == 200
    monkeypatch.setenv("ALLOW_PRODUCTION_MCP", "true")
    monkeypatch.setenv("PRODUCTION_T_INVEST_TOKEN", "synthetic-production-token")
    monkeypatch.setenv("PRODUCTION_OWNER_USERNAME", "demo_user")
    mobile_api.base_settings.cache_clear()
    context.store.assign_production_account(context.user.user_id, "account-one")
    context.store.set_production_account(context.user.user_id, "account-one")
    assert client.put("/v1/trading-mode", headers=headers, json={"mode": "production"}).status_code == 200
    assert client.get(url(), headers=headers).status_code == 409
    assert client.put(url(), headers=headers, json={"revision": 1, "settings": {}}).status_code == 409
    result = client.get(url(environment="production"), headers=headers)
    assert result.status_code == 200, result.text
    assert result.json()["revision"] == 0 and not result.json()["settings"]["enabled"]
    assert client.put(url(environment="production"), headers=headers, json={"revision": 0, "settings": {}}).status_code == 200
    monkeypatch.setenv("PRODUCTION_OWNER_USERNAME", "different_owner")
    mobile_api.base_settings.cache_clear()
    assert client.get(url(environment="production"), headers=headers).status_code == 409


@pytest.mark.parametrize("settings", [
    {"enabled": "true"},
    {"autonomous_trading": True},
    {"confirmation_required": False},
    {"categories": {"unknown_event": True}},
    {"schedule": {"portfolio_minutes": 0}},
    {"schedule": {"timezone": "Not/A_Timezone"}},
    {"schedule": {"digest_time": "24:00"}},
    {"schedule": {"quiet_start": "08:00", "quiet_end": "08:00"}},
    {"thresholds": {"issuer_share_pct": 101}},
    {"thresholds": {"free_cash_rub": -1}},
    {"thresholds": {"stale_after_minutes": 1}},
    {"permissions": {"daily_ai_budget_rub": -1}},
    {"permissions": {"daily_ai_budget_rub": 10001}},
    {"permissions": {"prepare_proposals": True}},
])
def test_invalid_and_execution_fields_are_rejected(client, settings):
    headers, _ = setup(client)
    result = client.put(url(), headers=headers, json={"revision": 0, "settings": settings})
    assert result.status_code == 422, result.text
    assert client.get(url(), headers=headers).json()["revision"] == 0


def test_disabled_quiet_hours_allow_equal_times(client):
    headers, _ = setup(client)
    result = client.put(url(), headers=headers, json={"revision": 0, "settings": {
        "schedule": {"quiet_hours_enabled": False, "quiet_start": "09:00", "quiet_end": "09:00"},
    }})
    assert result.status_code == 200

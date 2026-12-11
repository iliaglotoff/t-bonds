from __future__ import annotations

import asyncio
import uuid

import httpx
import pytest

from bond_agent.auth import AuthStore
from bond_agent.config import PRODUCTION_MCP_URL, Settings
from bond_agent import sandbox_provisioning as p


@pytest.fixture
def setup(tmp_path):
    store = AuthStore(tmp_path / "auth.sqlite3")
    user = store.register("first", "test-password-123")
    settings = Settings(openrouter_api_key="test", t_invest_token="sandbox-test")
    return store, user, p.SandboxProvisioner(store, settings)


def due(store):
    with store._connect() as db:
        db.execute("UPDATE sandbox_provisioning SET lease_until = 0, retry_after = 0")


def test_registration_enqueues_without_network_and_duplicate_login_does_not_requeue(setup):
    store, user, worker = setup
    assert worker.pending() == [user.user_id]
    assert store.list_sandbox_accounts(user.user_id) == []
    with store._connect() as db:
        before = dict(db.execute("SELECT * FROM sandbox_provisioning").fetchone())
    assert store.authenticate("first", "test-password-123")
    with store._connect() as db:
        assert dict(db.execute("SELECT * FROM sandbox_provisioning").fetchone()) == before


def test_each_user_gets_unique_account_without_funding_or_production_changes(setup, monkeypatch):
    store, first, worker = setup
    second = store.register("second", "test-password-123")
    store.assign_production_account(first.user_id, "real-owner-account")
    store.set_production_account(first.user_id, "real-owner-account")
    store.set_trading_mode(first.user_id, "production")
    opened = {}

    async def create(settings, name):
        assert settings.is_sandbox and settings.t_invest_token == "sandbox-test"
        assert name.startswith(p.AUTO_ACCOUNT_PREFIX)
        assert name not in opened
        opened[name] = str(uuid.uuid4())
        return opened[name]

    monkeypatch.setattr(p, "create_sandbox_account", create)
    async def run():
        a, b = await asyncio.gather(worker.ensure(first.user_id), worker.ensure(second.user_id))
        assert a and b and a != b
        assert store.list_sandbox_accounts(first.user_id) == [a]
        assert store.list_sandbox_accounts(second.user_id) == [b]
        assert await worker.ensure(first.user_id) == a
    asyncio.run(run())
    assert len(opened) == 2
    assert worker.pending() == []
    assert store.get_production_account(first.user_id) == "real-owner-account"
    assert store.get_trading_mode(first.user_id) == "production"


def test_concurrent_workers_only_send_one_creation(setup, monkeypatch):
    store, user, worker = setup
    opened = []
    account = str(uuid.uuid4())
    other = p.SandboxProvisioner(AuthStore(store.path), worker.settings)
    async def create(settings, name):
        opened.append(name)
        await asyncio.sleep(0.02)
        return account
    monkeypatch.setattr(p, "create_sandbox_account", create)
    async def run():
        await asyncio.gather(*(w.ensure(user.user_id) for w in [worker, other] * 10))
    asyncio.run(run())
    assert len(opened) == 1
    assert store.get_sandbox_account(user.user_id) == account


def test_lost_response_reconciles_exact_name_after_restart_without_replaying_post(setup, monkeypatch):
    store, user, worker = setup
    created = []
    account = str(uuid.uuid4())
    async def create(settings, name):
        created.append(name)
        raise httpx.ReadTimeout("response lost")
    async def read(settings, method, payload):
        assert method == "GetSandboxAccounts"
        return {"accounts": [{"id": str(uuid.uuid4()), "name": "T-Bonds"},
                             {"id": account, "name": created[0]}]}
    monkeypatch.setattr(p, "create_sandbox_account", create)
    monkeypatch.setattr(p, "_post", read)
    assert asyncio.run(worker.ensure(user.user_id)) == ""
    assert worker.pending() == []  # cooldown, not a tight retry loop
    due(store)
    restarted = p.SandboxProvisioner(AuthStore(store.path), worker.settings)
    assert asyncio.run(restarted.ensure(user.user_id)) == account
    assert len(created) == 1


@pytest.mark.parametrize("matches", [0, 2])
def test_ambiguous_reconciliation_never_opens_or_claims_account(setup, monkeypatch, matches):
    store, user, worker = setup
    claim = worker.claim(user.user_id)  # crash between sending and recording response
    due(store)
    async def no_create(*args): pytest.fail("Must not replay creation")
    async def read(*args):
        return {"accounts": [{"id": str(uuid.uuid4()), "name": claim.name} for _ in range(matches)]}
    monkeypatch.setattr(p, "create_sandbox_account", no_create)
    monkeypatch.setattr(p, "_post", read)
    for _ in range(2):
        assert asyncio.run(worker.ensure(user.user_id)) == ""
        due(store)
    assert not store.list_sandbox_accounts(user.user_id)


def test_reconciliation_never_steals_a_bound_account(setup, monkeypatch):
    store, user, worker = setup
    other = store.register("other", "test-password-123")
    account = str(uuid.uuid4())
    store.assign_sandbox_account(other.user_id, account)
    claim = worker.claim(user.user_id)
    due(store)
    async def read(*args): return {"accounts": [{"id": account, "name": claim.name}]}
    monkeypatch.setattr(p, "_post", read)
    assert asyncio.run(worker.ensure(user.user_id)) == ""
    assert store.list_sandbox_accounts(other.user_id) == [account]
    assert store.list_sandbox_accounts(user.user_id) == []


def test_legacy_backfill_preserves_existing_selected_account_and_skips_inactive(setup, monkeypatch):
    store, user, worker = setup
    existing = store.register("existing", "test-password-123")
    inactive = store.register("inactive", "test-password-123")
    account = str(uuid.uuid4())
    store.assign_sandbox_account(existing.user_id, account)
    store.set_sandbox_account(existing.user_id, account)
    with store._connect() as db:
        db.execute("DELETE FROM sandbox_provisioning")
        db.execute("UPDATE users SET is_active = 0 WHERE user_id = ?", (inactive.user_id,))
    worker.enqueue_missing()
    worker.enqueue_missing()
    assert worker.pending() == [user.user_id]
    async def no_create(*args): pytest.fail("Existing account must be preserved")
    monkeypatch.setattr(p, "create_sandbox_account", no_create)
    assert asyncio.run(worker.ensure(existing.user_id)) == account


@pytest.mark.parametrize("code,may_create_again", [(401, True), (403, True), (429, True), (408, False), (500, False)])
def test_only_definite_rejection_allows_retry(setup, monkeypatch, code, may_create_again):
    store, user, worker = setup
    async def create(*args):
        response = httpx.Response(code, request=httpx.Request("POST", "https://example.test"))
        response.raise_for_status()
    monkeypatch.setattr(p, "create_sandbox_account", create)
    assert asyncio.run(worker.ensure(user.user_id)) == ""
    due(store)
    assert worker.claim(user.user_id).reconcile is not may_create_again


def test_cancelled_creation_is_uncertain(setup, monkeypatch):
    store, user, worker = setup
    async def create(*args): raise asyncio.CancelledError
    monkeypatch.setattr(p, "create_sandbox_account", create)
    with pytest.raises(asyncio.CancelledError): asyncio.run(worker.ensure(user.user_id))
    due(store)
    assert worker.claim(user.user_id).reconcile


def test_production_settings_cannot_create_sandbox(setup, monkeypatch):
    store, user, worker = setup
    worker.settings = worker.settings.model_copy(update={"t_invest_mcp_url": PRODUCTION_MCP_URL})
    async def no_create(*args): pytest.fail("Production must not create")
    monkeypatch.setattr(p, "create_sandbox_account", no_create)
    with pytest.raises(PermissionError): asyncio.run(worker.ensure(user.user_id))
    asyncio.run(worker.run())


def test_stale_worker_cannot_commit_after_lease_takeover(setup):
    store, user, worker = setup
    old = worker.claim(user.user_id)
    due(store)
    current = worker.claim(user.user_id)
    worker.finish(old, str(uuid.uuid4()))
    assert not store.list_sandbox_accounts(user.user_id)
    account = str(uuid.uuid4())
    worker.finish(current, account)
    assert store.get_sandbox_account(user.user_id) == account


def test_background_worker_completes_queued_account(setup, monkeypatch):
    store, user, worker = setup
    account = str(uuid.uuid4())
    async def create(*args): return account
    monkeypatch.setattr(p, "create_sandbox_account", create)
    async def run():
        task = asyncio.create_task(worker.run())
        try:
            assert await p.wait_for_account(store, user.user_id, seconds=1) == account
        finally:
            task.cancel()
            with pytest.raises(asyncio.CancelledError): await task
    asyncio.run(run())


def test_provider_capacity_pauses_all_creations_without_blocking_existing_accounts(setup, monkeypatch):
    store, user, worker = setup
    second = store.register("second", "test-password-123")
    existing = store.register("existing", "test-password-123")
    account = str(uuid.uuid4())
    store.assign_sandbox_account(existing.user_id, account)
    store.set_sandbox_account(existing.user_id, account)
    calls = []
    async def create(*args):
        calls.append(1)
        httpx.Response(400, request=httpx.Request("POST", "https://example.test"),
                       json={"code": 3, "message": "Sandbox accounts limit reached"}).raise_for_status()
    monkeypatch.setattr(p, "create_sandbox_account", create)
    assert asyncio.run(worker.ensure(user.user_id)) == ""
    assert worker.pause_reason() == p.CAPACITY_MESSAGE
    assert worker.pending() == []
    assert asyncio.run(worker.ensure(second.user_id)) == ""
    assert asyncio.run(worker.ensure(existing.user_id)) == account
    assert len(calls) == 1
    due(store)
    assert not worker.pause_reason()
    assert user.user_id in worker.pending()


def test_existing_queue_migrates_without_losing_reconciliation_marker(setup):
    store, user, worker = setup
    claim = worker.claim(user.user_id)
    with store._connect() as db:
        db.execute("ALTER TABLE sandbox_provisioning DROP COLUMN last_error")
    migrated = AuthStore(store.path)
    with migrated._connect() as db:
        row = db.execute("SELECT * FROM sandbox_provisioning WHERE user_id = ?", (user.user_id,)).fetchone()
        assert row["account_name"] == claim.name
        assert row["attempted"] == 1
        assert row["last_error"] == ""

"""Durable first-account provisioning; never replay an ambiguous OpenSandboxAccount.

The provider has no idempotency key for account creation. Persist an opaque name
before the request, then reconcile by that exact name after timeouts/restarts.
A missing reconciliation result is NOT permission to create another account.
"""
from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass

import httpx

from .auth import AuthError, AuthStore
from .config import Settings
from .sandbox_accounts import _post, create_sandbox_account

AUTO_ACCOUNT_PREFIX = "T-Bonds auto "
LEASE_SECONDS = 90
RETRY_SECONDS = 60
CAPACITY_RECHECK_SECONDS = 3600
CAPACITY_MESSAGE = "T-Invest ограничил количество счетов песочницы. Администратору нужно освободить ненужный тестовый счёт или согласовать увеличение лимита. Чужой счёт вам не назначен."
logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Claim:
    user_id: str
    name: str
    reconcile: bool
    lease: float


class SandboxProvisioner:
    def __init__(self, store: AuthStore, settings: Settings):
        self.store = store
        self.settings = settings

    def enqueue_missing(self) -> None:
        """Backfill legacy active users, without replacing any owned accounts."""
        with self.store._connect() as db:
            db.execute("""
                INSERT INTO sandbox_provisioning(user_id, account_name)
                SELECT u.user_id, 'T-Bonds auto ' || u.user_id FROM users u
                WHERE u.is_active = 1 AND NOT EXISTS
                    (SELECT 1 FROM user_sandbox_accounts a WHERE a.user_id = u.user_id)
                ON CONFLICT DO NOTHING
            """)

    def pending(self) -> list[str]:
        now = time.time()
        with self.store._connect() as db:
            return [str(row["user_id"]) for row in db.execute("""
                SELECT p.user_id FROM sandbox_provisioning p
                JOIN users u ON u.user_id = p.user_id AND u.is_active = 1
                WHERE p.lease_until <= ? AND p.retry_after <= ?
                AND NOT EXISTS (SELECT 1 FROM sandbox_provisioning blocked
                    WHERE blocked.last_error = 'capacity' AND blocked.retry_after > ?)
                ORDER BY p.retry_after, u.created_at, p.user_id LIMIT 20
            """, (now, now, now))]

    def pause_reason(self) -> str:
        with self.store._connect() as db:
            blocked = db.execute("SELECT 1 FROM sandbox_provisioning WHERE last_error = 'capacity' AND retry_after > ?",
                                 (time.time(),)).fetchone()
        return CAPACITY_MESSAGE if blocked else ""

    def claim(self, user_id: str) -> Claim | None:
        now = time.time()
        with self.store._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            if db.execute("SELECT 1 FROM user_sandbox_accounts WHERE user_id = ?", (user_id,)).fetchone():
                db.execute("DELETE FROM sandbox_provisioning WHERE user_id = ?", (user_id,))
                return None
            if db.execute("SELECT 1 FROM sandbox_provisioning WHERE last_error = 'capacity' AND retry_after > ?",
                          (now,)).fetchone():
                return None
            row = db.execute("""
                SELECT p.* FROM sandbox_provisioning p JOIN users u ON u.user_id = p.user_id
                WHERE p.user_id = ? AND u.is_active = 1 AND p.lease_until <= ? AND p.retry_after <= ?
            """, (user_id, now, now)).fetchone()
            if row is None:
                return None
            lease = now + LEASE_SECONDS
            db.execute("UPDATE sandbox_provisioning SET attempted = 1, lease_until = ?, last_error = '' WHERE user_id = ?",
                       (lease, user_id))
            return Claim(user_id, str(row["account_name"]), bool(row["attempted"]), lease)

    def finish(self, claim: Claim, account_id: str) -> None:
        with self.store._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            # Do not commit a stale worker's result after its lease was taken over.
            current = db.execute("SELECT lease_until FROM sandbox_provisioning WHERE user_id = ?",
                                 (claim.user_id,)).fetchone()
            if current is None or current["lease_until"] != claim.lease:
                return
            db.execute("INSERT INTO user_sandbox_accounts(user_id, account_id, created_at) VALUES (?, ?, ?) ON CONFLICT DO NOTHING",
                       (claim.user_id, account_id, time.time()))
            owner = db.execute("SELECT user_id FROM user_sandbox_accounts WHERE account_id = ?", (account_id,)).fetchone()
            if owner is None or owner["user_id"] != claim.user_id:
                raise AuthError("Этот счёт уже привязан к другому пользователю.")
            db.execute("""
                INSERT INTO user_preferences(user_id, sandbox_account_id, updated_at) VALUES (?, ?, ?)
                ON CONFLICT(user_id) DO UPDATE SET
                    sandbox_account_id = CASE WHEN user_preferences.sandbox_account_id = ''
                        THEN excluded.sandbox_account_id ELSE user_preferences.sandbox_account_id END,
                    updated_at = excluded.updated_at
            """, (claim.user_id, account_id, time.time()))
            db.execute("DELETE FROM sandbox_provisioning WHERE user_id = ?", (claim.user_id,))

    def defer(self, claim: Claim, *, rejected: bool = False, capacity: bool = False) -> None:
        with self.store._connect() as db:
            db.execute("""
                UPDATE sandbox_provisioning SET lease_until = 0, retry_after = ?, attempted = ?, last_error = ?
                WHERE user_id = ? AND lease_until = ?
            """, (time.time() + (CAPACITY_RECHECK_SECONDS if capacity else RETRY_SECONDS),
                  0 if rejected else 1, 'capacity' if capacity else '', claim.user_id, claim.lease))

    async def ensure(self, user_id: str) -> str:
        if not self.settings.is_sandbox:
            raise PermissionError("Автосоздание доступно только в песочнице")
        claim = self.claim(user_id)
        if claim is None:
            return self.store.get_sandbox_account(user_id)
        try:
            if claim.reconcile:
                data = await _post(self.settings, "GetSandboxAccounts", {"status": "ACCOUNT_STATUS_OPEN"})
                rows = data.get("accounts")
                matches = [row for row in rows if isinstance(row, dict) and row.get("name") == claim.name] if isinstance(rows, list) else []
                if len(matches) != 1 or not matches[0].get("id"):
                    # Zero or multiple matches need later reconciliation/operator review, never another POST.
                    self.defer(claim)
                    return ""
                from .sandbox_accounts import _validate_account_id
                account_id = _validate_account_id(str(matches[0]["id"]))
            else:
                account_id = await create_sandbox_account(self.settings, claim.name)
            self.finish(claim, account_id)
        except asyncio.CancelledError:
            self.defer(claim)
            raise
        except Exception as exc:
            # Only a definitive rejection / failure before connecting permits a new attempt.
            rejected = not claim.reconcile and (
                isinstance(exc, (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout))
                or isinstance(exc, httpx.HTTPStatusError) and 400 <= exc.response.status_code < 500
                and exc.response.status_code not in {408, 409}
            )
            capacity = False
            status = None
            if isinstance(exc, httpx.HTTPStatusError):
                status = exc.response.status_code
                try:
                    body = exc.response.json()
                    capacity = status == 400 and isinstance(body, dict) and body.get("message") == "Sandbox accounts limit reached"
                except ValueError:
                    pass
            self.defer(claim, rejected=rejected, capacity=capacity)
            logger.warning("Sandbox provisioning deferred (%s, http=%s, capacity=%s, reconcile=%s)",
                           type(exc).__name__, status, capacity, claim.reconcile)
        return self.store.get_sandbox_account(user_id)

    async def run(self) -> None:
        if not self.settings.is_sandbox:
            return
        self.enqueue_missing()
        from .concurrency import bounded_map
        while True:
            try:
                await bounded_map(self.ensure, self.pending(), limit=2)
            except Exception as exc:
                logger.warning("Sandbox provisioning worker failed (%s)", type(exc).__name__)
            await asyncio.sleep(1)


async def wait_for_account(store: AuthStore, user_id: str, seconds: float = 2) -> str:
    deadline = time.monotonic() + seconds
    while True:
        selected = store.get_sandbox_account(user_id)
        if selected or time.monotonic() >= deadline:
            return selected
        await asyncio.sleep(0.1)

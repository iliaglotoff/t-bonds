"""Short-lived process-local reads. Never use a display snapshot to authorize a trade."""
import asyncio
import hashlib
import json
import time
from contextlib import contextmanager

from .config import Settings


def account_scope(settings: Settings, account_id: str) -> tuple:
    return (settings.declaration_path, settings.t_invest_mcp_url,
            hashlib.sha256(settings.t_invest_token.encode()).digest(), account_id)


_INVALIDATED = object()


class ReadCache:
    def __init__(self, ttl, capacity):
        self.ttl = ttl
        self.capacity = capacity
        self.values = {}
        self.pending = {}

    async def get(self, scope, params, load, timing=None):
        key = (scope, params)
        cached = self.values.get(key)
        if cached and time.monotonic() < cached[0]:
            if timing is not None:
                timing["cache"] = "hit"
            return cached[1]

        flight = (asyncio.get_running_loop(), key)
        async def fetch():
            try:
                value = await load()
                if self.pending.get(flight) is not asyncio.current_task():
                    return _INVALIDATED
                if key not in self.values and len(self.values) >= self.capacity:
                    del self.values[next(iter(self.values))]
                self.values[key] = (time.monotonic() + self.ttl, value)
                return value
            finally:
                if self.pending.get(flight) is asyncio.current_task():
                    del self.pending[flight]

        task = self.pending.get(flight)
        if timing is not None:
            timing["cache"] = "miss" if task is None else "joined"
        if task is None:
            task = asyncio.create_task(fetch())
            # A disconnected last waiter must not leave an unobserved exception.
            task.add_done_callback(lambda done: None if done.cancelled() else done.exception())
            self.pending[flight] = task
        value = await asyncio.shield(task)
        if value is _INVALIDATED:
            return await self.get(scope, params, load, timing)
        return value

    def invalidate(self, scope):
        for key in list(self.values):
            if key[0] == scope:
                del self.values[key]
        for flight in list(self.pending):
            if flight[1][0] == scope:
                del self.pending[flight]

    def clear(self):
        self.values.clear()
        self.pending.clear()


snapshots = ReadCache(ttl=3, capacity=256)
previews = ReadCache(ttl=600, capacity=500)


def invalidate_account(settings, account_id):
    scope = account_scope(settings, account_id)
    snapshots.invalidate(scope)
    previews.invalidate(scope)


@contextmanager
def account_mutation(settings, account_id):
    try:
        yield
    finally:
        # A transport failure can also have an unknown execution outcome.
        invalidate_account(settings, account_id)


# Track only inputs to the constructor. Market ticks alone should not evict a range.
_observations = {}


def observe(settings, account_id, kind, value):
    scope = account_scope(settings, account_id)
    key = (scope, kind)
    stamp = hashlib.sha256(json.dumps(value, sort_keys=True).encode()).digest()
    if _observations.get(key) != stamp:
        if key not in _observations and len(_observations) >= 1024:
            del _observations[next(iter(_observations))]
        _observations[key] = stamp
        previews.invalidate(scope)


async def display_portfolio(settings, account_id, load):
    data = await snapshots.get(account_scope(settings, account_id), (), load)
    holdings = {str(p.get("instrumentUid") or p.get("figi") or p.get("ticker")):
                [p.get("quantity"), p.get("blockedLots")] for p in data.get("positions") or [] if isinstance(p, dict)}
    observe(settings, account_id, "holdings", [data.get("totalAmountCurrencies"), holdings])
    return data

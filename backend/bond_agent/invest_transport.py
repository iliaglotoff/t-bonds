"""Reusable authenticated REST connections, scoped to one event loop and credential.

Only connections are reused: responses, balances and trade decisions are never cached.
Read retries are explicit at the adapter. The HTTP transport itself never retries.
"""
from __future__ import annotations

import asyncio
import hashlib
import ssl
import logging
from collections.abc import Awaitable, Callable
from contextlib import asynccontextmanager
from functools import lru_cache
from pathlib import Path
from typing import TypeVar
from weakref import WeakKeyDictionary

import httpx

from .errors import TInvestReadError

_Result = TypeVar("_Result")
_READ_BACKOFF_SECONDS = 0.25
_REST_READ_TIMEOUTS = (8, 12)
_clients: WeakKeyDictionary = WeakKeyDictionary()
MAX_CREDENTIAL_POOLS = 16
_CERTS_DIR = Path(__file__).resolve().parent.parent / "certs"
TBANK_CA_FILES = (
    _CERTS_DIR / "russian_trusted_root_ca.cer",
    _CERTS_DIR / "russian_trusted_sub_ca.cer",
)


@lru_cache(maxsize=1)
def tls_context() -> ssl.SSLContext:
    context = ssl.create_default_context()
    for ca in TBANK_CA_FILES:
        if ca.exists():
            context.load_verify_locations(cafile=str(ca))
    return context


@asynccontextmanager
async def client_for(endpoint: str, token: str):
    pools = _clients.setdefault(asyncio.get_running_loop(), {})
    key = (endpoint, hashlib.sha256(token.encode()).digest())
    client = pools.get(key)
    temporary = False
    if client is None or client.is_closed:
        client = httpx.AsyncClient(
            headers={"Authorization": f"Bearer {token}"}, verify=tls_context(),
            limits=httpx.Limits(max_connections=12, max_keepalive_connections=8, keepalive_expiry=30),
        )
        # A token rotation or many independent users cannot grow the pool without bound.
        temporary = key not in pools and len(pools) >= MAX_CREDENTIAL_POOLS
        if not temporary:
            pools[key] = client
    try:
        yield client
    finally:
        if temporary:
            await client.aclose()


async def close_clients() -> None:
    pools = _clients.pop(asyncio.get_running_loop(), {})
    await asyncio.gather(*(client.aclose() for client in pools.values()))



def is_transient_read_failure(exc: Exception) -> bool:
    if isinstance(exc, ExceptionGroup):
        return all(is_transient_read_failure(error) for error in exc.exceptions)
    if isinstance(exc, httpx.HTTPStatusError):
        return exc.response.status_code in {408, 500, 502, 503, 504}
    return isinstance(exc, (TimeoutError, ConnectionError, httpx.TimeoutException, httpx.NetworkError,
                            httpx.RemoteProtocolError))


async def retry_invest_read(
    operation: str, request: Callable[[bool], Awaitable[_Result]], *, timeouts: tuple[float, float],
    retryable: Callable[[Exception], bool] = is_transient_read_failure,
) -> _Result:
    try:
        async with asyncio.timeout(timeouts[0]):
            return await request(False)
    except Exception as exc:
        if not retryable(exc):
            raise
        logging.getLogger(__name__).info("Retry T-Invest read %s after %s", operation, type(exc).__name__)

    await asyncio.sleep(_READ_BACKOFF_SECONDS)
    try:
        async with asyncio.timeout(timeouts[1]):
            return await request(True)
    except Exception as exc:
        if not retryable(exc):
            raise
        raise TInvestReadError(operation) from exc


async def post_invest_read(client: httpx.AsyncClient, url: str, method: str, payload: dict) -> httpx.Response:
    async def request(_retry: bool) -> httpx.Response:
        response = await client.post(url, json=payload, timeout=_REST_READ_TIMEOUTS[1])
        response.raise_for_status()
        return response

    return await retry_invest_read(method, request, timeouts=_REST_READ_TIMEOUTS)

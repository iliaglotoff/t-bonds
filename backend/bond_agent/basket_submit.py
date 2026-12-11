"""Отправка заявок корзины: тихие повторы при сбое T‑Invest и сверка со счётом перед каждым повтором.

У invest_create_order нет ключа идемпотентности: брокер мог принять заявку, но ответить ошибкой.
Поэтому заявка уходит повторно, только если на счёте нет активной заявки или покупки этого выпуска
с момента сборки корзины. Не удалось сверить — второй раз не отправляем.
"""
from __future__ import annotations

import asyncio
import re
import logging
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Awaitable, Callable

import httpx

from .basket import Basket, BasketLeg
from .config import Settings
from .errors import TInvestReadError
from .invest_read import read
from .orders import SandboxBuyOrder
from .portfolio_view import _account_read
from .trading import TradeRejected

logger = logging.getLogger(__name__)

# Пауза перед 2-й, 3-й и 4-й попыткой: всего четыре попытки на заявку.
RETRY_DELAYS = (0.7, 1.5, 3.0)
# После этого времени от начала отправки корзины новых повторов не начинаем: приложение ждёт ответа.
RETRY_BUDGET_S = 70.0
TRANSIENT_MARKERS = (
    "unexpected error", "internal error", "internal server error", "temporarily", "unavailable",
    "timeout", "timed out", "try again", "too many requests", "70001", "70002", "70003", "80002",
)


class ReconcileError(RuntimeError):
    """Не удалось проверить у брокера, прошла ли заявка: повторять нельзя."""

    def __init__(self) -> None:
        super().__init__("Не удалось проверить у брокера, прошла ли заявка. Проверьте раздел «Заявки» перед повтором.")


def root_error(exc: BaseException) -> BaseException:
    while isinstance(exc, BaseExceptionGroup) and exc.exceptions:
        exc = exc.exceptions[0]
    return exc


def is_transient(exc: BaseException) -> bool:
    """Сбой связи или сервера T‑Invest. Отказ по существу (деньги, торги, цена) не повторяем."""
    if isinstance(exc, TradeRejected):
        return any(marker in exc.detail.lower() for marker in TRANSIENT_MARKERS)
    if isinstance(exc, httpx.HTTPStatusError):
        return exc.response.status_code == 429 or exc.response.status_code >= 500
    return isinstance(exc, (httpx.TransportError, TimeoutError, asyncio.TimeoutError, ConnectionError, TInvestReadError))


@dataclass(frozen=True)
class Identity:
    ticker: str
    board: str
    uid: str
    figi: str

    def matches(self, row: dict[str, Any]) -> bool:
        if self.uid and row.get("instrumentUid") == self.uid:
            return True
        if self.figi and row.get("figi") == self.figi:
            return True
        return bool(self.ticker and row.get("ticker") == self.ticker and row.get("classCode") == self.board)


async def identity(settings: Settings, instrument_id: str) -> Identity:
    ticker, sep, board = instrument_id.rpartition("_")
    if not (sep and ticker and board):
        raise ReconcileError()
    card = (await read(settings, "InstrumentsService", "BondBy",
                       {"idType": "INSTRUMENT_ID_TYPE_TICKER", "id": ticker, "classCode": board})).get("instrument") or {}
    uid, figi = str(card.get("uid") or ""), str(card.get("figi") or "")
    if not uid and not figi:
        raise ReconcileError()
    return Identity(ticker, board, uid, figi)


def _iso(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


async def existing_order(settings: Settings, account_id: str, ident: Identity, since: datetime,
                         side: str = "buy") -> str | None:
    """Номер заявки или операции по выпуску в эту сторону после `since`; "" — сделка есть, номера нет; None — ничего нет."""
    direction, operation = (("ORDER_DIRECTION_SELL", "OPERATION_TYPE_SELL") if side == "sell"
                            else ("ORDER_DIRECTION_BUY", "OPERATION_TYPE_BUY"))
    orders = await _account_read(settings, "GetSandboxOrders", {"accountId": account_id})
    for row in orders.get("orders") or []:
        if isinstance(row, dict) and row.get("direction") == direction and ident.matches(row):
            return str(row.get("orderId") or "")
    now = datetime.now(timezone.utc)
    ops = await _account_read(settings, "GetSandboxOperations", {
        "accountId": account_id, "from": _iso(since - timedelta(minutes=1)), "to": _iso(now + timedelta(minutes=1)),
    })
    for op in ops.get("operations") or []:
        if (isinstance(op, dict) and op.get("operationType") == operation
                and op.get("state") != "OPERATION_STATE_CANCELED" and ident.matches(op)):
            return str(op.get("parentOperationId") or op.get("id") or "")
    return None


async def existing_buy(settings: Settings, account_id: str, ident: Identity, since: datetime) -> str | None:
    return await existing_order(settings, account_id, ident, since, "buy")


async def reconcile_order(settings: Settings, account_id: str, instrument_id: str, since: datetime, side: str) -> str | None:
    """Ушла ли заявка, на которую T‑Invest ответил ошибкой. Не удалось проверить — ReconcileError."""
    try:
        ident = await identity(settings, instrument_id)
        return await existing_order(settings, account_id, ident, since, side)
    except ReconcileError:
        raise
    except Exception as exc:  # noqa: BLE001
        logger.warning("Order %s reconcile failed: %s", instrument_id, type(root_error(exc)).__name__)
        raise ReconcileError() from exc


async def reconcile_leg(settings: Settings, basket: Basket, leg: BasketLeg) -> str | None:
    try:
        ident = await identity(settings, leg.instrument_id)
        return await existing_buy(settings, basket.account_id, ident, basket.created_at)
    except ReconcileError:
        raise
    except Exception as exc:  # noqa: BLE001
        logger.warning("Basket leg %s reconcile failed: %s", leg.instrument_id, type(root_error(exc)).__name__)
        raise ReconcileError() from exc


async def submit_with_retries(
    settings: Settings,
    order: SandboxBuyOrder,
    submit: Callable[[Settings, SandboxBuyOrder], Awaitable[dict[str, Any]]],
    reconcile: Callable[[], Awaitable[str | None]],
    *,
    deadline: float,
    sleep: Callable[[float], Awaitable[Any]] = asyncio.sleep,
    clock: Callable[[], float] = time.monotonic,
) -> dict[str, Any]:
    """Отправляет одну подтверждённую заявку; при сбое T‑Invest до четырёх попыток, невидимых клиенту.

    Перед каждым повтором сверяемся со счётом: заявка, найденная у брокера, второй раз не уходит.
    """
    for attempt in range(len(RETRY_DELAYS) + 1):
        try:
            return await submit(settings, order)
        except Exception as exc:  # noqa: BLE001
            root = root_error(exc)
            last = attempt == len(RETRY_DELAYS) or clock() + RETRY_DELAYS[attempt] > deadline
            if last or not is_transient(root):
                raise
            # Текст брокера без идентификаторов: по нему видно, почему первая попытка не прошла.
            reason = re.sub(r"[0-9a-f]{8}-[0-9a-f-]{27,}|\d{7,}", "…", str(getattr(root, "detail", "") or ""), flags=re.I)[:160]
            logger.warning("Order %s attempt %d failed, retrying: %s%s", order.instrument_id, attempt + 1,
                           type(root).__name__, f" ({reason})" if reason else "")
        await sleep(RETRY_DELAYS[attempt])
        found = await reconcile()
        if found is not None:
            logger.warning("Order %s found on the account after a failed attempt; not resent", order.instrument_id)
            return {"orderId": found}
    raise AssertionError("unreachable")


async def submit_leg(
    settings: Settings,
    basket: Basket,
    leg: BasketLeg,
    order: SandboxBuyOrder,
    submit: Callable[[Settings, SandboxBuyOrder], Awaitable[dict[str, Any]]],
    *,
    deadline: float,
    sleep: Callable[[float], Awaitable[Any]] = asyncio.sleep,
    clock: Callable[[], float] = time.monotonic,
) -> dict[str, Any]:
    """Заявка корзины: повторы сверяются с покупками выпуска с момента сборки корзины."""
    return await submit_with_retries(settings, order, submit, lambda: reconcile_leg(settings, basket, leg),
                                     deadline=deadline, sleep=sleep, clock=clock)

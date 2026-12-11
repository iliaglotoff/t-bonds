"""Лимитная заявка не исполнилась за торговый день — агент предлагает купить остаток по рынку.

Заявка «не дороже средней цены за неделю» живёт до конца торгового дня. Если биржа сняла её
неисполненной, в ленте появляется предложение докупить те же бумаги по рынку. Покупка уходит
только после подтверждения клиента: сам агент ничего не перевыставляет.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Awaitable, Callable

from .basket import Basket, BasketStore
from .declaration import InvestmentDeclaration
from .monitor_store import EventAction, EventInstrument, Finding, MonitorEvent
from .portfolio_view import _money_text

KIND = "limit_unfilled"
MAX_AGE = timedelta(days=6)  # старше — не предлагаем: рынок и профиль уже другие
_FILLED = "EXECUTION_REPORT_STATUS_FILL"
_CLOSED = frozenset({"EXECUTION_REPORT_STATUS_CANCELLED", "EXECUTION_REPORT_STATUS_REJECTED"})


def unfilled_lots(state: dict[str, Any], requested: int) -> int | None:
    """Сколько лотов заявки не куплено и уже не будет куплено.

    None — заявка ещё активна или её статус неизвестен: предлагать докупку рано, иначе купим дважды.
    """
    status = str(state.get("executionReportStatus") or "")
    try:
        executed = int(state.get("lotsExecuted") or 0)
    except (TypeError, ValueError):
        return None
    if status == _FILLED:
        return 0
    if status in _CLOSED:
        return max(0, requested - executed)
    return None


def retry_basket(settings, account_id: str, declaration: InvestmentDeclaration | None, now: datetime) -> Basket | None:
    """Отправленная корзина с лимитными заявками, по которой ещё уместно предлагать докупку."""
    try:
        basket = BasketStore(settings.basket_path, settings.order_audit_path).get()
    except (OSError, ValueError):
        return None
    if basket is None or basket.account_id != account_id or basket.price_policy != "week_vwap":
        return None
    if basket.status not in {"submitted", "partial"} or now - basket.updated_at > MAX_AGE:
        return None
    if basket.environment != ("sandbox" if settings.is_sandbox else "production"):
        return None
    # Профиль изменился — прежние бумаги могут ему уже не подходить.
    if declaration is None or not declaration.confirmed or basket.profile_revision != declaration.updated_at:
        return None
    return basket


async def unfilled_findings(settings, account_id: str, declaration: InvestmentDeclaration | None,
                            order_state: Callable[[str], Awaitable[dict[str, Any]]],
                            open_events: dict[tuple[str, str], MonitorEvent], known: set[tuple[str, str]],
                            now: datetime | None = None) -> list[Finding]:
    """Предложение докупить по рынку то, что не исполнилось лимитными заявками.

    known — предложения, которые по этой корзине уже были: открытое остаётся как есть,
    а подтверждённое или отклонённое клиентом второй раз не появляется.
    """
    now = now or datetime.now(timezone.utc)
    basket = retry_basket(settings, account_id, declaration, now)
    if basket is None:
        return []
    key = (KIND, basket.request_id)
    if key in known:
        return [Finding(kind=KIND, subject=basket.request_id, keep=True)] if key in open_events else []
    actions: list[EventAction] = []
    for leg in basket.legs:
        if leg.status != "submitted" or not leg.order_id:
            continue
        try:
            lots = unfilled_lots(await order_state(leg.order_id), leg.lots)
        except Exception:  # noqa: BLE001 — статус не узнали: по этой бумаге ничего не предлагаем
            continue
        if not lots:
            continue
        actions.append(EventAction(
            side="buy", name=leg.name, instrument_id=leg.instrument_id, lots=lots,
            quantity=leg.quantity // leg.lots * lots, amount_rub=round(leg.amount_rub * lots / leg.lots, 2),
            logo=leg.logo, logo_color=leg.logo_color))
    if not actions:
        return []
    total = sum(a.amount_rub for a in actions)
    one = len(actions) == 1
    bonds = "1 облигация осталась некупленной" if one else f"облигаций осталось некупленными: {len(actions)}"
    return [Finding(
        kind=KIND, subject=basket.request_id,
        title="Лимитная заявка не исполнилась" if one else "Лимитные заявки не исполнились",
        text=(f"За торговый день цена не опустилась до средней за неделю — {bonds}, на {_money_text(total)}. "
              "Предлагаю купить по рынку."),
        instruments=[EventInstrument(name=a.name, logo=a.logo, logo_color=a.logo_color) for a in actions],
        actions=actions, basis=float(total),
    )]

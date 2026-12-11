from __future__ import annotations

import json
from typing import Any
from uuid import uuid4

from decimal import ROUND_DOWN, Decimal, InvalidOperation

from .account_reads import account_mutation
from .config import PRODUCTION_MCP_URL, SANDBOX_MCP_URL, Settings
from .mcp_gateway import TInvestMCPGateway
from .orders import SandboxBuyOrder


def _require_trading(settings: Settings) -> None:
    endpoint = settings.t_invest_mcp_url.rstrip("/")
    if endpoint == SANDBOX_MCP_URL.rstrip("/"):
        return
    if endpoint != PRODUCTION_MCP_URL.rstrip("/"):
        raise PermissionError("Неизвестный торговый контур T‑Invest")
    if not settings.allow_production_mcp or not settings.allow_production_trading:
        raise PermissionError("Боевые заявки отключены в настройках сервера")


class TradeRejected(RuntimeError):
    """T‑Invest отклонил операцию; detail — текст ответа брокера без служебных полей."""

    def __init__(self, operation: str, detail: str) -> None:
        super().__init__(f"{operation}: {detail}" if detail else f"{operation}: T‑Invest вернул ошибку")
        self.operation = operation
        self.detail = detail


def _error_detail(payload: dict[str, Any]) -> str:
    parts: list[str] = []
    error = payload.get("error")
    if isinstance(error, dict):
        parts.append(str(error.get("message") or error.get("description") or ""))
    elif error:
        parts.append(str(error))
    for item in payload.get("content") or []:
        if isinstance(item, dict) and item.get("type") == "text":
            parts.append(str(item.get("text", "")))
    text = " ".join(" ".join(part.split()) for part in parts if part).strip()
    try:  # T‑Invest кладёт в текст JSON {"type","message","hint"} — клиенту нужен только message
        parsed = json.loads(text)
        if isinstance(parsed, dict) and parsed.get("message"):
            text = str(parsed["message"])
    except (json.JSONDecodeError, TypeError):
        pass
    return text[:300]


def _decode_mcp_result(raw: str, operation: str) -> dict[str, Any]:
    payload = json.loads(raw)
    if not isinstance(payload, dict):
        raise RuntimeError(f"{operation}: MCP вернул неожиданный формат")
    if payload.get("isError") or payload.get("error"):
        raise TradeRejected(operation, _error_detail(payload))
    return payload


TRADE_ERROR_HINTS = (
    (("недостаточно", "not enough", "insufficient", "30042"), "Не хватает денег на счёте."),
    (("not available for trading", "недоступ", "trading status", "30079"), "Сейчас нет торгов — повторите в будни с 10:00 до 18:40 МСК."),
    (("qualified", "квал"), "Только для квалифицированных инвесторов."),
    (("outside the limits", "price is outside", "30081", "ценового коридора", "вне допустим"),
     "Цена вне допустимого биржей диапазона на сегодня. Поставьте лимит ближе к рыночной цене."),
    (("unexpected error", "internal error", "internal server error", "temporarily", "unavailable", "70001"),
     "У T‑Invest временный сбой, заявка не прошла. Повторите через минуту."),
)


def friendly_trade_error(exc: BaseException) -> str:
    """Короткая причина для клиента; полный ответ брокера остаётся в логе сервера."""

    detail = exc.detail if isinstance(exc, TradeRejected) else str(exc)
    lowered = detail.lower()
    for needles, hint in TRADE_ERROR_HINTS:
        if any(needle in lowered for needle in needles):
            return hint
    return f"T‑Invest не принял заявку: {detail}" if detail else "T‑Invest не принял заявку."


def mcp_data(payload: dict[str, Any]) -> dict[str, Any]:
    """Extract the provider JSON object from a serialised MCP result."""

    structured = payload.get("structuredContent")
    if isinstance(structured, dict):
        return structured
    for item in payload.get("content", []):
        if not isinstance(item, dict) or item.get("type") != "text":
            continue
        try:
            parsed = json.loads(str(item.get("text", "")))
        except json.JSONDecodeError:
            continue
        if isinstance(parsed, dict):
            return parsed
    return payload


def _money_value(value: Any) -> Decimal | None:
    if isinstance(value, (int, float, str)):
        try:
            return Decimal(str(value))
        except InvalidOperation:
            return None
    if not isinstance(value, dict):
        return None
    if "units" in value or "nano" in value:
        try:
            return Decimal(str(value.get("units") or 0)) + Decimal(str(value.get("nano") or 0)) / Decimal(1_000_000_000)
        except InvalidOperation:
            return None
    if "value" in value:
        return _money_value(value["value"])
    return None


def estimated_total_rub(payload: dict[str, Any]) -> Decimal | None:
    """Find the broker-computed total order amount without trusting model arithmetic."""

    data = mcp_data(payload)
    preferred = (
        "totalOrderAmount",
        "totalAmount",
        "totalOrderPrice",
        "orderAmount",
        "amount",
    )
    for key in preferred:
        if key in data:
            amount = _money_value(data[key])
            if amount is not None:
                return abs(amount)
    for value in data.values():
        if isinstance(value, dict):
            amount = estimated_total_rub(value)
            if amount is not None:
                return amount
    return None


def order_rows(payload: dict[str, Any]) -> list[dict[str, Any]]:
    data = mcp_data(payload)
    orders = data.get("orders")
    if isinstance(orders, list):
        return [row for row in orders if isinstance(row, dict)]
    return []


def exchange_order_id(payload: dict[str, Any] | None) -> str:
    if not isinstance(payload, dict):
        return ""
    data = mcp_data(payload)
    for key in ("orderId", "order_id"):
        value = data.get(key)
        if value:
            return str(value)
    for value in data.values():
        if isinstance(value, dict):
            found = exchange_order_id(value)
            if found:
                return found
    return ""


async def estimate_order(settings: Settings, order: SandboxBuyOrder) -> dict[str, Any]:
    _require_trading(settings)
    from .order_identity import verify_order
    verified = await verify_order(settings, order)
    # GetMaxLots/GetOrderPrice take a money price per security, with no priceType.
    # PostOrder still receives the customer's original price and price_type.
    money_price = order.price
    if money_price is not None and order.price_type == "PRICE_TYPE_POINT":
        if verified.nominal is None or verified.nominal <= 0:
            raise ValueError("Не удалось получить номинал для расчёта цены. Заявка не отправлена.")
        money_price = money_price * verified.nominal / Decimal(100)
    async with TInvestMCPGateway(
        settings.t_invest_mcp_url,
        settings.t_invest_token,
        settings.sandbox_account_id,
        production_confirmed=not settings.is_sandbox and settings.allow_production_trading,
    ) as gateway:
        max_lots_arguments: dict[str, Any] = {
            "accountId": order.account_id,
            "instrumentId": verified.provider_id,
        }
        if money_price is not None:
            max_lots_arguments["price"] = {"value": str(money_price)}
        raw_max_lots = await gateway.call("invest_get_max_lots", max_lots_arguments)
        result = {
            "maxLots": _decode_mcp_result(raw_max_lots, "Проверка доступных лотов")
        }
        if order.direction == "ORDER_DIRECTION_SELL":
            raw_available = (mcp_data(result["maxLots"]).get("sellLimits") or {}).get("sellMaxLots")
            try:
                available = Decimal(str(raw_available))
                if not available.is_finite() or available < 0 or available != int(available):
                    raise ValueError()
            except (InvalidOperation, ValueError, TypeError, OverflowError):
                raise ValueError("Не удалось проверить доступные для продажи лоты. Заявка не отправлена.")
            if order.quantity > available:
                raise ValueError(f"Доступно к продаже {available:g} лот. Укажите меньшее количество и подготовьте заявку заново.")
        if order.order_type == "ORDER_TYPE_LIMIT":
            raw_price = await gateway.call(
                "invest_get_order_price", {**order.estimate_arguments(), "instrumentId": verified.provider_id,
                                          "price": {"value": str(money_price)}}
            )
            result["orderPrice"] = _decode_mcp_result(
                raw_price, "Расчёт стоимости заявки"
            )
        else:
            raw_book = await gateway.call(
                "invest_get_orderbook",
                {"instrumentId": verified.provider_id, "depth": 10},
            )
            result["orderBook"] = _decode_mcp_result(raw_book, "Проверка стакана")
            result["warning"] = (
                "Итоговая цена заранее не фиксируется и может измениться до исполнения."
            )
            # Ориентир суммы: тот же расчёт брокера, что у лимитной, по лучшей цене стакана сейчас.
            sell = order.direction == "ORDER_DIRECTION_SELL"
            levels = mcp_data(result["orderBook"]).get("bids" if sell else "asks") or []
            best = _book_price(levels[0]) if levels else None
            if best is not None and best > 0:
                money = best * verified.nominal / Decimal(100) if verified.nominal and verified.nominal > 0 else best
                try:
                    raw_price = await gateway.call("invest_get_order_price", {
                        "accountId": order.account_id, "instrumentId": verified.provider_id,
                        "quantity": order.quantity, "direction": order.direction,
                        "price": {"value": str(money)}})
                    result["orderPrice"] = _decode_mcp_result(raw_price, "Расчёт стоимости заявки")
                    result["orderPriceBasis"] = "best_book_price"
                except Exception:  # noqa: BLE001 — без ориентира заявку всё равно можно проверить по стакану
                    pass
    return result


# На сколько пунктов цена в стакане может уйти от цены, по которой клиент видел подборку, прежде чем мы откажемся покупать.
LIMIT_PRICE_TOLERANCE_PP = Decimal("1")


def _book_price(level: Any) -> Decimal | None:
    """Цена уровня стакана в пунктах: {"value": "99.5"} или {"units": 99, "nano": 5e8}."""

    price = level.get("price") if isinstance(level, dict) else None
    if isinstance(price, dict):
        if price.get("value") not in (None, ""):
            return Decimal(str(price["value"]))
        if "units" in price or "nano" in price:
            return Decimal(int(price.get("units") or 0)) + Decimal(int(price.get("nano") or 0)) / Decimal(10**9)
    if isinstance(price, (int, float, str)) and str(price).strip():
        return Decimal(str(price))
    return None


async def limit_price_for(settings: Settings, instrument_id: str, side: str, planned_pct: float | None = None,
                          step: float | None = None) -> Decimal:
    """Лимитная цена для заявки на реальном счёте, в пунктах.

    Покупка из корзины идёт по цене, которую клиент видел и подтвердил: заявка забирает все предложения
    не дороже неё, а биржа исполняет их по ценам продавцов, то есть не дороже подтверждённой. Если продавцы
    уже просят больше, заявка идёт по их лучшей цене, но не дальше LIMIT_PRICE_TOLERANCE_PP от подтверждённой;
    дальше не отправляем. Без цены из корзины покупка идёт по лучшему предложению, продажа — по лучшему спросу.
    """

    async with TInvestMCPGateway(
        settings.t_invest_mcp_url,
        settings.t_invest_token,
        settings.sandbox_account_id,
        production_confirmed=not settings.is_sandbox and settings.allow_production_trading,
    ) as gateway:
        raw = await gateway.call("invest_get_orderbook", {"instrumentId": instrument_id, "depth": 1})
    book = mcp_data(_decode_mcp_result(raw, "Проверка стакана"))
    levels = book.get("asks" if side == "buy" else "bids") or []
    price = _book_price(levels[0]) if levels else None
    if price is None or price <= 0:
        raise PermissionError("В стакане нет предложений по этой бумаге; заявка не отправлена"
                              if side == "buy" else "В стакане нет спроса на эту бумагу; заявка не отправлена")
    if side == "buy" and planned_pct is not None:
        planned = Decimal(str(planned_pct))
        if price > planned + LIMIT_PRICE_TOLERANCE_PP:
            raise PermissionError(f"Цена выросла до {price}% номинала вместо {planned_pct:g}%; заявка не отправлена")
        if step and step > 0:
            # Биржа принимает цену только кратной шагу; вниз, чтобы не выйти за подтверждённую.
            tick = Decimal(str(step))
            planned = (planned / tick).to_integral_value(rounding=ROUND_DOWN) * tick
        return max(price, planned)
    return price


async def submit_confirmed_order(settings: Settings, order: SandboxBuyOrder) -> dict[str, Any]:
    """Submit exactly one already-confirmed sandbox order.

    This function is called only by guarded UI/chat confirmation handlers and
    is never exposed as a raw model tool.
    """

    _require_trading(settings)
    if order.status != "submitting":
        raise PermissionError("Заявка не была подтверждена пользователем")
    # Реальный счёт принимает те же типы заявок, что и песочница, без потолка суммы. Защита в другом:
    # отдельный токен, владелец счёта и ручное подтверждение каждой заявки.
    async with TInvestMCPGateway(
        settings.t_invest_mcp_url,
        settings.t_invest_token,
        settings.sandbox_account_id,
        production_confirmed=not settings.is_sandbox and settings.allow_production_trading,
    ) as gateway:
        with account_mutation(settings, settings.sandbox_account_id):
            raw = await gateway.call_confirmed_trade("invest_create_order", order.mcp_arguments())
    return _decode_mcp_result(raw, "Отправка заявки")


async def list_active_orders(settings: Settings) -> dict[str, Any]:
    _require_trading(settings)
    # Compact MCP responses can omit the instrument identifier. The read-only
    # REST representation retains it, including orders placed outside our app.
    from .portfolio_view import _account_read
    return await _account_read(settings, "GetSandboxOrders", {"accountId": settings.sandbox_account_id})


async def list_stop_orders(settings: Settings) -> dict[str, Any]:
    """Активные отложенные заявки счёта (стоп-лимит, стоп-маркет, тейк-профит). Только чтение.

    В учебном контуре отложенных заявок нет.
    """

    _require_trading(settings)
    if settings.is_sandbox:
        return {"stopOrders": []}
    from .invest_read import read
    return await read(settings, "StopOrdersService", "GetStopOrders",
                      {"accountId": settings.sandbox_account_id, "status": "STOP_ORDER_STATUS_ACTIVE"})


async def cancel_confirmed_stop_order(settings: Settings, stop_order_id: str) -> dict[str, Any]:
    _require_trading(settings)
    async with TInvestMCPGateway(
        settings.t_invest_mcp_url,
        settings.t_invest_token,
        settings.sandbox_account_id,
        production_confirmed=not settings.is_sandbox and settings.allow_production_trading,
    ) as gateway:
        with account_mutation(settings, settings.sandbox_account_id):
            raw = await gateway.call_confirmed_trade(
                "invest_cancel_stoporder",
                {"accountId": settings.sandbox_account_id, "stopOrderId": stop_order_id},
            )
    return _decode_mcp_result(raw, "Отмена отложенной заявки")


async def get_order_state(settings: Settings, order_id: str) -> dict[str, Any]:
    _require_trading(settings)
    async with TInvestMCPGateway(
        settings.t_invest_mcp_url,
        settings.t_invest_token,
        settings.sandbox_account_id,
        production_confirmed=not settings.is_sandbox and settings.allow_production_trading,
    ) as gateway:
        raw = await gateway.call(
            "invest_get_order_state",
            {
                "accountId": settings.sandbox_account_id,
                "orderId": order_id,
                "priceType": "PRICE_TYPE_POINT",
                "responseView": ["FULL"],
            },
        )
    return _decode_mcp_result(raw, "Получение статуса заявки")


async def cancel_confirmed_order(settings: Settings, order_id: str) -> dict[str, Any]:
    _require_trading(settings)
    async with TInvestMCPGateway(
        settings.t_invest_mcp_url,
        settings.t_invest_token,
        settings.sandbox_account_id,
        production_confirmed=not settings.is_sandbox and settings.allow_production_trading,
    ) as gateway:
        with account_mutation(settings, settings.sandbox_account_id):
            raw = await gateway.call_confirmed_trade(
                "invest_cancel_order",
                {"accountId": settings.sandbox_account_id, "orderId": order_id},
            )
    return _decode_mcp_result(raw, "Отмена заявки")


async def replace_confirmed_order(
    settings: Settings,
    order_id: str,
    quantity: int,
    price: str,
    price_type: str,
) -> dict[str, Any]:
    _require_trading(settings)
    async with TInvestMCPGateway(
        settings.t_invest_mcp_url,
        settings.t_invest_token,
        settings.sandbox_account_id,
        production_confirmed=not settings.is_sandbox and settings.allow_production_trading,
    ) as gateway:
        with account_mutation(settings, settings.sandbox_account_id):
            raw = await gateway.call_confirmed_trade(
                "invest_replace_order",
                {
                    "accountId": settings.sandbox_account_id,
                    "orderId": order_id,
                    "quantity": quantity,
                    "price": {"value": price},
                    "priceType": price_type,
                    "confirmMarginTrade": False,
                    "idempotencyKey": str(uuid4()),
                },
            )
    return _decode_mcp_result(raw, "Изменение заявки")

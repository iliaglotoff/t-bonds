from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Literal
from uuid import uuid4

from pydantic import BaseModel, Field, ValidationError, field_validator, model_validator


OrderType = Literal[
    "ORDER_TYPE_LIMIT",
    "ORDER_TYPE_BESTPRICE",
    "ORDER_TYPE_MARKET",
]
OrderDirection = Literal["ORDER_DIRECTION_BUY", "ORDER_DIRECTION_SELL"]
TimeInForce = Literal[
    "TIME_IN_FORCE_DAY",
    "TIME_IN_FORCE_FILL_AND_KILL",
    "TIME_IN_FORCE_FILL_OR_KILL",
]


def order_validation_message(error: Exception) -> str:
    """Turn internal order validation details into a short user-facing message."""

    if isinstance(error, ValidationError):
        fields = {
            str(item)
            for issue in error.errors()
            for item in issue.get("loc", ())
        }
        if "instrument_id" in fields:
            return "Укажите тикер и режим торгов, например SU26241RMFS8_TQOB."
        if "quantity" in fields:
            return "Укажите количество лотов от 1 и больше."
        if "price" in fields:
            return "Укажите корректную положительную цену."
        if "account_id" in fields:
            return "Сначала выберите счёт."
        if "instrument_name" in fields:
            return "Укажите название облигации."
    return "Проверьте тикер, количество, режим и цену заявки."


class SandboxBuyOrder(BaseModel):
    """A buy or sell proposal that requires a matching human confirmation."""

    request_id: str = Field(default_factory=lambda: str(uuid4()))
    account_id: str = Field(min_length=1, max_length=128)
    instrument_id: str = Field(min_length=3, max_length=128)
    instrument_name: str = Field(default="Облигация", min_length=1, max_length=256)
    quantity: int = Field(ge=1, le=1_000_000)
    direction: OrderDirection = "ORDER_DIRECTION_BUY"
    order_type: OrderType = "ORDER_TYPE_LIMIT"
    price: Decimal | None = Field(default=None, gt=0, max_digits=20, decimal_places=9)
    price_type: Literal["PRICE_TYPE_CURRENCY", "PRICE_TYPE_POINT"] = "PRICE_TYPE_CURRENCY"
    time_in_force: TimeInForce = "TIME_IN_FORCE_DAY"
    rationale: str = Field(min_length=1, max_length=1000)
    status: Literal["pending", "submitting", "submitted", "failed", "cancelled"] = "pending"
    # Контур, в котором подготовлена заявка: в другом контуре её подтвердить нельзя.
    environment: Literal["sandbox", "production"] = "sandbox"
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    updated_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    result: dict | None = None

    @property
    def confirmation_code(self) -> str:
        return self.request_id.split("-", 1)[0].upper()

    @field_validator("account_id", "instrument_id")
    @classmethod
    def reject_control_characters(cls, value: str) -> str:
        value = value.strip()
        if not value or any(ord(char) < 32 for char in value):
            raise ValueError("Недопустимый идентификатор")
        return value

    @model_validator(mode="after")
    def validate_price_mode(self) -> "SandboxBuyOrder":
        if self.order_type == "ORDER_TYPE_LIMIT" and self.price is None:
            raise ValueError("Для лимитной заявки укажите цену")
        if self.order_type != "ORDER_TYPE_LIMIT" and self.price is not None:
            raise ValueError("Цена задаётся только для лимитной заявки")
        return self

    def mcp_arguments(self) -> dict:
        arguments = {
            "accountId": self.account_id,
            "instrumentId": self.instrument_id,
            "quantity": self.quantity,
            "direction": self.direction,
            "orderType": self.order_type,
            "confirmMarginTrade": False,
        }
        if self.order_type == "ORDER_TYPE_LIMIT":
            arguments.update(
                {
                    "price": {"value": str(self.price)},
                    "priceType": self.price_type,
                    "timeInForce": self.time_in_force,
                }
            )
        return arguments

    def estimate_arguments(self) -> dict:
        if self.order_type != "ORDER_TYPE_LIMIT" or self.price is None:
            raise ValueError("Точный предварительный расчёт доступен только для лимитной заявки")
        return {
            "accountId": self.account_id,
            "instrumentId": self.instrument_id,
            "quantity": self.quantity,
            "direction": self.direction,
            "price": {"value": str(self.price)},
        }


class OrderProposalStore:
    def __init__(self, path: Path, audit_path: Path | None = None) -> None:
        self.path = path
        self.audit_path = audit_path

    def get(self) -> SandboxBuyOrder | None:
        if not self.path.exists():
            return None
        return SandboxBuyOrder.model_validate_json(self.path.read_text("utf-8"))

    def save_pending(self, payload: dict) -> SandboxBuyOrder:
        order = SandboxBuyOrder.model_validate(
            {
                **payload,
                "request_id": str(uuid4()),
                "status": "pending",
                "created_at": datetime.now(timezone.utc),
                "updated_at": datetime.now(timezone.utc),
                "result": None,
            }
        )
        self._write(order)
        self._audit("proposal_created", order)
        return order

    def transition(
        self,
        request_id: str,
        status: Literal["submitting", "submitted", "failed", "cancelled"],
        result: dict | None = None,
    ) -> SandboxBuyOrder:
        order = self.get()
        if order is None or order.request_id != request_id:
            raise ValueError("Предложение заявки изменилось или больше не существует")
        allowed = {
            "pending": {"submitting", "cancelled"},
            "submitting": {"submitted", "failed"},
            "failed": {"submitting", "cancelled"},
        }
        if status not in allowed.get(order.status, set()):
            raise ValueError(f"Недопустимый переход заявки: {order.status} → {status}")
        updated = order.model_copy(
            update={
                "status": status,
                "updated_at": datetime.now(timezone.utc),
                "result": result,
            }
        )
        self._write(updated)
        self._audit(f"proposal_{status}", updated)
        return updated

    def mark_withdrawn(self, exchange_id: str) -> SandboxBuyOrder | None:
        """Клиент снял на бирже уже отправленную заявку: статус «отправлена» остаётся, карточка показывает снятие."""

        from .trading import exchange_order_id

        order = self.get()
        if (order is None or order.status != "submitted" or not exchange_id
                or exchange_order_id(order.result) != exchange_id):
            return None
        updated = order.model_copy(update={"updated_at": datetime.now(timezone.utc),
                                           "result": {**(order.result or {}), "withdrawn": True}})
        self._write(updated)
        self._audit("proposal_withdrawn", updated)
        return updated

    def history(self, limit: int = 50) -> list[SandboxBuyOrder]:
        """Return the latest persisted state of each proposal, newest first."""

        latest: dict[str, SandboxBuyOrder] = {}
        if self.audit_path is not None and self.audit_path.exists():
            for line in self.audit_path.read_text("utf-8").splitlines():
                if not line.strip():
                    continue
                try:
                    record = json.loads(line)
                    order = SandboxBuyOrder.model_validate(record["order"])
                except (json.JSONDecodeError, KeyError, ValueError):
                    continue
                latest[order.request_id] = order
        current = self.get()
        if current is not None:
            latest[current.request_id] = current
        return sorted(latest.values(), key=lambda item: item.updated_at, reverse=True)[:limit]

    def _write(self, order: SandboxBuyOrder) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(
            json.dumps(order.model_dump(mode="json"), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    def _audit(self, event: str, order: SandboxBuyOrder) -> None:
        if self.audit_path is None:
            return
        self.audit_path.parent.mkdir(parents=True, exist_ok=True)
        record = {
            "event": event,
            "at": datetime.now(timezone.utc).isoformat(),
            "order": order.model_dump(mode="json"),
        }
        with self.audit_path.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(record, ensure_ascii=False) + "\n")


TRADE_CONFIRMATION_RE = re.compile(
    r"^\s*подтверждаю\s+(?:заявку|покупку|продажу)\s+([0-9a-f]{8})\s*[.!]?\s*$",
    re.IGNORECASE,
)


def extract_trade_confirmation_code(text: str) -> str | None:
    """Extract a confirmation code only from an exact, explicit user command."""

    match = TRADE_CONFIRMATION_RE.fullmatch(text)
    return match.group(1).upper() if match else None

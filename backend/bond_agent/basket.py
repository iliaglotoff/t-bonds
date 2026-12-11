"""Корзина заявок: портфель, который агент собрал и который клиент подтверждает одной кнопкой."""

from __future__ import annotations

import fcntl
import json
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal
from uuid import uuid4

from pydantic import BaseModel, Field

BasketStatus = Literal["pending", "submitting", "submitted", "partial", "failed", "cancelled"]


class BasketLeg(BaseModel):
    instrument_id: str
    name: str
    isin: str = ""
    rating: str = ""
    rating_date: str = ""
    yield_pct: float | None = None  # None — T‑Invest не дал надёжной доходности (флоатер, нет сделок)
    price_pct: float
    # Шаг цены бумаги на бирже, % номинала: лимитная цена должна быть кратна ему.
    price_step: float | None = None
    # Цена лимитной заявки, % номинала, когда клиент покупает не «по рынку».
    limit_price_pct: float | None = None
    maturity: str = ""
    call_date: str | None = None
    quantity: int = Field(ge=1)
    lots: int = Field(ge=1)
    amount_rub: float
    status: Literal["pending", "submitted", "failed"] = "pending"
    message: str | None = None
    order_id: str | None = None
    logo: str | None = None  # имя файла логотипа эмитента на CDN T‑Invest
    logo_color: str | None = None


class Basket(BaseModel):
    request_id: str = Field(default_factory=lambda: str(uuid4()))
    account_id: str
    title: str
    status: BasketStatus = "pending"
    budget_rub: float
    cash_rub: float
    total_rub: float
    cash_left_rub: float
    avg_yield_pct: float | None = None
    legs: list[BasketLeg]
    warnings: list[str] = []
    # Сколько добавить на счёт, чтобы набрать минимум выпусков профиля; None — дело не в деньгах.
    top_up_rub: float | None = None
    # Контур, в котором собран портфель: в другом контуре его отправить нельзя.
    environment: Literal["sandbox", "production"] = "sandbox"
    # None marks a legacy basket whose execution mode was never shown.
    order_type: Literal["ORDER_TYPE_MARKET", "ORDER_TYPE_LIMIT"] | None = None
    # Способ покупки из профиля клиента на момент сборки.
    price_policy: Literal["market", "week_vwap"] = "market"
    # Internals only. Older baskets have no revision and are rebuilt when a profile exists.
    profile_revision: datetime | None = Field(default=None, repr=False)
    strict_profile: bool = False
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    updated_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


def prepare_execution(basket: Basket, *, sandbox: bool) -> str:
    """Freeze the execution mode before the customer sees a confirmation card."""
    basket.environment = "sandbox" if sandbox else "production"
    weekly = basket.price_policy == "week_vwap"
    basket.order_type = "ORDER_TYPE_LIMIT" if weekly else "ORDER_TYPE_MARKET"
    if weekly:
        prices = "; ".join(f"{leg.name}: {format(leg.limit_price_pct or leg.price_pct, 'g').replace('.', ',')}% номинала" for leg in basket.legs)
        return (f"\n\nЛимитные заявки не дороже средневзвешенной цены за неделю: {prices}. "
                "НКД и комиссия учитываются отдельно. Заявка действует до конца торгового дня; "
                "что не исполнится по этой цене, агент предложит купить по рынку — после вашего подтверждения.")
    return ""


class BasketStore:
    def __init__(self, path: Path, audit_path: Path | None = None) -> None:
        self.path = path
        self.audit_path = audit_path

    def get(self) -> Basket | None:
        if not self.path.exists():
            return None
        return Basket.model_validate_json(self.path.read_text("utf-8"))

    @contextmanager
    def _locked(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.with_suffix(".lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            yield

    def transition(self, request_id: str, status: BasketStatus, event: str, *, only_pending: bool = False) -> Basket:
        with self._locked():
            basket = self.get()
            allowed = {"pending"} if only_pending else {"pending", "partial", "failed"}
            if basket is None or basket.request_id != request_id or basket.status not in allowed:
                raise ValueError("Корзина изменилась или уже отправляется. Обновите данные.")
            basket.status = status
            return self._save(basket, event)

    def save(self, basket: Basket, event: str = "basket_saved") -> Basket:
        with self._locked():
            current = self.get()
            if current is not None and event == "basket_brands":
                if current.updated_at != basket.updated_at or current.status == "submitting":
                    return current
            if current is not None and current.status == "submitting" and event not in {"basket_leg", "basket_done"}:
                raise ValueError("Предыдущая корзина ещё отправляется. Дождитесь результата.")
            return self._save(basket, event)

    def _save(self, basket: Basket, event: str) -> Basket:
        basket.updated_at = datetime.now(timezone.utc)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(basket.model_dump_json(indent=2), "utf-8")
        tmp.replace(self.path)
        if self.audit_path is not None:
            self.audit_path.parent.mkdir(parents=True, exist_ok=True)
            with self.audit_path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps({"event": event, "at": basket.updated_at.isoformat(),
                                     "request_id": basket.request_id, "status": basket.status,
                                     "legs": [[l.instrument_id, l.lots, l.status] for l in basket.legs]},
                                    ensure_ascii=False) + "\n")
        return basket

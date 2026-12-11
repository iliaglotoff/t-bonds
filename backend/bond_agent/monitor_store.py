"""Лента агента: события мониторинга портфеля и их хранение.

Событие — находка сверки счёта с профилем клиента: информационная (оферта, погашение) или
с набором сделок, который клиент подтверждает кнопкой. Файл свой у каждого пользователя,
события привязаны к счёту. Правила ленты:

- на один предмет (вид события + то, о чём оно) — не больше одного открытого события;
- открытое событие, условие которого больше не выполняется, из ленты убирается;
- отклонённое клиентом не появляется снова 7 дней;
- после отправки заявок то же предложение не повторяется час — заявкам нужно время исполниться.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from typing import Literal
from uuid import uuid4

from pydantic import BaseModel, Field

from .rebalance_summary import readable

EventKind = Literal["issuer_limit", "rating", "yield", "offer", "maturity", "cash", "gov_share", "deadline", "rebalance", "credit_radar",
                    "limit_unfilled"]
EventStatus = Literal["new", "info", "confirmed", "partial", "failed", "dismissed"]

REFRESHABLE = frozenset({"new", "info"})                    # ждут клиента: можно обновить числа или убрать
OPEN = frozenset({"new", "info", "partial", "failed"})      # пока такое событие есть, второе не создаём
SPENT_KINDS = frozenset({"cash", "gov_share"})              # предложения на свободные деньги счёта
CONFIRMABLE = frozenset({"new", "partial", "failed"})
DISMISS_QUIET = timedelta(days=7)
CONFIRM_QUIET = timedelta(hours=1)
FEED_LIMIT = 50
STORE_LIMIT = 200

# События, по которым прямо сейчас отправляются заявки: сверка их не трогает, второе подтверждение не проходит.
_in_flight: set[str] = set()


def utc_now() -> datetime:
    return datetime.now(timezone.utc).replace(microsecond=0)


def iso_utc(value: datetime) -> str:
    """ISO-8601 в UTC без долей секунды: «2026-11-17T10:00:00Z»."""
    return value.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class EventInstrument(BaseModel):
    name: str
    logo: str | None = None
    logo_color: str | None = None


class EventFact(BaseModel):
    """Один факт события строкой «что — сколько»: клиент показывает их рядами вместо абзаца."""

    label: str
    value: str


def fact(label: str, value: str) -> EventFact:
    return EventFact(label=label, value=value)


class EventAction(BaseModel):
    side: Literal["sell", "buy"]
    name: str
    instrument_id: str
    quantity: int = Field(ge=1)          # штук — для клиента
    amount_rub: float
    logo: str | None = None
    logo_color: str | None = None
    status: Literal["pending", "submitted", "failed"] = "pending"
    message: str | None = None
    lots: int = Field(ge=1)              # лотов — для заявки; клиенту не отдаём
    order_id: str | None = None
    limit_price_pct: Decimal | None = Field(default=None, gt=0)  # frozen private execution limit

    def public(self) -> dict:
        return self.model_dump(mode="json", exclude={"lots", "order_id", "limit_price_pct"})


class MonitorEvent(BaseModel):
    id: str = Field(default_factory=lambda: uuid4().hex)
    created_at: datetime = Field(default_factory=utc_now)
    kind: EventKind
    title: str
    text: str
    status: EventStatus
    instruments: list[EventInstrument] = []
    actions: list[EventAction] = []
    facts: list[EventFact] = []
    source_title: str | None = None      # откуда новость: название издания
    source_url: str | None = None        # и ссылка на публикацию
    # Служебное, клиенту не отдаём.
    account_id: str
    subject: str
    basis: float | None = None           # сумма, от которой собрано предложение покупки
    updated_at: datetime = Field(default_factory=utc_now)
    source_event_ids: list[str] = []
    portfolio_signature: str | None = None
    environment: str | None = None
    before_cash: float | None = None
    before_max_issuer_pct: float | None = None
    execution_expires_at: datetime | None = None  # quote deadline; private, not part of v1 DTO

    @property
    def total_sell_rub(self) -> float:
        return round(float(sum(a.amount_rub for a in self.actions if a.side == "sell")), 2)

    @property
    def total_buy_rub(self) -> float:
        return round(float(sum(a.amount_rub for a in self.actions if a.side == "buy")), 2)

    def public(self) -> dict:
        """Событие в том виде, в каком его читает мобильный клиент."""
        return {
            "id": self.id, "created_at": iso_utc(self.created_at), "kind": self.kind,
            "title": self.title, "text": readable(self.text), "status": self.status,
            "instruments": [i.model_dump(mode="json") for i in self.instruments],
            "actions": [a.public() for a in self.actions],
            "total_sell_rub": self.total_sell_rub, "total_buy_rub": self.total_buy_rub,
            "facts": [f.model_dump(mode="json") for f in self.facts],
            "source_title": self.source_title, "source_url": self.source_url,
        }


@dataclass
class Finding:
    """Результат одной проверки: что нашли и что предлагаем. Событием становится в хранилище."""

    kind: str
    subject: str
    title: str = ""
    text: str = ""
    instruments: list[EventInstrument] = field(default_factory=list)
    actions: list[EventAction] = field(default_factory=list)
    basis: float | None = None
    # Условие выполняется, но предложение пересобирать не нужно: открытое событие остаётся как есть.
    keep: bool = False
    # Факты события строками и источник новости: то, что в тексте стояло абзацем.
    facts: list[EventFact] = field(default_factory=list)
    source_title: str | None = None
    source_url: str | None = None


class MonitorState(BaseModel):
    events: list[MonitorEvent] = []
    checked_at: dict[str, datetime] = {}


class MonitorStore:
    def __init__(self, path: Path, audit_path: Path | None = None) -> None:
        self.path = path
        self.audit_path = audit_path

    def _load(self) -> MonitorState:
        if not self.path.exists():
            return MonitorState()
        try:
            return MonitorState.model_validate_json(self.path.read_text("utf-8"))
        except ValueError:  # повреждённый файл — начинаем ленту заново, сверка её восстановит
            logging.getLogger(__name__).warning("Monitor store is unreadable, starting empty")
            return MonitorState()

    def _save(self, state: MonitorState) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(state.model_dump_json(indent=2), "utf-8")
        tmp.replace(self.path)

    def _audit(self, name: str, event: MonitorEvent) -> None:
        if self.audit_path is None:
            return
        self.audit_path.parent.mkdir(parents=True, exist_ok=True)
        with self.audit_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps({
                "event": name, "at": iso_utc(event.updated_at), "monitor_event_id": event.id,
                "account_id": event.account_id, "kind": event.kind, "status": event.status,
                "actions": [[a.side, a.instrument_id, a.lots, a.status, a.order_id] for a in event.actions],
            }, ensure_ascii=False) + "\n")

    # ---------- чтение ----------

    def feed(self, account_id: str) -> dict:
        """Лента счёта: новые сверху, без отклонённых клиентом."""
        state = self._load()
        events = [e for e in state.events if e.account_id == account_id and e.status != "dismissed"]
        events.sort(key=lambda e: e.created_at, reverse=True)
        checked = state.checked_at.get(account_id)
        return {"events": [e.public() for e in events[:FEED_LIMIT]],
                "checked_at": iso_utc(checked) if checked else None,
                "new_count": sum(e.status == "new" for e in events)}

    def get(self, account_id: str, event_id: str) -> MonitorEvent | None:
        return next((e for e in self._load().events if e.id == event_id and e.account_id == account_id), None)

    def checked_at(self, account_id: str) -> datetime | None:
        return self._load().checked_at.get(account_id)

    def open_events(self, account_id: str) -> dict[tuple[str, str], MonitorEvent]:
        return {(e.kind, e.subject): e for e in self._load().events
                if e.account_id == account_id and e.status in OPEN}

    def known(self, account_id: str) -> set[tuple[str, str]]:
        """Все предложения счёта в любом статусе: чтобы разовое предложение не появлялось второй раз."""
        return {(e.kind, e.subject) for e in self._load().events if e.account_id == account_id}

    # ---------- запись ----------

    def reconcile(self, account_id: str, findings: list[Finding], complete: set[str] | frozenset[str],
                  now: datetime | None = None) -> None:
        """Сводит находки сверки с лентой счёта.

        complete — виды проверок, которые отработали полностью: только по ним отсутствие находки
        значит, что условие больше не выполняется. Проверка, которой не хватило данных, ленту не трогает.
        """

        now = now or utc_now()
        state = self._load()
        mine = [e for e in state.events if e.account_id == account_id]
        seen: set[tuple[str, str]] = set()
        for finding in findings:
            key = (finding.kind, finding.subject)
            seen.add(key)
            same = [e for e in mine if (e.kind, e.subject) == key]
            current = next((e for e in same if e.status in OPEN), None)
            if current is not None:
                if current.status in REFRESHABLE and current.id not in _in_flight and not finding.keep:
                    self._refresh(current, finding, now)
                continue
            if finding.keep:
                continue
            if any(e.status == "dismissed" and now - e.updated_at < DISMISS_QUIET for e in same):
                continue
            if any(e.status == "confirmed" and now - e.updated_at < CONFIRM_QUIET for e in same):
                continue
            created = MonitorEvent(
                kind=finding.kind, title=finding.title, text=finding.text,  # type: ignore[arg-type]
                status="new" if finding.actions else "info", instruments=finding.instruments,
                actions=finding.actions, account_id=account_id, subject=finding.subject, basis=finding.basis,
                facts=finding.facts, source_title=finding.source_title, source_url=finding.source_url,
                created_at=now, updated_at=now,
            )
            state.events.append(created)
            mine.append(created)
        # Условие больше не выполняется — событие, которое ещё ждало клиента, убираем.
        state.events = [
            e for e in state.events
            if not (e.account_id == account_id and e.status in REFRESHABLE and e.kind in complete
                    and (e.kind, e.subject) not in seen and e.id not in _in_flight)
        ]
        state.checked_at[account_id] = now
        self._save(self._trim(state, now))

    @staticmethod
    def _refresh(event: MonitorEvent, finding: Finding, now: datetime) -> None:
        before = (event.title, event.text, event.status, [a.public() for a in event.actions])
        event.title, event.text = finding.title, finding.text
        event.instruments, event.actions, event.basis = finding.instruments, finding.actions, finding.basis
        event.facts, event.source_title, event.source_url = finding.facts, finding.source_title, finding.source_url
        event.status = "new" if finding.actions else "info"
        if before != (event.title, event.text, event.status, [a.public() for a in event.actions]):
            event.updated_at = now

    @staticmethod
    def _trim(state: MonitorState, now: datetime) -> MonitorState:
        # Отклонённые нужны, только пока действует пауза; дальше — лишь последние события.
        state.events = [e for e in state.events
                        if not (e.status == "dismissed" and now - e.updated_at >= DISMISS_QUIET)]
        if len(state.events) > STORE_LIMIT:
            closed = sorted((e for e in state.events if e.status not in OPEN), key=lambda e: e.updated_at)
            drop = {e.id for e in closed[:len(state.events) - STORE_LIMIT]}
            state.events = [e for e in state.events if e.id not in drop]
        return state

    def group_rebalance(self, event: MonitorEvent) -> None:
        """Atomically replace executable source cards with one chat plan."""
        state = self._load()
        if any(e.kind == "rebalance" and e.account_id == event.account_id and e.status in OPEN for e in state.events):
            raise ValueError("Для счёта уже подготовлен план сделок. Откройте его или отмените перед новым расчётом.")
        sources = [e for e in state.events if e.id in event.source_event_ids and e.account_id == event.account_id]
        if len(sources) != len(event.source_event_ids) or any(e.status != "new" or in_flight(e.id) for e in sources):
            raise ValueError("Предложения изменились. Подготовьте новый план ребалансировки.")
        for source in sources:
            source.status, source.updated_at = "dismissed", utc_now()
        state.events.append(event)
        self._save(state)
        self._audit("rebalance_prepared", event)

    def drop_spent(self, account_id: str, kinds: frozenset[str] = SPENT_KINDS) -> int:
        """Убирает ждущие клиента предложения потратить свободные деньги: клиент их только что потратил сам.

        После покупки портфеля в ленте оставалось «Свободно 11 985 ₽ — предлагаю купить…» по деньгам, которых
        на счёте уже нет (ручной тест 3 декабря 2026). Если деньги действительно остались, следующая сверка
        предложит их заново по свежему остатку. Событие, которое сейчас отправляется, не трогаем.
        """

        state = self._load()
        keep = [e for e in state.events
                if not (e.account_id == account_id and e.kind in kinds and e.status in REFRESHABLE
                        and e.id not in _in_flight)]
        dropped = len(state.events) - len(keep)
        if dropped:
            state.events = keep
            self._save(state)
        return dropped

    def save_event(self, event: MonitorEvent, audit: str | None = None) -> MonitorEvent:
        """Сохраняет изменённое событие (статусы заявок, отклонение) на его месте в ленте."""
        event.updated_at = utc_now()
        state = self._load()
        state.events = [event if e.id == event.id else e for e in state.events]
        self._save(state)
        if audit:
            self._audit(audit, event)
        return event


def claim(event_id: str) -> bool:
    """Занимает событие на время отправки заявок; False — его уже отправляют."""
    if event_id in _in_flight:
        return False
    _in_flight.add(event_id)
    return True


def release(event_id: str) -> None:
    _in_flight.discard(event_id)


def in_flight(event_id: str) -> bool:
    return event_id in _in_flight

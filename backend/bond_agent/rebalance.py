"""Chat rebalance plans reuse the monitored, explicitly confirmed trading path."""
from __future__ import annotations

import hashlib
import asyncio
import json
import re
from datetime import timedelta
from decimal import Decimal
from weakref import WeakValueDictionary

from .config import Settings
from .declaration import DeclarationStore
from .monitor import Account, fit_legs, read_account, _reserved_by_basket
from .monitor_store import MonitorEvent, MonitorStore, fact, utc_now
from .rebalance_policy import POLICY_VERSION, make_rebalance_decision
from .rebalance_summary import NOT_GUARANTEED, NOT_REFRESHED, money, portfolio_lines, sent_line
from .rebalance_sources import RebalanceDataUnavailable, load_rebalance_inputs, require_no_active_orders
from .security import is_advice_question, is_consultation_question

_plan_locks: WeakValueDictionary[str, asyncio.Lock] = WeakValueDictionary()


def is_rebalance_request(text: str) -> bool:
    return bool(re.search(r"ребаланс|перебаланс", text, re.I)
                and not re.search(r"\b(?:отмен\w*|сводк\w*|статус|итог\w*)\b|\bне\s+(?:дела\w*|проводи\w*|ребаланс\w*|перебаланс\w*|нуж\w*|хочу|надо)", text, re.I)
                and not is_advice_question(text) and not is_consultation_question(text))


def signature(settings: Settings, account: Account) -> str:
    profile = DeclarationStore(settings.declaration_path).get()
    payload = {"account": account.account_id, "sandbox": settings.is_sandbox,
               "cash": str(account.cash.quantize(Decimal("0.01"))),
               "positions": sorted((h.instrument_id, h.quantity) for h in account.holdings),
               "profile": profile.model_dump(mode="json", exclude={"updated_at"}) if profile else None}
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()


async def prepare_rebalance(settings: Settings) -> tuple[str, dict | None]:
    key = f"{settings.monitor_path}:{settings.sandbox_account_id}"
    lock = _plan_locks.get(key)
    if lock is None:
        lock = _plan_locks[key] = asyncio.Lock()
    async with lock:
        return await _prepare_rebalance(settings)


async def _prepare_rebalance(settings: Settings) -> tuple[str, dict | None]:
    account_id = settings.sandbox_account_id
    if not account_id:
        return "Сначала выберите счёт в профиле.", None
    profile = DeclarationStore(settings.declaration_path).get()
    if profile is None or not profile.confirmed:
        return "Сначала заполните и подтвердите инвестиционный профиль. Затем я подготовлю ребалансировку.", None
    account = await read_account(settings, account_id)
    if not account.complete:
        return "Не удалось проверить все позиции. План ребалансировки не подготовлен — повторите после обновления счёта.", None
    store = MonitorStore(settings.monitor_path, settings.order_audit_path)
    stamp = signature(settings, account)
    for event in store.open_events(account_id).values():
        if event.kind != "rebalance":
            continue
        if event.subject == "sale_all":
            return "На счёте уже есть план продажи. Подтвердите или отмените его перед новой ребалансировкой.", {"account_id": account_id, "event": event.public()}
        if event.status != "new":
            return "Предыдущая ребалансировка требует проверки отправленных заявок. Автоматически повторять сделки не буду.", {"account_id": account_id, "event": event.public()}
        if (event.subject == POLICY_VERSION and event.portfolio_signature == stamp
                and event.execution_expires_at and utc_now() < event.execution_expires_at
                and (utc_now() - event.created_at).total_seconds() < 300):
            return "План ребалансировки уже подготовлен. Проверьте сделки и подтвердите карточку.", {"account_id": account_id, "event": event.public()}
        event.status = "dismissed"
        store.save_event(event, "rebalance_stale")
        for source_id in event.source_event_ids:
            source = store.get(account_id, source_id)
            if source and source.status == "dismissed":
                source.status = "new"
                store.save_event(source, "rebalance_recheck")
    try:
        inputs = await load_rebalance_inputs(settings, account, profile)
    except RebalanceDataUnavailable as exc:
        return str(exc), None
    # Refresh the execution basis after the potentially slow market/rating check.
    account = await read_account(settings, account_id)
    if not account.complete or signature(settings, account) != stamp:
        return "Не удалось проверить весь счёт. План ребалансировки не подготовлен.", None
    decision = make_rebalance_decision(account, profile, inputs.bonds, reserved=inputs.reserved)
    decision.warnings.extend(inputs.warnings)
    if not decision.actions:
        return decision.explanation(account.total), None
    traded_ids = {a.instrument_id for a in decision.actions}
    expires = min(b.quoted_at + timedelta(seconds=300) for b in inputs.bonds
                  if b.instrument_id in traded_ids and b.quoted_at is not None)
    if expires <= utc_now():
        return "Котировки устарели во время расчёта. Повторите ребалансировку — заявки не подготовлены.", None
    held = {h.instrument_id: h.quantity for h in account.holdings}
    if (any(a.side == "sell" and a.quantity > held.get(a.instrument_id, 0) for a in decision.actions)
            or sum(Decimal(str(a.amount_rub)) for a in decision.actions if a.side == "buy") > account.cash):
        return "Счёт изменился во время проверки. Повторите запрос — сделки не подготовлены.", None
    # Replace conflicting unconfirmed monitoring suggestions with this one plan.
    fresh = [e for e in store.open_events(account_id).values() if e.status == "new" and e.actions
             and e.kind in {"issuer_limit", "rating", "yield", "gov_share", "cash"}]
    cash_text = money(account.cash)
    facts = [fact("Цель", decision.purpose),
             fact("Резерв", f"{money(decision.reserve_rub)} · расходы около {money(decision.estimated_cost_rub)}")]
    event = MonitorEvent(kind="rebalance", title="План ребалансировки", status="new", facts=facts,
                         account_id=account_id, subject=POLICY_VERSION, actions=decision.actions,
                         text=(f"{decision.explanation(account.total)}\n\nСвободно до сделок: {cash_text}. "
                               "Все заявки лимитные. Показанные лимиты после подтверждения не меняются; исполнение не гарантировано."),
                         source_event_ids=[e.id for e in fresh],
                         portfolio_signature=signature(settings, account),
                         environment="sandbox" if settings.is_sandbox else "production", before_cash=float(account.cash),
                         execution_expires_at=expires,
                         before_max_issuer_pct=max((s["share_pct"] for s in account.shares() if not s["gov"]), default=0))
    # A source proposal must not remain independently executable alongside the
    # combined plan. It is archived with that plan's eventual outcome.
    try:
        store.group_rebalance(event)
    except ValueError as exc:
        return str(exc), None
    return "План готов. До подтверждения заявки не отправляются.", {"account_id": account_id, "event": event.public()}


async def validate_rebalance(settings: Settings, event: MonitorEvent) -> None:
    if event.kind != "rebalance":
        return
    if event.status != "new":
        raise ValueError("Проверьте отправленные заявки. Для оставшихся сделок нужен новый план.")
    if event.environment != ("sandbox" if settings.is_sandbox else "production"):
        raise ValueError("Режим счёта изменился. Подготовьте новый план ребалансировки.")
    if event.subject.startswith(("a-band-", "profile-band-")) and event.subject != POLICY_VERSION:
        raise ValueError("Правила расчёта обновились. Подготовьте новую ребалансировку.")
    if event.subject == POLICY_VERSION:
        if event.execution_expires_at is None or utc_now() >= event.execution_expires_at:
            raise ValueError("Котировки плана устарели. Подготовьте новую ребалансировку.")
        if any(a.limit_price_pct is None for a in event.actions):
            raise ValueError("В плане отсутствуют лимитные цены. Подготовьте новую ребалансировку.")
        try:
            await require_no_active_orders(settings, event.account_id)
        except RebalanceDataUnavailable as exc:
            raise ValueError(str(exc)) from exc
    account = await read_account(settings, event.account_id)
    if (not account.complete or signature(settings, account) != event.portfolio_signature
            or (utc_now() - event.created_at).total_seconds() > 300):
        raise ValueError("Счёт, профиль или котировки плана могли измениться. Подготовьте новую ребалансировку.")
    if event.subject == POLICY_VERSION:
        profile = DeclarationStore(settings.declaration_path).get()
        buys = [a for a in event.actions if a.side == "buy"]
        available = max(Decimal(0), account.cash - _reserved_by_basket(settings, event.account_id))
        fitted = fit_legs(buys, account, profile.max_issuer_share_pct, available / Decimal("1.0015"))
        if [(a.instrument_id, a.quantity) for a in fitted] != [(a.instrument_id, a.quantity) for a in buys]:
            raise ValueError("Доступные деньги или доли компаний изменились. Подготовьте новую ребалансировку.")


async def finish_rebalance(settings: Settings, event: MonitorEvent) -> None:
    if event.kind != "rebalance":
        return
    event.facts = []  # The outcome replaces the draft estimates.
    sent = [a for a in event.actions if a.status == "submitted"]
    event.text = sent_line(sum(a.side == "sell" for a in sent), sum(a.side == "buy" for a in sent), len(event.actions))
    try:
        account = await read_account(settings, event.account_id)
        share = max((s["share_pct"] for s in account.shares() if not s["gov"]), default=0)
        lines = portfolio_lines(event.before_cash, account.cash, len(account.holdings), event.before_max_issuer_pct, share)
        event.text += f"\n\n{lines}\n\n{NOT_GUARANTEED}"
    except Exception:
        event.text += f"\n\n{NOT_REFRESHED}"
    store = MonitorStore(settings.monitor_path, settings.order_audit_path)
    for source_id in event.source_event_ids:
        source = store.get(event.account_id, source_id)
        if source:
            source.status = "confirmed" if event.status == "confirmed" else "dismissed"
            store.save_event(source, "rebalance_source_done")

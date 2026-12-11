"""Пуш о предложении со сделками по боевому счёту владельца.

Фоновая сверка находит предложение, а этот модуль ставит в очередь доставки одно уведомление на каждое новое.
Пуш ничего не подтверждает: по нажатию приложение открывает предложение, заявки уходят только после
подтверждения клиента. В тексте пуша нет ни бумаг, ни сумм.

Запись в ``alert_events`` — только носитель пуша: в ленту она не попадает, клиенту отдаётся само предложение.
"""
from __future__ import annotations

import json

from .alerts import EVENT_RETENTION, AlertStore, notification_time
from .monitor_store import Finding, MonitorEvent
from .weekly.delivery import preferences

KIND = "trade_proposal"
MODE = "production"
REPEAT_QUIET = 86400  # то же предложение, собранное заново, не шлёт второй пуш раньше чем через сутки
TITLE = "Нужно ваше решение"
BODY = "Агент подготовил сделки. Откройте, чтобы посмотреть и подтвердить."


def subject(event: MonitorEvent) -> str:
    """Контур, вид и предмет предложения и номер его события в ленте."""
    return MODE + ":" + json.dumps([event.kind, event.subject, event.id], ensure_ascii=False)


def parse(value: str) -> tuple[str, str, str] | None:
    try:
        kind, about, event_id = json.loads(value.removeprefix(MODE + ":"))
    except (TypeError, ValueError):
        return None
    return (kind, about, event_id) if all(isinstance(v, str) for v in (kind, about, event_id)) else None


def sync(alerts: AlertStore, user_id: str, account_id: str, owner: str, events: list[MonitorEvent], now: float,
         *, notify: bool = True) -> int:
    """Сводит предложения счёта с очередью пушей. Возвращает, о скольких новых предложениях поставлен пуш.

    notify=False — клиент сам запросил сверку и уже видит предложение: пуш о нём не нужен ни сейчас, ни позже.
    """
    owner = owner.strip().lower()
    waiting = {e.id: e for e in events if e.account_id == account_id and e.status == "new" and e.actions}
    queued = 0
    with alerts.auth._connect() as db:
        db.execute("BEGIN IMMEDIATE")
        owned = owner and db.execute("""SELECT 1 FROM user_production_accounts a JOIN users u ON u.user_id=a.user_id
            WHERE a.user_id=? AND a.account_id=? AND u.is_active=1 AND lower(u.username)=?""",
                                     (user_id, account_id, owner)).fetchone()
        if not owned:
            return 0
        record = preferences(db, user_id, account_id, MODE)
        settings = json.loads(record["payload"]) if record else {}
        subscribed = all(settings.get(k) for k in ("enabled", "_activated", "push_enabled"))
        rows = db.execute("""SELECT id,subject,created_at,resolved FROM alert_events
            WHERE user_id=? AND account_id=? AND kind=? AND created_at>=?""",
                          (user_id, account_id, KIND, now - EVENT_RETENTION)).fetchall()
        known = [(row, parse(row["subject"])) for row in rows]
        # Предложение подтверждено, отклонено или условие исчезло: отложенный пуш о нём уже не нужен.
        for row, parsed in known:
            if not row["resolved"] and (parsed is None or parsed[2] not in waiting):
                db.execute("UPDATE alert_events SET resolved=1 WHERE id=?", (row["id"],))
        carried = {parsed[2] for _, parsed in known if parsed}
        for event in waiting.values():
            if event.id in carried:
                continue
            repeated = any(parsed and parsed[:2] == (event.kind, event.subject) and row["created_at"] > now - REPEAT_QUIET
                           for row, parsed in known)
            due = notification_time(settings, now) if notify and subscribed and not repeated else None
            alerts._insert(db, user_id, account_id, Finding(KIND, subject(event), TITLE, BODY), now, due)
            queued += due is not None
    return queued


def source_event(alerts: AlertStore, user_id: str, carrier_id: str, account_id: str, owner: str) -> str | None:
    """Номер предложения в ленте, о котором был пуш.

    Только владельцу боевого счёта и только по счёту, по которому пуш создан: после смены счёта пуш ничего не открывает.
    """
    owner = owner.strip().lower()
    if not owner or not account_id:
        return None
    with alerts.auth._connect() as db:
        row = db.execute("""SELECT e.subject FROM alert_events e JOIN users u ON u.user_id=e.user_id
            WHERE e.id=? AND e.user_id=? AND e.account_id=? AND e.kind=? AND e.resolved=0 AND e.dismissed_at=0
            AND u.is_active=1 AND lower(u.username)=? AND EXISTS
                (SELECT 1 FROM user_production_accounts a WHERE a.user_id=u.user_id AND a.account_id=e.account_id)""",
                         (carrier_id, user_id, account_id, KIND, owner)).fetchone()
    parsed = parse(row["subject"]) if row else None
    return parsed[2] if parsed else None

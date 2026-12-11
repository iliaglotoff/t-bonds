"""Durable sandbox alerts and per-device delivery in the application database."""
from __future__ import annotations

import hashlib
import json
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from uuid import uuid4
from zoneinfo import ZoneInfo

from .auth import AuthStore
from .monitor_store import Finding, iso_utc

TEST_DELAY = 20
CHECK_LEASE = 120
PUSH_LEASE = 45
EVENT_RETENTION = 30 * 86400
HEARTBEAT_TTL = 90


@dataclass(frozen=True)
class AccountCheck:
    user_id: str
    account_id: str
    revision: int
    lease: float
    last_success: float
    settings: dict


def notification_time(settings: dict, now: float) -> float:
    schedule = settings["schedule"]
    if not schedule["quiet_hours_enabled"]:
        return now
    zone = ZoneInfo(schedule["timezone"])
    current = datetime.fromtimestamp(now, zone)
    start = tuple(map(int, schedule["quiet_start"].split(":")))
    end = tuple(map(int, schedule["quiet_end"].split(":")))
    local = (current.hour, current.minute)
    overnight = start > end
    quiet = (local >= start or local < end) if overnight else start <= local < end
    if not quiet:
        return now
    until = current.replace(hour=end[0], minute=end[1], second=0, microsecond=0, fold=0)
    if overnight and local >= start:
        until += timedelta(days=1)
    return max(now, until.timestamp())


class AlertStore:
    def __init__(self, auth: AuthStore):
        self.auth = auth

    def heartbeat(self, push_ready: bool, now: float) -> None:
        with self.auth._connect() as db:
            db.execute("""INSERT INTO alert_worker_status VALUES ('sandbox', ?, ?)
                ON CONFLICT(name) DO UPDATE SET seen_at=excluded.seen_at,push_ready=excluded.push_ready""",
                       (now, int(push_ready)))

    def status(self, now: float | None = None) -> tuple[bool, bool]:
        with self.auth._connect() as db:
            row = db.execute("SELECT seen_at,push_ready FROM alert_worker_status WHERE name='sandbox'").fetchone()
        ready = bool(row and row["seen_at"] > (now if now is not None else time.time()) - HEARTBEAT_TTL)
        return ready, bool(ready and row["push_ready"])

    def prune(self, now: float) -> None:
        with self.auth._connect() as db:
            db.execute("DELETE FROM alert_events WHERE created_at < ?", (now - EVENT_RETENTION,))

    @staticmethod
    def _preferences(db, user_id: str, account_id: str):
        return db.execute("""SELECT st.payload,st.revision FROM user_state st
            JOIN users u ON u.user_id=st.user_id AND u.is_active=1
            JOIN user_sandbox_accounts a ON a.user_id=u.user_id
            WHERE a.account_id=? AND u.user_id=? AND st.name='monitoring-settings:sandbox:' || a.account_id""",
                          (account_id, user_id)).fetchone()

    def due_checks(self, now: float, limit: int = 3) -> list[AccountCheck]:
        with self.auth._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            rows = db.execute("""SELECT u.user_id,a.account_id,st.payload,st.revision,ch.last_success,st.updated_at
                FROM user_sandbox_accounts a
                JOIN users u ON u.user_id=a.user_id AND u.is_active=1
                JOIN user_state st ON st.user_id=u.user_id AND st.name='monitoring-settings:sandbox:' || a.account_id
                LEFT JOIN alert_checks ch ON ch.user_id=u.user_id AND ch.account_id=a.account_id
                WHERE coalesce(ch.lease_until,0)<=? AND
                    (coalesce(ch.due_at,0)<=? OR ch.revision<>st.revision)
                ORDER BY coalesce(ch.due_at,0),u.user_id,a.account_id""", (now, now)).fetchall()
            claims = []
            lease = now + CHECK_LEASE
            for row in rows:
                settings = json.loads(row["payload"])
                if not (settings.get("_activated") and settings.get("enabled")):
                    continue
                last_success = row["last_success"] or 0
                check = AccountCheck(row["user_id"], row["account_id"], row["revision"], lease,
                                     last_success or row["updated_at"], settings)
                db.execute("""INSERT INTO alert_checks VALUES (?,?,?,?,?,?)
                    ON CONFLICT(user_id,account_id) DO UPDATE SET revision=excluded.revision,lease_until=excluded.lease_until""",
                           (check.user_id, check.account_id, check.revision, 0, lease, last_success))
                claims.append(check)
                if len(claims) >= limit:
                    break
            return claims

    def finish_check(self, check: AccountCheck, findings: list[Finding], complete: set[str],
                     *, success: bool, now: float) -> None:
        with self.auth._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = self._preferences(db, check.user_id, check.account_id)
            lease = db.execute("SELECT lease_until FROM alert_checks WHERE user_id=? AND account_id=?",
                               (check.user_id, check.account_id)).fetchone()
            if not lease or lease["lease_until"] != check.lease:
                return
            active = row and row["revision"] == check.revision
            if active:
                self._reconcile(db, check, findings, complete, now)
            due = now + (check.settings["schedule"]["portfolio_minutes"] * 60 if success else 60)
            db.execute("""UPDATE alert_checks SET due_at=?,lease_until=0,last_success=CASE WHEN ? > 0 THEN ? ELSE last_success END
                WHERE user_id=? AND account_id=?""",
                       (due, int(success and bool(active)), now, check.user_id, check.account_id))

    def _reconcile(self, db, check: AccountCheck, findings: list[Finding], complete: set[str], now: float) -> None:
        previous = db.execute("""SELECT id,kind,subject,created_at,resolved,dismissed_at FROM alert_events
            WHERE user_id=? AND account_id=? AND created_at>=? AND kind<>'monitor_test'
            ORDER BY created_at DESC""", (check.user_id, check.account_id, now - EVENT_RETENTION)).fetchall()
        present = {(f.kind, f.subject) for f in findings}
        cooldown = check.settings["thresholds"]["cooldown_minutes"] * 60
        for finding in findings:
            same = [e for e in previous if (e["kind"], e["subject"]) == (finding.kind, finding.subject)]
            current = next((e for e in same if not e["resolved"] and not e["dismissed_at"]), None)
            if current:
                payload = self._payload(current["id"], finding, current["created_at"])
                db.execute("UPDATE alert_events SET payload=? WHERE id=?", (payload, current["id"]))
                continue
            if any(e["dismissed_at"] and e["dismissed_at"] > now - 7 * 86400 for e in same):
                continue
            notify = check.settings["push_enabled"] and not any(e["created_at"] > now - cooldown for e in same)
            self._insert(db, check.user_id, check.account_id, finding, now,
                         notification_time(check.settings, now) if notify else None)
        for event in previous:
            if not event["resolved"] and event["kind"] in complete and (event["kind"], event["subject"]) not in present:
                db.execute("UPDATE alert_events SET resolved=1 WHERE id=?", (event["id"],))

    @staticmethod
    def _payload(event_id: str, finding: Finding, now: float) -> str:
        return json.dumps({
            "id": event_id, "created_at": iso_utc(datetime.fromtimestamp(now, timezone.utc)),
            "kind": finding.kind, "title": finding.title, "text": finding.text, "status": "info",
            "instruments": [i.model_dump(mode="json") for i in finding.instruments],
            "actions": [], "total_buy_rub": 0.0, "total_sell_rub": 0.0,
            "facts": [f.model_dump(mode="json") for f in finding.facts],
            "source_title": finding.source_title, "source_url": finding.source_url,
        }, ensure_ascii=False)

    def _insert(self, db, user_id, account_id, finding, now, due, only_device=None) -> str:
        event_id = uuid4().hex
        db.execute("""INSERT INTO alert_events(id,user_id,account_id,kind,subject,created_at,payload)
            VALUES (?,?,?,?,?,?,?)""",
                   (event_id, user_id, account_id, finding.kind, finding.subject, now, self._payload(event_id, finding, now)))
        if due is not None:
            devices = db.execute("""SELECT d.id FROM push_devices d JOIN user_sessions s ON s.token_hash=d.session_hash
                WHERE d.user_id=? AND s.expires_at>? AND (CAST(? AS TEXT) IS NULL OR d.id=?)""",
                                 (user_id, now, only_device, only_device)).fetchall()
            for device in devices:
                db.execute("INSERT INTO alert_outbox(id,event_id,device_id,due_at) VALUES (?,?,?,?)",
                           (str(uuid4()), event_id, device["id"], due))
        return event_id

    def devices(self, user_id: str, bearer: str, installation: str, token: str | None, environment: str = "") -> None:
        with self.auth._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            if token is None:
                db.execute("DELETE FROM push_devices WHERE id=? AND user_id=?", (installation, user_id))
                return
            session_hash = hashlib.sha256(bearer.encode()).hexdigest()
            db.execute("DELETE FROM push_devices WHERE token=? AND environment=? AND id<>?",
                       (token, environment, installation))
            existing = db.execute("SELECT user_id,token,environment FROM push_devices WHERE id=?", (installation,)).fetchone()
            if existing and (existing["user_id"], existing["token"], existing["environment"]) != (user_id, token, environment):
                db.execute("DELETE FROM push_devices WHERE id=?", (installation,))
            db.execute("""INSERT INTO push_devices(id,user_id,session_hash,token,environment) VALUES (?,?,?,?,?)
                ON CONFLICT(id) DO UPDATE SET session_hash=excluded.session_hash""",
                       (installation, user_id, session_hash, token, environment))

    def test_alert(self, user_id: str, account_id: str, bearer: str, installation: str, now: float,
                   *, allow_development: bool) -> tuple[str, float]:
        with self.auth._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            device = db.execute("SELECT environment FROM push_devices WHERE id=? AND user_id=? AND session_hash=?",
                                (installation, user_id, hashlib.sha256(bearer.encode()).hexdigest())).fetchone()
            if not device:
                raise ValueError("Сначала разрешите push и дождитесь регистрации устройства.")
            if device["environment"] == "development" and not allow_development:
                raise ValueError("Сервер ожидает устройство со сборкой TestFlight или App Store.")
            if db.execute("""SELECT 1 FROM alert_events WHERE user_id=? AND kind='monitor_test' AND created_at>?""",
                          (user_id, now - 60)).fetchone():
                raise ValueError("Тест можно повторить через минуту.")
            due = now + TEST_DELAY
            event = Finding("monitor_test", "manual", "Тестовое уведомление песочницы",
                            "Проверка ленты и доставки push на это устройство.")
            return self._insert(db, user_id, account_id, event, now, due, installation), due

    def weekly_available(self) -> bool:
        with self.auth._connect() as db:
            row = db.execute("SELECT seen_at FROM alert_worker_status WHERE name='weekly'").fetchone()
        return bool(row and row["seen_at"] >= time.time() - 3600)

    def feed(self, user_id: str, account_id: str, mode: str = "sandbox") -> tuple[list[dict], float]:
        # Событие, закрытое проверкой (бумагу продали, доля вернулась под порог), в ленте не показываем.
        with self.auth._connect() as db:
            events = db.execute("""SELECT payload FROM alert_events WHERE user_id=? AND account_id=?
                AND ((kind='issuer_weekly_risk' AND subject LIKE ?)
                  OR (kind<>'issuer_weekly_risk' AND ?='sandbox'))
                AND dismissed_at=0 AND resolved=0 ORDER BY created_at DESC LIMIT 50""",
                (user_id, account_id, mode + ":%", mode)).fetchall()
            check = db.execute("SELECT last_success FROM alert_checks WHERE user_id=? AND account_id=?",
                               (user_id, account_id)).fetchone() if mode == "sandbox" else None
        return [json.loads(row["payload"]) for row in events], check["last_success"] if check else 0

    def event(self, user_id: str, event_id: str, mode: str = "sandbox", account: str = "") -> dict | None:
        from .weekly.delivery import TABLES
        with self.auth._connect() as db:
            row = db.execute(f"""SELECT e.payload FROM alert_events e
                JOIN {TABLES[mode]} a ON a.account_id=e.account_id AND a.user_id=e.user_id
                WHERE e.id=? AND e.user_id=? AND e.dismissed_at=0 AND
                ((e.kind='issuer_weekly_risk' AND e.subject LIKE ? AND e.account_id=?)
                 OR (e.kind<>'issuer_weekly_risk' AND ?='sandbox'))""",
                (event_id, user_id, mode + ":%", account, mode)).fetchone()
        return json.loads(row["payload"]) if row else None

    def weekly_detail(self, user_id: str, event_id: str, production_owner: str) -> dict | None:
        # A tap may arrive after the owner has switched accounts. Authorize the recorded source account.
        with self.auth._connect() as db:
            row = db.execute("""SELECT e.payload FROM alert_events e JOIN users u ON e.user_id=u.user_id
                WHERE e.user_id=? AND e.id=? AND e.kind='issuer_weekly_risk' AND e.dismissed_at=0 AND u.is_active=1
                AND ((e.subject LIKE ? AND EXISTS (SELECT 1 FROM user_sandbox_accounts a
                    WHERE a.user_id=u.user_id AND a.account_id=e.account_id))
                 OR (e.subject LIKE ? AND lower(u.username)=? AND EXISTS
                    (SELECT 1 FROM user_production_accounts a WHERE a.user_id=u.user_id AND a.account_id=e.account_id)))""",
                (user_id, event_id, "sandbox:%", "production:%", production_owner)).fetchone()
        return json.loads(row["payload"]) if row else None

    def dismiss(self, user_id: str, account_id: str, event_id: str, mode: str = "sandbox") -> dict | None:
        with self.auth._connect() as db:
            row = db.execute("""UPDATE alert_events SET dismissed_at=?
                WHERE id=? AND user_id=? AND account_id=? AND
                ((kind='issuer_weekly_risk' AND subject LIKE ?) OR (kind<>'issuer_weekly_risk' AND ?='sandbox'))
                RETURNING payload""", (time.time(), event_id, user_id, account_id, mode + ":%", mode)).fetchone()
        return {**json.loads(row["payload"]), "status": "dismissed"} if row else None

    def next_delivery(self, now: float):
        with self.auth._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("""SELECT o.id,o.attempts,e.id AS event_id,e.user_id,e.account_id,e.kind,e.resolved,
                       e.created_at,e.dismissed_at,e.subject,e.payload,d.id AS device_id,d.token,d.environment,s.expires_at,u.is_active
                FROM alert_outbox o JOIN alert_events e ON e.id=o.event_id
                JOIN push_devices d ON d.id=o.device_id AND d.user_id=e.user_id
                JOIN users u ON u.user_id=e.user_id JOIN user_sessions s ON s.token_hash=d.session_hash
                WHERE o.status='pending' AND o.due_at<=? AND o.lease_until<=? ORDER BY o.due_at,o.id LIMIT 1""",
                             (now, now)).fetchone()
            if not row:
                return None
            row = dict(row)
            active = row["is_active"] and row["expires_at"] > now and not row["dismissed_at"] and now - row["created_at"] < 86400
            if active and row["kind"] != "monitor_test":
                weekly = row["kind"] == "issuer_weekly_risk"
                # Недельный сигнал и пуш о предложении знают свой контур: он записан в начале subject.
                if weekly or row["kind"] == "trade_proposal":
                    from .weekly.delivery import preferences
                    mode = row["subject"].split(":", 1)[0]
                    prefs = preferences(db, row["user_id"], row["account_id"], mode)
                    if mode == "production":
                        from .config import Settings
                        owner = Settings().production_owner_username.strip().lower()
                        if not db.execute("SELECT 1 FROM users WHERE user_id=? AND lower(username)=?",
                                          (row["user_id"], owner)).fetchone():
                            prefs = None
                else:
                    prefs = self._preferences(db, row["user_id"], row["account_id"])
                settings = json.loads(prefs["payload"]) if prefs else {}
                active = not row["resolved"] and all(settings.get(k) for k in ("_activated", "enabled", "push_enabled"))
                if weekly and not settings.get("categories", {}).get("portfolio_risk"):
                    active = False
                if active and (due := notification_time(settings, now)) > now:
                    db.execute("UPDATE alert_outbox SET due_at=? WHERE id=?", (due, row["id"]))
                    return None
            if not active:
                db.execute("UPDATE alert_outbox SET status='skipped' WHERE id=?", (row["id"],))
                return None
            row["lease"] = now + PUSH_LEASE
            db.execute("UPDATE alert_outbox SET lease_until=?,attempts=attempts+1 WHERE id=?",
                       (row["lease"], row["id"]))
            return row

    def finish_delivery(self, row: dict, status: str, now: float, retry_after: float | None = None) -> None:
        with self.auth._connect() as db:
            if status == "expired":
                db.execute("DELETE FROM push_devices WHERE id=? AND token=? AND environment=?",
                           (row["device_id"], row["token"], row["environment"]))
                return
            if status == "accepted" and row["kind"] == "issuer_weekly_risk":
                inn = row["subject"].split(":")[1]
                db.execute("UPDATE weekly_push_clock SET due_at=? WHERE user_id=? AND inn=? AND due_at<?",
                           (now, row["user_id"], inn, now))
            due = now + max(2 ** (row["attempts"] + 1) * 15, retry_after or 0)
            db.execute("UPDATE alert_outbox SET status=?,due_at=?,lease_until=0 WHERE id=? AND lease_until=?",
                       (status, due, row["id"], row["lease"]))

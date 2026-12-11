"""Portfolio projection and the account-scoped subscription, in one DB transaction."""
import json
from datetime import date
from zoneinfo import ZoneInfo
from datetime import datetime

from ..alerts import notification_time
from ..monitor_store import EventInstrument, Finding, fact
from .signals import COOLDOWN_DAYS, last_closed_friday

KIND = "issuer_weekly_risk"
TABLES = {"sandbox": "user_sandbox_accounts", "production": "user_production_accounts"}


def preferences(db, uid, account, mode):
    return db.execute(f"""SELECT st.payload FROM user_state st JOIN {TABLES[mode]} a ON a.user_id=st.user_id
        WHERE st.user_id=? AND a.account_id=? AND st.name=?""",
        (uid, account, f"monitoring-settings:{mode}:{account}")).fetchone()


def subscribed(settings):
    return all(settings.get(k) for k in ("enabled", "_activated", "push_enabled")) and settings.get("categories", {}).get("portfolio_risk")


def accounts(auth, owner):
    with auth._connect() as db:
        return [(mode, r["user_id"], r["account_id"]) for mode, table in TABLES.items() for r in db.execute(
            f"""SELECT u.user_id,a.account_id FROM {table} a JOIN users u ON a.user_id=u.user_id
              WHERE u.is_active=1 AND (?='sandbox' OR lower(u.username)=?) ORDER BY u.user_id,a.account_id""",
            (mode, owner.lower())).fetchall()]


def project(alerts, uid, account, mode, owner, holdings, state, now):
    today = datetime.fromtimestamp(now, ZoneInfo("Europe/Moscow")).date()
    if date.fromisoformat(state["date"]) != last_closed_friday(today):
        return 0
    by_isin = {h.isin: h for h in holdings if h.isin and h.quantity > 0}
    count = 0
    with alerts.auth._connect() as db:
        db.execute("BEGIN IMMEDIATE")
        owned = db.execute(f"""SELECT 1 FROM {TABLES[mode]} a JOIN users u ON u.user_id=a.user_id
            WHERE a.user_id=? AND a.account_id=? AND u.is_active=1 AND (?='sandbox' OR lower(u.username)=?)""",
            (uid, account, mode, owner.lower())).fetchone()
        if not owned:
            return 0
        record = preferences(db, uid, account, mode)
        settings = json.loads(record["payload"]) if record else {}
        for inn, hit in state["watch"].items():
            company = state["directory"][inn]
            matched = [by_isin[s] for s in company["securities"] if s in by_isin]
            if not matched:
                continue
            subject = f"{mode}:{inn}:{state['date']}"
            exists = db.execute("SELECT id FROM alert_events WHERE user_id=? AND account_id=? AND kind=? AND subject=?",
                                (uid, account, KIND, subject)).fetchone()
            if exists:
                continue
            last = db.execute("SELECT due_at FROM weekly_push_clock WHERE user_id=? AND inn=?", (uid, inn)).fetchone()
            due = None
            if hit["notify"] and subscribed(settings):
                candidate = notification_time(settings, now)
                if (not last or candidate >= last["due_at"] + COOLDOWN_DAYS * 86400) and db.execute(
                        """SELECT 1 FROM push_devices d JOIN user_sessions s ON d.session_hash=s.token_hash
                           WHERE d.user_id=? AND s.user_id=d.user_id AND s.expires_at>?""", (uid, now)).fetchone():
                    due = candidate
            reasons = []
            if hit["high"]:
                reasons.append("высокий спред к ОФЗ")
            if hit["growing"]:
                reasons.append("устойчивый рост относительно сопоставимых эмитентов")
            text = (f"На {state['date']} спред выпуска {hit['isin']} к ОФЗ — {hit['spread']:.0f} б.п. "
                    f"Основание наблюдения — {', '.join(reasons)}. Горизонт оценки риска снижения рейтинга — 30–60 дней.")
            # Текст остаётся прежним для уже установленных приложений. Новые показывают факты строками:
            # дата и число словами, выпуск называем, только если он у клиента на счёте, кода бумаги нет.
            observed = date.fromisoformat(state["date"]).strftime("%d.%m.%Y")
            spread = f"{hit['spread']:,.0f}".replace(",", " ") + " б.п."
            measured = by_isin.get(hit["isin"])
            facts = [fact("Спред к ОФЗ", spread), fact("Дата наблюдения", observed)]
            # Выпуск измерения называем, когда у клиента несколько бумаг эмитента: с одной он уже назван ниже.
            if measured is not None and (measured.name or "") and len(matched) > 1:
                facts.append(fact("Измерено по выпуску", measured.name))
            if reasons:
                facts.append(fact("Основание", ", ".join(reasons)))
            facts.append(fact("Горизонт риска", "30–60 дней"))
            if hit["notify"]:
                sources = [label for field, label in (("rule", "правило изменения спреда"), ("model", "рыночная модель"))
                           if hit[field]]
                if sources:
                    text += " Источник нового сигнала — " + " и ".join(sources) + "."
                    facts.append(fact("Источник сигнала", " и ".join(sources)))
            instruments = [EventInstrument(name=h.name or h.isin, logo=h.logo, logo_color=h.logo_color) for h in matched]
            finding = Finding(KIND, subject, company["name"] + " — риск снижения рейтинга", text, instruments, facts=facts)
            alerts._insert(db, uid, account, finding, now, due)
            if due is not None:
                db.execute("""INSERT INTO weekly_push_clock VALUES (?,?,?) ON CONFLICT(user_id,inn)
                    DO UPDATE SET due_at=excluded.due_at""", (uid, inn, due))
            count += 1
    return count

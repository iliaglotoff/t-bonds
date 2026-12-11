"""Background read-only sandbox checks and APNs outbox delivery."""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from decimal import Decimal
import logging
import sys
import time
from zoneinfo import ZoneInfo

import httpx

from .alerts import AccountCheck, AlertStore
from .apns import APNs
from . import news_radar
from .auth import AuthStore
from .config import SANDBOX_MCP_URL, Settings
from .declaration import DeclarationStore
from .monitor import LiveSources, check_issuer_limit, check_maturity, check_offers, check_ratings
from .monitor_store import Finding
from .portfolio_view import _money_text

logger = logging.getLogger(__name__)


async def check_account(store: AlertStore, base: Settings, check: AccountCheck, *, sources=None) -> None:
    scoped = base.for_user(check.user_id).model_copy(update={
        "t_invest_mcp_url": SANDBOX_MCP_URL, "sandbox_account_id": check.account_id,
        "allow_production_mcp": False, "allow_production_trading": False, "production_t_invest_token": "",
    })
    try:
        profile = DeclarationStore(scoped.declaration_path).get()
    except (OSError, ValueError):
        profile = None
    rules = check.settings
    categories, thresholds = rules["categories"], rules["thresholds"]
    today = datetime.now(ZoneInfo(rules["schedule"]["timezone"])).date()
    findings: list[Finding] = []
    complete: set[str] = set()
    sources = sources or LiveSources(scoped, check.account_id, profile)
    success = False
    try:
        async with asyncio.timeout(80):
            account = await sources.account()
            success = True
            complete.add("data_availability")
            if categories["portfolio_risk"] and account.complete:
                findings += check_issuer_limit(account, thresholds["issuer_share_pct"], proposals=False)
                complete.add("issuer_limit")
            if categories.get("issuer_news"):
                now_utc = datetime.now(timezone.utc)
                radar = news_radar.snapshot(now_utc)
                findings += news_radar.news_findings(radar, account.holdings, now_utc)
                if radar and account.complete and all(s["available"] for s in radar["sources"]):
                    complete.add("issuer_news")
            if categories["free_cash"]:
                if account.cash > Decimal(thresholds["free_cash_rub"]):
                    findings.append(Finding("cash", "cash", "Свободные деньги выше порога",
                                            f"Свободно {_money_text(account.cash)}."))
                complete.add("cash")
            if categories["free_cash"] and profile and profile.confirmed:
                # Лимитные заявки сняты неисполненными: деньги остались свободными, агент предлагает докупку по рынку.
                unfilled = getattr(sources, "unfilled_limits", None)
                if unfilled is not None:
                    try:
                        from .monitor_store import MonitorStore

                        feed = MonitorStore(scoped.monitor_path, scoped.order_audit_path)
                        handled = feed.known(check.account_id) - set(feed.open_events(check.account_id))
                        findings += [Finding(f.kind, f.subject, f.title, f.text) for f in await unfilled({}, set())
                                     if (f.kind, f.subject) not in handled]
                        complete.add("limit_unfilled")
                    except Exception as exc:  # noqa: BLE001
                        logger.warning("Unfilled limit check unavailable: %s", type(exc).__name__)
            if categories["payments"]:
                days = thresholds["reminder_days"]
                findings += check_maturity(account, today, days=days)
                if account.complete:
                    complete.add("maturity")
                holdings = [h for h in account.holdings if h.known]
                try:
                    offers, full = await sources.offers(holdings, today) if holdings else ({}, True)
                except Exception as exc:
                    logger.warning("Offer check unavailable: %s", type(exc).__name__)
                else:
                    findings += check_offers(account, offers, today, days=days)
                    if full and account.complete:
                        complete.add("offer")
            if categories["ratings"] and profile and profile.confirmed:
                corporate = [h for h in account.holdings if h.known and not h.gov]
                ratings, full = await sources.ratings(corporate) if corporate else ({}, True)
                findings += check_ratings(account, ratings, profile.min_rating, proposals=False)
                if full and account.complete:
                    complete.add("rating")
    except Exception as exc:
        logger.warning("Sandbox check incomplete: %s", type(exc).__name__)
    finally:
        await sources.aclose()
    now = time.time()
    if not success and categories["data_availability"] and now - check.last_success >= thresholds["stale_after_minutes"] * 60:
        findings.append(Finding("data_availability", "portfolio", "Счёт давно не обновлялся",
                                "T-Invest не вернул актуальные данные по счёту. Проверьте подключение позже."))
    await asyncio.to_thread(store.finish_check, check, findings, complete, success=success, now=now)


async def send_next(store: AlertStore, apns: APNs) -> bool:
    row = await asyncio.to_thread(store.next_delivery, time.time())
    if row is None:
        return False
    status, retry = await apns.send(row)
    if status == "pending" and row["attempts"] >= 7:
        status = "failed"
    if status in {"failed", "expired"}:
        logger.warning("APNs delivery %s: %s", status, row["id"])
    await asyncio.to_thread(store.finish_delivery, row, status, time.time(), retry)
    return True


async def run(settings: Settings, store: AlertStore) -> None:
    async with httpx.AsyncClient(http2=True, timeout=httpx.Timeout(10), trust_env=False) as client:
        apns = None
        if settings.push_configured:
            try:
                apns = APNs(settings, client)
            except (OSError, ValueError):
                logger.error("APNs signing key cannot be loaded; feed monitoring will continue")
        last_heartbeat = last_prune = 0.0
        scanning = None
        try:
            while True:
                now = time.time()
                if now - last_heartbeat >= 15:
                    await asyncio.to_thread(store.heartbeat, apns is not None, now)
                    last_heartbeat = now
                if now - last_prune >= 3600:
                    await asyncio.to_thread(store.prune, now)
                    last_prune = now
                if scanning is None or scanning.done():
                    if scanning is not None:
                        scanning.result()
                    checks = await asyncio.to_thread(store.due_checks, now)
                    scanning = asyncio.gather(*(check_account(store, settings, check) for check in checks)) if checks else None
                delivered = await send_next(store, apns) if apns else False
                if not delivered:
                    await asyncio.sleep(2)
        finally:
            if scanning is not None:
                scanning.cancel()
                await asyncio.gather(scanning, return_exceptions=True)
            from .invest_transport import close_clients
            from .mcp_transport import close_mcp_connections
            await close_mcp_connections()
            await close_clients()


def main() -> None:
    logging.basicConfig(level=logging.INFO)
    logging.getLogger("httpx").setLevel(logging.WARNING)
    settings = Settings()
    store = AlertStore(AuthStore(settings.auth_db_path, settings.auth_dsn))
    if "--healthcheck" in sys.argv:
        raise SystemExit(0 if not settings.alert_worker_enabled or store.status()[0] else 1)
    if not settings.alert_worker_enabled:
        logger.info("Sandbox alert worker disabled")
        import signal
        signal.pause()
        return
    asyncio.run(run(settings, store))


if __name__ == "__main__":
    main()

"""Closed-week market radar. Broker access is limited to reading a linked portfolio."""
import asyncio
from datetime import datetime
import logging
from pathlib import Path
import time
from zoneinfo import ZoneInfo

from ..alerts import AlertStore
from ..auth import AuthStore
from ..config import Settings, PRODUCTION_MCP_URL, SANDBOX_MCP_URL
from ..monitor import read_account
from .delivery import accounts, project
from .market import refresh

logger = logging.getLogger(__name__)


async def cycle(base, store, folder):
    now = datetime.now(ZoneInfo("Europe/Moscow"))
    state = await asyncio.to_thread(refresh, folder, now.date())
    owner = base.production_owner_username.strip() if base.allow_production_mcp and base.production_t_invest_token.strip() else ""
    created = 0
    for mode, uid, account in await asyncio.to_thread(accounts, store.auth, owner):
        production = mode == "production"
        scoped = base.for_user(uid).model_copy(update={
            "t_invest_mcp_url": PRODUCTION_MCP_URL if production else SANDBOX_MCP_URL,
            "t_invest_token": base.production_t_invest_token if production else base.t_invest_token,
            "sandbox_account_id": account, "allow_production_trading": False})
        try:
            async with asyncio.timeout(90):
                portfolio = await read_account(scoped, account)
            created += await asyncio.to_thread(project, store, uid, account, mode, owner, portfolio.holdings, state, time.time())
        except Exception as exc:
            logger.warning("Account read unavailable (%s, %s)", mode, type(exc).__name__)
    with store.auth._connect() as db:
        db.execute("""INSERT INTO alert_worker_status VALUES ('weekly',?,0)
            ON CONFLICT(name) DO UPDATE SET seen_at=excluded.seen_at""", (time.time(),))
    logger.info("week=%s watch=%d created=%d", state["date"], len(state["watch"]), created)


async def main():
    base = Settings()
    store = AlertStore(AuthStore(base.auth_db_path, base.auth_dsn))
    while True:
        try:
            await cycle(base, store, Path("/app/radar-state/weekly"))
        except Exception:
            logger.exception("Weekly radar pass failed")
            await asyncio.sleep(60)
        else:
            await asyncio.sleep(900)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    logging.getLogger("httpx").setLevel(logging.WARNING)
    asyncio.run(main())

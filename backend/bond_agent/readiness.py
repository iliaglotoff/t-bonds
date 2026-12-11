from __future__ import annotations

from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo


MOSCOW = ZoneInfo("Europe/Moscow")
DEMO_OPEN = time(10, 0)
DEMO_CLOSE = time(18, 40)


def demo_window(now: datetime | None = None) -> dict:
    current = (now or datetime.now(MOSCOW)).astimezone(MOSCOW)
    weekday = current.weekday() < 5
    open_now = weekday and DEMO_OPEN <= current.time().replace(tzinfo=None) <= DEMO_CLOSE
    candidate = current.replace(hour=10, minute=0, second=0, microsecond=0)
    if current >= candidate or not weekday:
        candidate += timedelta(days=1)
    while candidate.weekday() >= 5:
        candidate += timedelta(days=1)
    return {
        "market_open": open_now,
        "now_msk": current.isoformat(),
        "window_msk": "будни 10:00–18:40",
        "next_window_msk": candidate.isoformat(),
    }

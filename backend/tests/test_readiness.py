from datetime import datetime
from zoneinfo import ZoneInfo

from bond_agent.key_rate import parse_key_rate_page
from bond_agent.readiness import demo_window
from bond_agent.trading import estimated_total_rub


MSK = ZoneInfo("Europe/Moscow")


def test_demo_window_is_open_only_during_weekday_hours() -> None:
    assert demo_window(datetime(2026, 11, 16, 12, 0, tzinfo=MSK))["market_open"] is True
    closed = demo_window(datetime(2026, 11, 15, 12, 0, tzinfo=MSK))
    assert closed["market_open"] is False
    assert closed["next_window_msk"].startswith("2026-11-16T10:00:00")


def test_parses_official_key_rate_table() -> None:
    rate = parse_key_rate_page("<table><tr><td>14.11.2026</td><td>16,50</td></tr></table>")
    assert rate.value == 16.5
    assert rate.date == "14.11.2026"


def test_extracts_broker_calculated_order_total() -> None:
    payload = {"structuredContent": {"totalOrderAmount": {"units": "9876", "nano": 500_000_000}}}
    assert str(estimated_total_rub(payload)) == "9876.5"

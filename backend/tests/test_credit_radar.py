"""Кредитный радар: сигнал на реальной истории ЕвроТранса, без заявок и без ложного срабатывания на весь рынок."""
from datetime import date
from decimal import Decimal

from bond_agent.credit_radar import RadarData, build_snapshot, check_radar, find_signals, issuer_key
from bond_agent.monitor import Account, Holding


def row(secid, name, close, ytm, value=5_000_000):
    return [secid, name, close, ytm, value, 700, 15.0, "SUR"]


def market(day, evro_ytm, evro_close, shift=0.0):
    rows = [row(f"RU000PEER{i:03d}", f"Компания{i} 1P{i}", 99.0, 18.0 + shift + i / 100) for i in range(120)]
    rows.append(row("RU000A10BB75", "ЕвроТранс7", evro_close, evro_ytm))
    return build_snapshot(day, rows)


def test_issuer_key_drops_series():
    assert issuer_key("ЕвроТранс7") == issuer_key("ЕвроТранс 5") == "евротранс"
    assert issuer_key("Селигдар1P10") == "селигдар" and issuer_key("Самолет БО-П15") == "самолет"


def test_real_evrotrans_move_fires_before_rating_cut():
    then, now = market(date(2026, 1, 16), 20.82, 105.81), market(date(2026, 2, 13), 25.42, 101.60)
    signal = find_signals(now, then)["евротранс"]
    assert signal.delta_pp >= 4


def test_market_wide_rise_is_not_a_signal():
    then, now = market(date(2026, 1, 16), 19.0, 100.0), market(date(2026, 2, 13), 24.0, 96.0, shift=5.0)
    assert find_signals(now, then) == {}


def test_issue_already_distressed_four_weeks_ago_is_skipped():
    then, now = market(date(2026, 1, 16), 30.0, 80.0), market(date(2026, 2, 13), 40.0, 70.0)
    assert find_signals(now, then) == {}


def test_finding_warns_only_about_held_corporate_bonds():
    then, now = market(date(2026, 1, 16), 20.82, 105.81), market(date(2026, 2, 13), 25.42, 101.60)
    data = RadarData(find_signals(now, then), now.issuers)
    held = Holding(uid="e", name="ЕвроТранс БО-001Р-07", instrument_id="RU000A10BB75_TQCB", quantity=10, unit=Decimal(1000))
    ofz = Holding(uid="o", name="ОФЗ 26238", instrument_id="SU26238RMFS4_TQOB", quantity=10, unit=Decimal(500))
    [finding] = check_radar(Account("acc", Decimal(0), [held, ofz]), data)
    assert finding.kind == "credit_radar" and finding.actions == []
    assert "с 20,8% до 25,4%" in finding.text and "105,81% до 101,60%" in finding.text
    facts = {x.label: x.value for x in finding.facts}
    assert facts["Доходность за 4 недели"] == "20,8% → 25,4%" and facts["Цена, % номинала"] == "105,81% → 101,60%"
    assert facts["Спред к рынку"].startswith("+") and facts["Спред к рынку"].endswith("п.п.")
    assert check_radar(Account("acc", Decimal(0), [ofz]), data) == []


def test_monitor_adds_radar_without_touching_other_checks():
    import asyncio
    from bond_agent.monitor import Collected, collect

    then, now = market(date(2026, 1, 16), 20.82, 105.81), market(date(2026, 2, 13), 25.42, 101.60)
    held = Holding(uid="e", name="ЕвроТранс БО-001Р-07", instrument_id="RU000A10BB75_TQCB", quantity=10, unit=Decimal(1000),
                   maturity=date(2030, 1, 1))

    class Sources:
        async def account(self): return Account("acc", Decimal(0), [held])
        async def offers(self, holdings, today): return {}, True
        async def credit_radar(self, today): return RadarData(find_signals(now, then), now.issuers)

    out = asyncio.run(collect(Sources(), None, Collected(), today=date(2026, 2, 14)))
    assert [f.kind for f in out.findings] == ["credit_radar"] and "credit_radar" in out.complete


def test_exchange_is_read_with_the_russian_root_certificate(monkeypatch):
    """Сертификат Мосбиржи выпущен российским центром: с обычным набором корневых проверка падает и радар молчит."""
    import asyncio

    import httpx
    import pytest

    from bond_agent import credit_radar
    from bond_agent.invest_transport import tls_context

    seen = {}

    class Client(httpx.AsyncClient):
        def __init__(self, **kwargs):
            seen.update(kwargs)
            super().__init__(**kwargs)

    async def no_trades(client, day):
        return None

    monkeypatch.setattr(credit_radar.httpx, "AsyncClient", Client)
    monkeypatch.setattr(credit_radar, "_nearest", no_trades)
    with pytest.raises(RuntimeError):
        asyncio.run(credit_radar.load_radar(date(2026, 11, 30)))
    assert seen["verify"] is tls_context()

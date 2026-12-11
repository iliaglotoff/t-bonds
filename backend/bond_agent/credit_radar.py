"""Кредитный радар: рынок закладывает в эмитента больший риск раньше, чем меняется рейтинг.

Сигнал считает код по публичным итогам торгов Московской биржи. Спред выпуска — его доходность минус
медиана доходностей корпоративного рынка в тот же день. Эмитент попадает в сигнал, когда медианный спред
его выпусков за 4 недели вырос на 4 п.п. и больше, а 4 недели назад выпуск не был уже проблемным.

На данных 09.2025-10.2026 после такого сигнала цена падала на 5% и больше за 8 недель в 20% случаев
против 3,7% без сигнала. Четыре сигнала из пяти не подтверждаются, поэтому радар только предупреждает:
заявок он не готовит, решение остаётся за клиентом.
"""
from __future__ import annotations

import asyncio
import json
import re
import statistics
import time
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any

import httpx

from .invest_transport import tls_context
from .monitor_store import Finding, fact
from .portfolio_view import issuer_name

ISS_URL = "https://iss.moex.com/iss/history/engines/stock/markets/bonds/boards/TQCB/securities.json"
COLUMNS = "SECID,SHORTNAME,CLOSE,YIELDCLOSE,VALUE,DURATION,COUPONPERCENT,FACEUNIT"
WINDOW_DAYS = 28
THRESHOLD_PP = 4.0
MAX_BASE_SPREAD_PP = 5.0
MIN_VALUE_RUB = 300_000
MIN_QUOTES = 100
LOOKBACK_DAYS = 7           # выходные и праздники: ищем ближайший торговый день
PAGE_TIMEOUT = 12.0
MAX_PAGES = 60
CACHE_TTL = 6 * 3600

_cache: dict[str, tuple[float, "Snapshot | None"]] = {}


@dataclass(frozen=True)
class Quote:
    secid: str
    name: str
    issuer: str
    close: float
    ytm: float
    spread: float


@dataclass
class Snapshot:
    day: date
    quotes: dict[str, Quote]
    issuers: dict[str, str]     # все выпуски дня: выпуск → эмитент, даже без сделок на заметную сумму


@dataclass(frozen=True)
class Move:
    secid: str
    before: Quote
    after: Quote


@dataclass
class Signal:
    issuer: str
    delta_pp: float
    moves: list[Move] = field(default_factory=list)


@dataclass
class RadarData:
    signals: dict[str, Signal]
    issuers: dict[str, str]


def issuer_key(short_name: str) -> str:
    """«ЕвроТранс7», «Самолет БО-П15» → основа названия без номера серии."""

    head = re.match(r"[^\d]+", short_name or "")
    text = (head.group(0) if head else short_name or "").lower().strip()
    bare = re.sub(r"(?:[\s-]+(?:бо|б)(?:-?[пp])?|[\s-]+[пp])?[\s-]*$", "", text)
    return (bare or text).replace(" ", "")


def build_snapshot(day: date, rows: list[list[Any]]) -> Snapshot | None:
    """Строки итогов торгов в порядке COLUMNS → снимок рынка; мало котировок — None."""

    picked: list[tuple[str, str, float, float]] = []
    issuers: dict[str, str] = {}
    for secid, name, close, ytm, value, duration, coupon, unit in rows:
        issuers[str(secid)] = issuer_key(str(name))
        if unit not in ("SUR", "RUB") or not close or ytm is None or not duration or coupon is None:
            continue
        if not 5 <= ytm <= 120 or not 120 <= duration <= 2500 or (value or 0) < MIN_VALUE_RUB:
            continue
        picked.append((str(secid), str(name), float(close), float(ytm)))
    if len(picked) < MIN_QUOTES:
        return None
    middle = statistics.median(ytm for *_, ytm in picked)
    quotes = {secid: Quote(secid, name, issuer_key(name), close, ytm, ytm - middle)
              for secid, name, close, ytm in picked}
    return Snapshot(day, quotes, issuers)


def find_signals(now: Snapshot, then: Snapshot, threshold: float = THRESHOLD_PP) -> dict[str, Signal]:
    moves: dict[str, list[Move]] = {}
    for secid, after in now.quotes.items():
        before = then.quotes.get(secid)
        if before is not None and before.spread <= MAX_BASE_SPREAD_PP:
            moves.setdefault(after.issuer, []).append(Move(secid, before, after))
    found: dict[str, Signal] = {}
    for issuer, items in moves.items():
        delta = statistics.median(m.after.spread - m.before.spread for m in items)
        if delta >= threshold:
            found[issuer] = Signal(issuer, round(delta, 1), items)
    return found


async def _page(client: httpx.AsyncClient, day: date, start: int) -> list[list[Any]]:
    params = {"date": day.isoformat(), "start": start, "iss.meta": "off", "history.columns": COLUMNS}
    for attempt in range(3):
        try:
            response = await asyncio.wait_for(client.get(ISS_URL, params=params), PAGE_TIMEOUT)
            response.raise_for_status()
            return json.loads(response.content)["history"]["data"]
        except Exception:  # noqa: BLE001 — биржа отвечает нестабильно, третья неудача прерывает проверку
            if attempt == 2:
                raise
            await asyncio.sleep(0.5 * (attempt + 1))
    return []


async def _snapshot(client: httpx.AsyncClient, day: date) -> Snapshot | None:
    key = day.isoformat()
    hit = _cache.get(key)
    if hit and time.monotonic() - hit[0] < CACHE_TTL:
        return hit[1]
    rows: list[list[Any]] = []
    for page in range(MAX_PAGES):
        data = await _page(client, day, len(rows))
        rows += data
        if len(data) < 100:
            break
    snapshot = build_snapshot(day, rows)
    _cache[key] = (time.monotonic(), snapshot)
    return snapshot


async def _nearest(client: httpx.AsyncClient, day: date) -> Snapshot | None:
    for back in range(LOOKBACK_DAYS):
        snapshot = await _snapshot(client, day - timedelta(days=back))
        if snapshot is not None:
            return snapshot
    return None


async def load_radar(today: date) -> RadarData:
    """Сигналы на последний торговый день. Нет итогов торгов — ошибка: прежние события в ленте сохранятся."""

    async with httpx.AsyncClient(headers={"User-Agent": "T-Bonds"}, timeout=PAGE_TIMEOUT, verify=tls_context()) as client:
        now = await _nearest(client, today - timedelta(days=1))
        if now is None:
            raise RuntimeError("Нет итогов торгов Московской биржи")
        then = await _nearest(client, now.day - timedelta(days=WINDOW_DAYS))
        if then is None:
            raise RuntimeError("Нет итогов торгов для сравнения")
    return RadarData(find_signals(now, then), now.issuers)


def _pct(value: float, digits: int = 1) -> str:
    return f"{value:.{digits}f}".replace(".", ",") + "%"


def check_radar(account: Any, data: RadarData) -> list[Finding]:
    """Сигнал по эмитентам, чьи бумаги есть на счёте. Заявок не предлагает: это повод проверить бумагу."""

    held: dict[str, list[Any]] = {}
    for h in account.holdings:
        if not h.known or h.gov or h.floating or not h.instrument_id:
            continue
        issuer = data.issuers.get(h.instrument_id.rsplit("_", 1)[0])
        if issuer in data.signals:
            held.setdefault(issuer, []).append(h)
    findings: list[Finding] = []
    for issuer, holdings in held.items():
        signal = data.signals[issuer]
        by_secid = {m.secid: m for m in signal.moves}
        main = max(holdings, key=lambda h: h.value)
        move = by_secid.get(main.instrument_id.rsplit("_", 1)[0]) or max(
            signal.moves, key=lambda m: m.after.spread - m.before.spread)
        findings.append(Finding(
            kind="credit_radar", subject=issuer,
            title=f"{issuer_name(main.name)} — рынок видит больший риск",
            text=(f"За 4 недели доходность {move.after.name} выросла с {_pct(move.before.ytm)} до {_pct(move.after.ytm)}, "
                  f"цена изменилась с {_pct(move.before.close, 2)} до {_pct(move.after.close, 2)} номинала. "
                  f"Спред к рынку +{str(signal.delta_pp).replace('.', ',')} п.п."),
            instruments=[h.instrument() for h in holdings], basis=signal.delta_pp,
            facts=[fact("Доходность за 4 недели", f"{_pct(move.before.ytm)} → {_pct(move.after.ytm)}"),
                   fact("Цена, % номинала", f"{_pct(move.before.close, 2)} → {_pct(move.after.close, 2)}"),
                   fact("Спред к рынку", f"+{str(signal.delta_pp).replace('.', ',')} п.п.")],
        ))
    return findings

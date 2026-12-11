from __future__ import annotations

import re
import time
from dataclasses import dataclass

import httpx


CBR_KEY_RATE_URL = "https://www.cbr.ru/hd_base/keyrate/"
_CACHE_TTL = 60 * 60
_cache: tuple[float, "KeyRate"] | None = None


@dataclass(frozen=True)
class KeyRate:
    value: float
    date: str
    source_url: str = CBR_KEY_RATE_URL


def parse_key_rate_page(html: str) -> KeyRate:
    """Parse the newest row from the official Bank of Russia key-rate table."""

    compact = re.sub(r"\s+", " ", html)
    match = re.search(
        r"(\d{2}\.\d{2}\.\d{4})\s*</td>\s*<td[^>]*>\s*(\d{1,2}(?:[,.]\d{1,2})?)",
        compact,
        re.IGNORECASE,
    )
    if match is None:
        raise ValueError("Банк России вернул страницу без значения ключевой ставки")
    return KeyRate(value=float(match.group(2).replace(",", ".")), date=match.group(1))


async def current_key_rate() -> KeyRate:
    global _cache
    now = time.monotonic()
    if _cache is not None and now - _cache[0] < _CACHE_TTL:
        return _cache[1]
    async with httpx.AsyncClient(timeout=10, follow_redirects=True, headers={"User-Agent": "T-Bonds/1.0"}) as client:
        response = await client.get(CBR_KEY_RATE_URL)
        response.raise_for_status()
    value = parse_key_rate_page(response.text)
    _cache = (now, value)
    return value

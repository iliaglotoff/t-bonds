"""«Разбери риск по …» из карточки сигнала: рейтинг эмитента и новости о нём по данным, без модели.

Сам сигнал (спред, основание, горизонт) клиент уже видел в карточке «Мониторинга». Здесь — то, о чём он спрашивает
дальше: действующий рейтинг по тому же реестру, что и подбор, и публикации об эмитенте в официальных лентах.
"""
from __future__ import annotations

import json
import re
from typing import Any

_ASK = re.compile(r"(?:разбер\w*|расскаж\w*\s+подробн\w*|объясн\w*)[^.?!]{0,40}риск|риск\w*\s+снижени\w*\s+рейтинг", re.I)
_AFTER_PO = re.compile(r"риск\w*\s+по\s+([^:?!.\n]+)", re.I)
_BEFORE_DASH = re.compile(r":\s*([^:\n]+?)\s+[—–-]\s+риск", re.I)
_SKIP = {"ООО", "ПАО", "АО", "ОАО", "ЗАО", "МФК", "ГК", "ХК", "БО", "ПБО"}


def is_issuer_risk_request(text: str) -> bool:
    return bool(_ASK.search(text or "")) and issuer_from(text) is not None


def issuer_from(text: str) -> str | None:
    """«Разбери риск по ЭнергоТехСервис 001P-09: …» → «ЭнергоТехСервис»; «…: ООО "ЭНЕРГОТЕХСЕРВИС" — риск…» → «ЭНЕРГОТЕХСЕРВИС»."""

    match = _AFTER_PO.search(text or "") or _BEFORE_DASH.search(text or "")
    if not match:
        return None
    words = [w.strip('"«»“”\'') for w in match[1].split()]
    words = [w for w in words if w and w.upper() not in _SKIP and not re.search(r"\d", w) and not w.upper().startswith("БО-")]
    name = " ".join(words).strip()
    return name if len(name) >= 3 else None


async def issuer_risk_answer(issuer: str, *, knowledge: Any, feed: Any) -> str:
    from .bond_news import news_answer
    from .portfolio_analytics import pick_rating

    lines = [f"Разбор по «{issuer}»."]
    try:
        payload = json.loads(await knowledge.call("lookup_credit_ratings", {"query": issuer}))
        rating = pick_rating(payload.get("matches") or [], issuer, "")
    except Exception:  # noqa: BLE001 — без реестра остальная часть ответа полезна
        rating = None
    if rating is None:
        lines.append("Рейтинг: реестр кредитных рейтингов сейчас не ответил, повторите вопрос позже.")
    elif rating.get("rating"):
        lines.append(f"Рейтинг: {rating['rating']}" + (f", {rating['agency']}" if rating.get("agency") else "")
                     + (f", от {rating['date']}" if rating.get("date") else "") + ". Понижения после этой даты в реестре нет.")
    else:
        lines.append("Рейтинг: действующего кредитного рейтинга в реестре Банка России не нашёл — "
                     "для бумаги без рейтинга рынок обычно требует большую доходность.")
    news = news_answer(feed, issuer) if feed is not None else ""
    if not news or "не найдено" in news:
        lines.append("Новости: об эмитенте в официальных лентах за последние 30 дней публикаций нет.")
    else:
        lines.append("Новости об эмитенте:\n\n" + news)
    lines.append("Недельный сигнал строится по спреду к ОФЗ: рост спреда сильнее, чем у сопоставимых эмитентов, — ранний "
                 "признак, что рынок закладывает понижение рейтинга. Это наблюдение, а не прогноз дефолта. "
                 "Держать, сократить или заменить бумагу — решаете вы; сделки агент готовит только по вашей команде.")
    return "\n\n".join(lines)

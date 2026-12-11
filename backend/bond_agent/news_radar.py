"""Read the public radar snapshot and join it to this account's holdings."""
from datetime import datetime, timedelta, timezone
from functools import lru_cache
import json
import os
from pathlib import Path

from .monitor_store import EventInstrument, Finding, fact

ARCHIVE_DAYS = 30
ARCHIVE_LIMIT = 100


def read():
    """Последний снимок радара без проверки свежести; {} — снимка нет или он не читается."""
    try:
        data = json.loads(Path(os.getenv("NEWS_RADAR_PATH", "/app/radar-state/latest.json")).read_text())
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


@lru_cache(maxsize=1)
def issuers():
    """Эмитент по коду выпуска из списка наблюдения радара; {} — списка рядом с кодом нет."""
    # Пакет может быть импортирован из каталога приложения или из site-packages: список лежит в каталоге приложения.
    for folder in (Path(__file__).resolve().parents[1], Path.cwd()):
        try:
            issues = json.loads((folder / "radar" / "manifest.json").read_text())["issues"]
            return {str(code): str(name) for code, name in issues.items()}
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            continue
    return {}


def archive(now=None):
    """Публикации за 30 дней, в которых радар нашёл эмитента из списка наблюдения. Свежие сверху.

    Публикация уже разобрана, поэтому шестичасовой срок снимка здесь не действует: время разбора
    уходит клиенту отдельным полем. Данных счёта нет, бумаги клиента приложение находит по ISIN.
    """
    now = now or datetime.now(timezone.utc)
    data, names = read(), issuers()
    rows, processed = [], 0
    for entry in data.get("entries") or []:
        try:
            article = entry["article"]
            published = datetime.fromisoformat(article["published_at"])
            if not timedelta(0) <= now - published <= timedelta(days=ARCHIVE_DAYS):
                continue
            processed += 1
            codes = [str(code) for code in entry["tickers"]]
            if not codes:
                continue
            found = [names[code] for code in codes if names.get(code)]
            facts = [fact("Источник", article["source"])]
            if found:
                facts.append(fact("Эмитент", ", ".join(dict.fromkeys(found))))
            if len(codes) == 1:
                facts += market_facts(data, codes[0])
            url = str(article.get("url") or "")
            rows.append((published, dict(
                id=str(article["id"]), title=str(article["title"]), source=str(article["source"]),
                url=url if url.startswith(("https://", "http://")) else None, published_at=str(article["published_at"]),
                issuers=[dict(name=names.get(code, ""), isin=code) for code in codes],
                facts=[dict(label=f.label, value=f.value) for f in facts])))
        except (KeyError, TypeError, ValueError):
            continue  # Запись повреждена: остальные публикации архива остаются доступны.
    rows.sort(key=lambda row: row[0], reverse=True)
    created = data.get("created_at")
    return dict(items=[row for _, row in rows[:ARCHIVE_LIMIT]], checked_at=created if isinstance(created, str) else None,
                processed=processed, days=ARCHIVE_DAYS)


def snapshot(now=None):
    now = now or datetime.now(timezone.utc)
    try:
        data = json.loads(Path(os.getenv("NEWS_RADAR_PATH", "/app/radar-state/latest.json")).read_text())
        age = now - datetime.fromisoformat(data["created_at"])
        if timedelta(0) <= age <= timedelta(hours=6):
            return data
    except (OSError, TypeError, KeyError, ValueError):
        pass
    return {}


def evidence(data, ticker):
    point = data.get("market", {}).get(ticker)
    if point:
        return (f"На закрытие {point['session']} спред к ОФЗ сопоставимой дюрации "
                f"{point['spread']:.0f} б.п., изменение за пять сессий {point['d5']:+.0f} б.п.")
    return ""


def market_facts(data, ticker):
    """Реакция рынка на новость строками: спред к ОФЗ, его изменение и дата торгов."""
    point = data.get("market", {}).get(ticker)
    if not point:
        return []
    try:
        session = datetime.fromisoformat(str(point["session"])).strftime("%d.%m.%Y")
    except ValueError:
        session = str(point["session"])
    return [fact("Спред к ОФЗ", f"{point['spread']:.0f} б.п."), fact("За пять сессий", f"{point['d5']:+.0f} б.п."),
            fact("Дата торгов", session)]


def _instrument(holding):
    """Бумага клиента для карточки новости: название и логотип, если они известны."""
    return EventInstrument(name=holding.name, logo=getattr(holding, "logo", None), logo_color=getattr(holding, "logo_color", None))


def news_findings(data, holdings, now):
    held = {h.instrument_id.partition("_")[0]: h for h in holdings if h.known and h.instrument_id}
    owned = {ticker: h.name for ticker, h in held.items()}
    result = []
    for entry in data.get("entries", []):
        article = entry["article"]
        age = now - datetime.fromisoformat(article["published_at"])
        tickers = sorted(owned.keys() & set(entry["tickers"]))
        max_age = timedelta(days=2 if article["source"] == "Эксперт РА" else 1)
        if tickers and timedelta(0) <= age <= max_age:
            # Текст остаётся прежним для уже установленных приложений. Новые показывают факты строками,
            # а ссылку — кнопкой: коды бумаг и адрес в них не видны.
            details = [f"{owned[t]} ({t}). {evidence(data, t)}".rstrip() for t in tickers]
            url = str(article.get("url") or "")
            facts = [fact("Источник", article["source"])]
            if len(tickers) == 1:
                facts += market_facts(data, tickers[0])
            result.append(Finding("issuer_news", article["id"], article["title"],
                                  "\n".join([article["source"], *details, article["url"]]),
                                  instruments=[_instrument(held[t]) for t in tickers], facts=facts,
                                  source_title=article["source"],
                                  source_url=url if url.startswith(("https://", "http://")) else None))
    return result

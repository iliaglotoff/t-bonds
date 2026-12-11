"""Выпуски из загруженной клиентом таблицы: рейтинг из реестров, профиль и оферта из PDF.

Вопрос «Сравни выпуски из моей таблицы с риск-профилем, проверь рейтинги и найди
ближайшую оферту» раньше уходил модели, и она не открывала таблицу. Здесь путь
детерминированный: таблица из базы знаний → рейтинг выпуска (иначе компании) из
реестров → порог рейтинга и срок из профиля → дата оферты со страницей загруженного
документа. Ответ публикуется таблицей, поэтому «купи второй выпуск» берёт ISIN из её строки.
"""

from __future__ import annotations

import asyncio
import json
import re
from datetime import date
from typing import Any, Callable

from .bond_research import _rating_score
from .purchase import ISIN_RE, NUMBER_WORDS, _lots, _ordinal, _pieces

TABLE_TITLE = "Выпуски из вашей таблицы"
TABULAR = (".xlsx", ".csv", ".tsv")
MAX_ROWS = 10

_TABLE_REF = re.compile(
    r"(?:мо(?:ей|ёй|их)|сво(?:ей|ёй|их)|загруженн\w*|приложенн\w*)\s+(?:\w+\s+)?(?:таблиц|файл|списк)"
    r"|(?:таблиц\w*|файл\w*)\s+(?:в\s+)?(?:базе\s+знаний|которую\s+я\s+загрузил\w*)",
    re.IGNORECASE,
)
_CHECK_WORDS = re.compile(r"сравн|рейтинг|оферт|профил|провер", re.IGNORECASE)
_MONTHS = {
    "января": 1, "февраля": 2, "марта": 3, "апреля": 4, "мая": 5, "июня": 6,
    "июля": 7, "августа": 8, "сентября": 9, "октября": 10, "ноября": 11, "декабря": 12,
}
_DATE = re.compile(r"(\d{1,2})\.(\d{1,2})\.(\d{4})|(\d{1,2})\s+(" + "|".join(_MONTHS) + r")\s+(\d{4})", re.IGNORECASE)
_OFFER_DATE = re.compile(r"оферт[^.;]{0,160}?(" + _DATE.pattern + r")", re.IGNORECASE)
_AGENCIES = (("эксперт", "Эксперт РА"), ("акра", "АКРА"), ("нкр", "НКР"), ("нра", "НРА"))


def is_table_comparison(text: str) -> bool:
    """Клиент просит проверить выпуски из своей загруженной таблицы, а не подобрать новые."""

    query = text or ""
    return bool(_TABLE_REF.search(query) and _CHECK_WORDS.search(query))


def _parse_date(value: str) -> date | None:
    match = _DATE.search(value or "")
    if not match:
        return None
    try:
        if match[1]:
            return date(int(match[3]), int(match[2]), int(match[1]))
        return date(int(match[6]), _MONTHS[match[5].lower()], int(match[4]))
    except ValueError:
        return None


def _series_key(value: str) -> str:
    """«БО-004Р-08» и «BO-004P-08» — один выпуск: латиница и кириллица в номере смешиваются."""

    table = str.maketrans("РРОВСАЕКМНТХ", "PPOBCAEKMHTX")
    return re.sub(r"[\s\-]", "", (value or "").upper().translate(table))


def _agency(value: str) -> str:
    lower = (value or "").lower()
    return next((name for key, name in _AGENCIES if key in lower), value.strip())


def _display_rating(value: str) -> str:
    grade = re.sub(r"^ru", "", (value or "").strip(), flags=re.IGNORECASE)
    return re.sub(r"\(RU\)$", "", grade, flags=re.IGNORECASE).strip()


def _rows(table: dict[str, Any]) -> list[dict[str, str]]:
    columns = [str(column) for column in table.get("columns") or []]
    lower = [column.lower() for column in columns]

    def col(*names: str) -> int | None:
        return next((i for i, column in enumerate(lower) if any(name in column for name in names)), None)

    i_name, i_issuer, i_maturity = col("выпуск", "назван", "бумага", "облигац"), col("эмитент", "компан"), col("погаш")
    rows = []
    for raw in table.get("rows") or []:
        cells = [str(raw.get(column, "")) for column in columns] if isinstance(raw, dict) else [str(cell) for cell in raw]
        isin = next((m.upper() for cell in cells for m in ISIN_RE.findall(cell)), "")
        if not isin:
            continue
        name = cells[i_name].strip() if i_name is not None and i_name < len(cells) else isin
        rows.append({
            "isin": isin,
            "name": name or isin,
            "issuer": cells[i_issuer].strip() if i_issuer is not None and i_issuer < len(cells) else "",
            "maturity": cells[i_maturity].strip() if i_maturity is not None and i_maturity < len(cells) else "",
        })
    return rows[:MAX_ROWS]


def _issuer_word(row: dict[str, str]) -> str:
    source = row["issuer"] or re.split(r"\s+(?:БО|\d)", row["name"], maxsplit=1)[0]
    source = re.sub(r"\b(?:ООО|ПАО|АО|ГК|ОАО|ЗАО|МФК)\b|[«»\"']", " ", source)
    words = [w for w in re.split(r"\s+", source) if len(w) >= 3]
    return words[0] if words else ""


async def _rating(knowledge: Any, row: dict[str, str]) -> dict[str, Any] | None:
    """Рейтинг выпуска по ISIN; если реестр выпуск не знает — рейтинг компании. Из агентств берём худший."""

    from .portfolio_builder import _pick_rating

    async def lookup(query: str) -> list[dict[str, Any]]:
        try:
            payload = json.loads(await knowledge.call("lookup_credit_ratings", {"query": query}))
        except Exception:  # noqa: BLE001 — недоступный реестр не означает «рейтинга нет»
            return []
        return [m for m in payload.get("matches") or [] if isinstance(m, dict)]

    by_isin = [m for m in await lookup(row["isin"]) if str(m.get("isin", "")).upper() == row["isin"]]
    picked = _pick_rating(by_isin, row["name"])
    if picked:
        return {**picked, "level": "выпуск"}
    word = _issuer_word(row).lower().replace("ё", "е")
    if not word:
        return None
    named = [m for m in await lookup(_issuer_word(row)) if word in
             f"{m.get('object_name', '')} {m.get('subject_name', '')}".lower().replace("ё", "е")]
    same_issue = [m for m in named if str(m.get("isin", "")).upper() == row["isin"]]
    issuer_level = [m for m in named if not str(m.get("isin", "")).strip()]
    picked = _pick_rating(same_issue, row["name"]) or _pick_rating(issuer_level, row["name"])
    return {**picked, "level": "выпуск" if same_issue and picked in same_issue else "компания"} if picked else None


async def _offer(knowledge: Any, row: dict[str, str], names: dict[str, str]) -> dict[str, Any] | None:
    """Дата оферты из загруженных документов: фрагмент должен называть этот выпуск."""

    try:
        payload = json.loads(await knowledge.call("search_documents", {
            "query": f"оферта {row['name']} {row['isin']}", "limit": 8}))
    except Exception:  # noqa: BLE001
        return None
    series = _series_key(row["name"])
    for hit in payload.get("results") or []:
        text = str(hit.get("excerpt", ""))
        if row["isin"] not in text.upper() and (not series or series not in _series_key(text)):
            continue
        match = _OFFER_DATE.search(text)
        when = _parse_date(match[1]) if match else None
        if when is None:
            continue
        doc = str(hit.get("document_id", ""))
        return {"date": when, "page": int(hit.get("page") or 0),
                "file": names.get(doc) or str(hit.get("title", "")) or "загруженный документ"}
    return None


def _months_until(when: date, today: date) -> int:
    return (when.year - today.year) * 12 + when.month - today.month


def _fmt(when: date) -> str:
    return when.strftime("%d.%m.%Y")


def _join(items: list[str]) -> str:
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " и " + items[-1]


async def compare_uploaded_table(
    *,
    knowledge: Any,
    declaration: Any,
    publish: Callable[[dict[str, Any]], Any],
    event_sink: Callable[[dict[str, Any]], None] | None = None,
    today: date | None = None,
) -> str:
    today = today or date.today()

    def event(eid: str, tool: str, label: str, status: str, detail: str | None = None) -> None:
        if event_sink:
            event_sink({"id": eid, "tool": tool, "label": label, "status": status, "detail": detail, "url": None})

    event("table-docs", "list_documents", "Открываю вашу таблицу", "running")
    try:
        documents = json.loads(await knowledge.call("list_documents", {}))["documents"]
    except Exception:  # noqa: BLE001
        documents = []
    names = {str(d.get("document_id")): str(d.get("filename") or d.get("title") or "") for d in documents}
    tables = [d for d in documents if str(d.get("filename", "")).lower().endswith(TABULAR)]
    if not tables:
        event("table-docs", "list_documents", "Открываю вашу таблицу", "done")
        return ("В базе знаний нет загруженной таблицы с выпусками. Загрузите файл XLSX или CSV со столбцом ISIN "
                "в разделе «База знаний», и я сравню выпуски с профилем.")
    source = tables[0]  # список отсортирован по дате загрузки, берём последнюю таблицу
    try:
        table = json.loads(await knowledge.call("read_csv_document",
                                                {"document_id": source["document_id"], "limit": 50}))
    except Exception:  # noqa: BLE001
        table = {}
    rows = _rows(table)
    event("table-docs", "list_documents", "Открываю вашу таблицу", "done", source.get("filename"))
    if not rows:
        return (f"В файле «{source.get('filename')}» не нашёл ISIN выпусков. Добавьте столбец ISIN, "
                "тогда проверю рейтинги и оферты.")

    event("table-ratings", "lookup_credit_ratings", "Проверяю рейтинги в реестрах", "running")
    ratings = await asyncio.gather(*(_rating(knowledge, row) for row in rows))
    event("table-ratings", "lookup_credit_ratings", "Проверяю рейтинги в реестрах", "done")
    event("table-offers", "search_documents", "Ищу оферты в документах", "running")
    offers = await asyncio.gather(*(_offer(knowledge, row, names) for row in rows))
    event("table-offers", "search_documents", "Ищу оферты в документах", "done")

    floor = str(getattr(declaration, "min_rating", "") or "A-")
    horizon = int(getattr(declaration, "horizon_months", 0) or 0)
    table_rows, fits, below, unknown, long = [], [], [], [], []
    for row, rating, offer in zip(rows, ratings, offers):
        maturity = _parse_date(row["maturity"])
        grade = _display_rating(str(rating.get("rating", ""))) if rating else ""
        if not rating:
            verdict = "Рейтинг не найден"
            unknown.append(row["name"])
        elif _rating_score(grade) < _rating_score(floor):
            verdict = f"Ниже порога {floor}"
            below.append(f"{row['name']} ({grade})")
        elif horizon and maturity and _months_until(maturity, today) > horizon:
            verdict = "Срок дольше горизонта"
            long.append(row["name"])
        else:
            verdict = "Подходит"
            fits.append(f"{row['name']} ({grade})")
        rating_cell = (f"{grade}, {_agency(str(rating.get('agency', '')))}"
                       + (", рейтинг компании" if rating.get("level") == "компания" else "")) if rating else "Нет в реестрах"
        offer_cell = f"{_fmt(offer['date'])}, стр. {offer['page']}" if offer and offer["page"] else (
            _fmt(offer["date"]) if offer else "Нет в документах")
        table_rows.append([row["name"], row["isin"], rating_cell, verdict, offer_cell])

    future = [(offer, row) for offer, row in zip(offers, rows) if offer and offer["date"] >= today]
    nearest = min(future, key=lambda pair: pair[0]["date"]) if future else None
    notes = (f"Порог рейтинга {floor} и горизонт {horizon} мес. взяты из вашего профиля. Рейтинги из реестров "
             "Банка России и агентств, из нескольких оценок берётся худшая. Даты оферт из загруженных документов."
             if horizon else f"Порог рейтинга {floor} из вашего профиля. Даты оферт из загруженных документов.")
    publish({"title": TABLE_TITLE, "columns": ["Выпуск", "ISIN", "Рейтинг", "Профиль", "Оферта"],
             "rows": table_rows, "notes": notes})

    count = len(rows)
    word = {1: "один выпуск", 2: "два выпуска", 3: "три выпуска", 4: "четыре выпуска"}.get(count, f"{count} выпусков")
    lines = [f"Проверил {word} из файла «{source.get('filename')}» по вашему профилю с минимальным рейтингом {floor}."]
    if fits:
        lines.append(("Профилю подходит " if len(fits) == 1 else "Профилю подходят ") + _join(fits) + ".")
    if below:
        lines.append("Ниже порога " + _join(below) + (", такой выпуск в профиль не входит." if len(below) == 1
                                                      else ", такие выпуски в профиль не входят."))
    if long:
        lines.append("Погашение позже вашего горизонта у " + _join(long) + ".")
    if unknown:
        lines.append("Рейтинг в реестрах не нашёл у " + _join(unknown) + ", без рейтинга выпуск не беру.")
    if nearest:
        offer, row = nearest
        page = f", страница {offer['page']}" if offer["page"] else ""
        lines.append(f"Ближайшая оферта у {row['name']} {_fmt(offer['date'])}, источник «{offer['file']}»{page}.")
    elif not any(offers):
        lines.append("Дат оферт в загруженных документах не нашёл.")
    lines.append("Чтобы купить, напишите номер строки, например «подготовь покупку одного лота второго выпуска».")
    return "\n\n".join(lines)


def table_purchase_command(text: str, table: Any) -> str | None:
    """«Подготовь покупку одного лота второго выпуска» по таблице сравнения → покупка по ISIN этой строки."""

    from .purchase import is_purchase_request
    from .security import is_order_preparation_request

    if table is None or getattr(table, "title", "") != TABLE_TITLE:
        return None
    query = text or ""
    if not (is_purchase_request(query) or (is_order_preparation_request(query) and re.search(r"покупк", query, re.I))):
        return None
    if ISIN_RE.search(query):
        return None
    index = _ordinal(query)
    columns = [str(c).lower() for c in table.columns]
    if index is None or "isin" not in columns:
        return None
    rows = list(table.rows)
    if not rows or not (-1 <= index < len(rows)):
        return None
    isin = str(rows[index][columns.index("isin")])
    if not ISIN_RE.fullmatch(isin):
        return None
    lots, pieces = _lots(query), _pieces(query)
    amount = f"{lots} лот" if lots else f"{pieces} штук" if pieces else ""
    if not amount:
        word = re.search(r"\b(" + "|".join(NUMBER_WORDS) + r")\s+(?:облигац\w*|бумаг\w*|штук\w*)", query, re.I)
        amount = f"{NUMBER_WORDS[word[1].lower()]} штук" if word else ""
    return " ".join(f"Купи {amount} {isin}".split())

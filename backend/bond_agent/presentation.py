from __future__ import annotations

import json
import re
from typing import Any


TOOL_PREVIEW_LINE_CHARS = 50
TOOL_PREVIEW_MAX_LINES = 8


TOOL_LABELS = {
    "invest_get_bond": "данные T‑Invest",
    "invest_list_bonds": "каталог T‑Invest",
    "invest_find_instrument": "поиск в T‑Invest",
    "invest_get_market_values": "рыночные данные T‑Invest",
    "invest_get_order_price": "предварительный расчёт T‑Invest",
    "invest_get_max_lots": "проверку доступного количества",
    "invest_create_order": "отправку заявки",
    "lookup_credit_ratings": "проверку кредитных рейтингов",
    "web_fetch": "проверку источника",
    "rag_search": "поиск в базе знаний",
    "rag_index_url": "сохранение источника в базе знаний",
    "list_documents": "список документов",
    "search_documents": "поиск по документам",
    "read_csv_document": "чтение таблицы",
    "publish_table": "таблицу",
    "prepare_sandbox_buy_order": "карточку заявки",
    "prepare_trade_order": "карточку заявки",
    "get_declaration": "профиль клиента",
    "save_declaration_draft": "сохранение черновика",
}
UNKNOWN_TOOL_RE = re.compile(
    r"`?(?:invest|rag)_[a-z0-9_]+`?|`?(?:web_fetch|lookup_credit_ratings|"
    r"list_documents|search_documents|read_csv_document|publish_table|prepare_sandbox_buy_order|prepare_trade_order|"
    r"get_declaration|save_declaration_draft)`?",
    re.IGNORECASE,
)


def _short_preview_line(value: Any, max_chars: int) -> str:
    text = re.sub(r"\s+", " ", str(value or "")).strip()
    if len(text) <= max_chars:
        return text
    return text[: max(1, max_chars - 1)].rstrip() + "…"


def compact_preview_lines(
    values: list[Any],
    *,
    max_chars: int = TOOL_PREVIEW_LINE_CHARS,
    max_lines: int = TOOL_PREVIEW_MAX_LINES,
) -> list[str]:
    """Return a small, UI-safe preview instead of a raw tool payload."""

    lines = [_short_preview_line(value, max_chars) for value in values]
    lines = [line for line in lines if line]
    visible = lines[:max_lines]
    if len(lines) > max_lines:
        visible.append(f"… ещё {len(lines) - max_lines}")
    return visible


def _json_payload(value: str | dict[str, Any]) -> Any:
    if isinstance(value, dict):
        payload: Any = value
    else:
        try:
            payload = json.loads(value)
        except (TypeError, json.JSONDecodeError):
            return value

    if not isinstance(payload, dict):
        return payload
    content = payload.get("content")
    if isinstance(content, list):
        for item in content:
            if not isinstance(item, dict) or item.get("type") != "text":
                continue
            try:
                return json.loads(str(item.get("text", "{}")))
            except json.JSONDecodeError:
                return str(item.get("text", ""))
    return payload


def _market_preview(payload: dict[str, Any]) -> list[str]:
    lines: list[str] = []
    for instrument in payload.get("instruments") or []:
        if not isinstance(instrument, dict):
            continue
        values: dict[str, str] = {}
        for item in instrument.get("values") or []:
            if not isinstance(item, dict):
                continue
            raw = item.get("value")
            value = raw.get("value", "") if isinstance(raw, dict) else raw
            values[str(item.get("type", ""))] = str(value or "")
        ticker = instrument.get("ticker") or instrument.get("instrumentId") or "Инструмент"
        price = values.get("INSTRUMENT_VALUE_LAST_PRICE", "—")
        bond_yield = values.get("INSTRUMENT_VALUE_YIELD", "—")
        lines.append(f"{ticker} · цена {price} · доходность {bond_yield}")
    return lines


def _rating_preview(payload: dict[str, Any]) -> list[str]:
    matches = payload.get("matches") or []
    lines: list[str] = []
    for row in matches:
        if not isinstance(row, dict):
            continue
        object_name = row.get("object_name") or row.get("isin") or payload.get("query")
        subject_name = row.get("subject_name")
        agency = row.get("agency") or "агентство не указано"
        rating = row.get("rating") or "рейтинг не указан"
        rating_date = row.get("date")
        outlook = row.get("outlook")
        lines.append(f"Объект: {object_name or 'не указан'}")
        if subject_name and subject_name != object_name:
            lines.append(f"Эмитент: {subject_name}")
        lines.append(f"Рейтинг: {agency} · {rating}")
        if rating_date:
            lines.append(f"Дата: {rating_date}")
        if outlook and str(outlook).lower() not in {"не указан", "не указано", ""}:
            lines.append(f"Прогноз: {outlook}")
        break

    if lines:
        return lines

    query = payload.get("query") or "выпуск"
    errors = [row for row in payload.get("errors") or [] if isinstance(row, dict)]
    checked = [row for row in payload.get("checked_sources") or [] if isinstance(row, dict)]
    lines.append(f"Объект: {query}")
    if checked:
        lines.append("Причина: в официальном реестре совпадений нет")
        agencies = ", ".join(str(row.get("agency", "")) for row in checked if row.get("agency"))
        if agencies:
            lines.append(f"Проверено: {agencies}")
    elif errors:
        lines.append("Причина: источники рейтингов не ответили")
    else:
        lines.append("Причина: совпадений по выпуску не найдено")
    if errors:
        first = errors[0]
        agency = first.get("agency") or "Источник"
        reason = first.get("error") or "недоступен"
        lines.append(f"{agency}: {reason}")
    return lines


def compact_tool_preview(
    name: str,
    result: str | dict[str, Any],
    *,
    max_chars: int = TOOL_PREVIEW_LINE_CHARS,
    max_lines: int = TOOL_PREVIEW_MAX_LINES,
) -> list[str]:
    """Extract human-readable rows from common tool results."""

    payload = _json_payload(result)
    if not isinstance(payload, dict) or payload.get("error") or payload.get("isError"):
        return []

    lines: list[Any] = []
    if name == "invest_get_market_values":
        lines = _market_preview(payload)
    elif name == "lookup_credit_ratings":
        lines = _rating_preview(payload)
    elif name in {"invest_list_bonds", "invest_find_instrument"}:
        for row in payload.get("instruments") or []:
            if not isinstance(row, dict):
                continue
            ticker = row.get("ticker") or row.get("isin") or "Выпуск"
            name_value = row.get("name") or "без названия"
            maturity = row.get("maturityDate")
            suffix = f" · до {maturity}" if maturity else ""
            lines.append(f"{ticker} · {name_value}{suffix}")
    elif name in {"rag_search", "search_documents"}:
        for row in payload.get("results") or []:
            if not isinstance(row, dict):
                continue
            title = row.get("title") or row.get("source") or row.get("url") or "Фрагмент"
            excerpt = row.get("text") or row.get("content") or row.get("snippet") or ""
            lines.append(f"{title} · {excerpt}" if excerpt else title)
    elif name == "list_documents":
        for row in payload.get("documents") or []:
            if isinstance(row, dict):
                lines.append(row.get("title") or row.get("name") or row.get("url") or "Документ")
            else:
                lines.append(row)
    elif name == "read_csv_document":
        columns = payload.get("columns") or []
        if columns:
            lines.append("Колонки: " + ", ".join(str(column) for column in columns))
        for row in payload.get("rows") or []:
            if isinstance(row, list):
                lines.append(" · ".join(str(value) for value in row))
    elif name == "web_fetch":
        lines = [payload.get("title") or payload.get("url") or "Страница прочитана"]
    elif name == "rag_index_url":
        lines = [payload.get("title") or payload.get("url") or "Источник сохранён"]
    else:
        rows = payload.get("instruments") or payload.get("items") or payload.get("results")
        if isinstance(rows, list):
            for row in rows:
                if isinstance(row, dict):
                    preferred = [
                        row.get("ticker") or row.get("isin") or row.get("name"),
                        row.get("name"),
                        row.get("maturityDate"),
                    ]
                    lines.append(" · ".join(str(value) for value in preferred if value))
                else:
                    lines.append(row)
        else:
            preferred_keys = ("ticker", "isin", "name", "maturityDate", "price", "yield")
            lines = [
                f"{key}: {payload[key]}"
                for key in preferred_keys
                if payload.get(key) not in (None, "")
            ]

    return compact_preview_lines(lines, max_chars=max_chars, max_lines=max_lines)


CJK_RE = re.compile("[\u2e80-\u303f\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\uff00-\uffef]+")


def _plain_answer(text: str) -> str:
    """Ответ модели без обёртки и чужих знаков.

    Слабые модели иногда присылают ответ как JSON {"content": "…", "refusal": false}
    или вставляют иероглифы в русский текст — клиент этого видеть не должен.
    """

    stripped = (text or "").strip()
    if stripped.startswith("{") and stripped.endswith("}"):
        try:
            data = json.loads(stripped)
        except ValueError:
            data = None
        if isinstance(data, dict):
            for key in ("content", "answer", "text", "message", "response"):
                if isinstance(data.get(key), str) and data[key].strip():
                    stripped = data[key].strip()
                    break
    cleaned = CJK_RE.sub("", stripped)
    return re.sub(r"[ \t]{2,}", " ", cleaned) if cleaned != stripped else stripped


def humanize_agent_response(text: str) -> str:
    """Hide implementation vocabulary from the user-facing assistant answer."""

    result = TOOL_PROTOCOL_RE.sub("", _plain_answer(text))
    result = re.sub(
        r"\s*\(`?(?:floatingCouponFlag|couponQuantityPerYear|amortizationFlag|"
        r"perpetualFlag|apiTradeAvailableFlag|forQualInvestorFlag|classCode)"
        r"\s*=\s*[^`)]+`?\)",
        "",
        result,
        flags=re.IGNORECASE,
    )
    for technical_name, label in TOOL_LABELS.items():
        result = re.sub(
            rf"`?{re.escape(technical_name)}`?",
            label,
            result,
            flags=re.IGNORECASE,
        )
    result = UNKNOWN_TOOL_RE.sub("внутренний источник данных", result)
    replacements = {
        "T-Invest MCP": "T‑Invest",
        "T‑Invest MCP": "T‑Invest",
        "ticker_classCode": "тикер",
        "accountId": "счёт",
        "instrumentId": "идентификатор инструмента",
        "INSTRUMENT_VALUE_YIELD": "показатель доходности",
        "PRICE_TYPE_CURRENCY": "цена в рублях",
        "PRICE_TYPE_POINT": "цена в пунктах",
        "ORDER_TYPE_LIMIT": "лимитная заявка",
        "ORDER_DIRECTION_BUY": "покупка",
        " (ACI)": "",
    }
    for technical_name, label in replacements.items():
        result = re.sub(
            rf"`?{re.escape(technical_name)}`?",
            label,
            result,
            flags=re.IGNORECASE,
        )
    result = re.sub(r"\(режим\s+TQCB\s*—\s*", "(", result, flags=re.IGNORECASE)
    result = re.sub(r"\bTQCB\b", "основной режим торгов", result)
    result = re.sub(
        r"\(данные T[‑-]Invest,\s*режим основной режим торгов[^)]*\)",
        "(данные T‑Invest)",
        result,
        flags=re.IGNORECASE,
    )
    result = result.replace("торги доступны через API", "торги доступны")
    result = result.replace("через API", "через T‑Invest")
    result = re.sub(r"\bMCP\b|\bAPI\b", "источник данных", result, flags=re.IGNORECASE)
    result = re.sub(r"\b(?:тулы?|tools?)\b", "проверки", result, flags=re.IGNORECASE)
    result = re.sub(
        r"^- \*\*Торги:\*\*.*$",
        "- **Торги:** доступны через T‑Invest",
        result,
        flags=re.MULTILINE,
    )
    result = re.sub(
        r"^- \*\*Плечо \(dlongClient\):\*\*.*\n?",
        "",
        result,
        flags=re.MULTILINE | re.IGNORECASE,
    )
    result = result.replace("(quarterly)", "(ежеквартально)")
    result = result.replace("(monthly)", "(ежемесячно)")
    result = result.replace("Дата офферты (колл)", "Возможное досрочное погашение")
    result = result.replace(
        "**Требуемый тест:** «Структурные доходные облигации» (structured_income_bonds)",
        "**Проверка знаний:** может потребоваться тест для сложных облигаций",
    )
    return result.strip()


TOOL_PROTOCOL_RE = re.compile(
    r"ernie:tool_call|<[/|]?(?:tool_call|function=|tool_response)|<\|(?:tool|python_tag)|\[/?TOOL_CALLS?\]"
    # Слабые модели пишут вызов инструмента текстом: {"tool": "…", "params": {…}} или {"name": "invest_…", …}.
    r'|\{\s*"(?:tool|tool_name|name|function|action|проверки)"\s*:\s*"[^"]{1,80}"\s*,\s*"(?:params|parameters|arguments|args|input)"\s*:\s*\{'
    r'|"(?:tool|name|function)"\s*:\s*"(?:invest|knowledge|search|prepare|publish)_\w+"',
    re.IGNORECASE,
)


def contains_tool_protocol(text: str) -> bool:
    return bool(TOOL_PROTOCOL_RE.search(text))

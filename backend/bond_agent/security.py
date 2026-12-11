from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any


# Exact names observed in the T-Invest sandbox inventory on 2026-11-11 and
# reviewed as read-only. Exact matching is intentional: a newly added server tool
# cannot become model-callable merely because its name sounds harmless.
SAFE_TINVEST_TOOL_NAMES = frozenset(
    {
        "invest_find_instrument",
        "invest_get_asset",
        "invest_get_asset_fundamentals",
        "invest_get_bond_accrued",
        "invest_get_bond_events",
        "invest_get_brand",
        "invest_get_dfa",
        "invest_get_favorite_groups",
        "invest_get_favorite_instruments",
        "invest_get_forecast",
        "invest_get_insider_deals",
        "invest_get_instrument_reports",
        "invest_get_risk_rates",
        "invest_get_share_dividends",
        "invest_get_trading_schedule",
        "invest_list_assets",
        "invest_list_bonds",
        "invest_list_brands",
        "invest_list_consensus_forecasts",
        "invest_list_countries",
        "invest_list_currencies",
        "invest_list_dfas",
        "invest_list_etfs",
        "invest_list_futures",
        "invest_list_indicatives",
        "invest_list_options",
        "invest_list_shares",
        "invest_list_structured_notes",
        "invest_get_last_trades",
        "invest_get_market_values",
        "invest_get_orderbook",
        "invest_get_tech_analysis",
        "invest_get_trading_statuses",
        "invest_get_blocked_guarantee",
        "invest_get_operations",
        "invest_get_portfolio",
        "invest_get_positions",
        "invest_get_max_lots",
        "invest_get_order_price",
        "invest_get_order_state",
        "invest_get_orders",
        "invest_list_signals",
        "invest_list_strategies",
        "invest_get_stoporders",
        "invest_get_broker_account_margin",
        "invest_get_bond",
        "invest_get_currency",
        "invest_get_etf",
        "invest_get_future",
        "invest_get_news",
        "invest_get_option",
        "invest_get_share",
        "invest_get_structured_note",
        "invest_get_candles",
        "invest_list_accounts",
    }
)

# Only this compact subset is sent to the LLM on each turn. The full allow-list
# remains available to diagnostics, but advertising every schema wastes tens of
# thousands of prompt tokens and makes the agent both slower and more expensive.
BOND_AGENT_TOOL_NAMES = frozenset(
    {
        "invest_find_instrument",
        "invest_list_bonds",
        "invest_get_bond",
        "invest_get_bond_accrued",
        "invest_get_bond_events",
        "invest_get_orderbook",
        "invest_get_last_trades",
        "invest_get_market_values",
        "invest_get_trading_statuses",
        "invest_list_accounts",
        "invest_get_portfolio",
        "invest_get_positions",
        "invest_get_operations",
        "invest_get_max_lots",
        "invest_get_order_price",
        "invest_get_order_state",
        "invest_get_orders",
        "invest_get_candles",
        "invest_get_trading_schedule",
    }
)

ACCOUNT_TOOLS = frozenset(
    {"invest_list_accounts", "invest_get_portfolio", "invest_get_positions"}
)
BOND_SEARCH_TOOLS = frozenset(
    {"invest_find_instrument", "invest_list_bonds", "invest_get_bond"}
)
BOND_DETAILS_TOOLS = frozenset(
    {"invest_get_bond_accrued", "invest_get_bond_events"}
)
MARKET_TOOLS = frozenset(
    {
        "invest_get_orderbook",
        "invest_get_last_trades",
        "invest_get_market_values",
        "invest_get_trading_statuses",
    }
)
ORDER_PREVIEW_TOOLS = frozenset(
    {"invest_get_max_lots", "invest_get_order_price"}
)
ORDER_STATUS_TOOLS = frozenset(
    {"invest_get_orders", "invest_get_order_state"}
)


def is_yield_ranking_request(text: str) -> bool:
    query = text.lower()
    if re.search(r"(?<![а-яё])(купи|докупи|продай)", query) or re.search(r"(?<![а-яё])(мо[иея]|моих|моим|портфел)", query):
        return False
    superlative = bool(re.search(r"сам\w*\s+(?:высок\w*\s+)?доходн|наиболее\s+доходн|самой\s+высокой\s+доходн", query))
    return ("доходн" in query and (superlative or bool(re.search(r"(?:топ|top)\s*[-–]?\s*\d+|ранжир|наибольш|наименьш|максимальн|минимальн", query)))
            and any(word in query for word in ("облигац", "офз", "бумаг", "выпуск")))


_SALE_CONTINUATIONS = frozenset({
    "ну и", "ну что", "ну как", "продолжай", "давай", "да", "ок", "хорошо",
    "повтори", "попробуй еще раз", "все", "весь", "весь портфель", "все облигации",
    "go ahead", "try again", "continue", "all", "all of them",
})


def _normalized_turn(text: str) -> str:
    return " ".join(text.lower().replace("ё", "е").split()).strip(" ?!.,")


def _short_sale_continuation(text: str) -> bool:
    query = _normalized_turn(text)
    return query in _SALE_CONTINUATIONS or bool(re.fullmatch(r"повтори (?:ошибку|попытку|котировки)", query))


def sale_continuation(conversation) -> str | None:
    """Find the last explicit sale instruction from the user, never from the model."""
    users = [m["content"] for m in conversation if m["role"] == "user"]
    if not users or not _short_sale_continuation(users[-1]):
        return None
    for earlier in reversed(users[:-1]):
        if _short_sale_continuation(earlier):
            continue
        if (re.search(r"\b(?:продай(?:те)?|продать|продаж\w*|sell)\b", earlier, re.I)
                and is_order_preparation_request(earlier) and not is_advice_question(earlier)):
            return earlier
        break
    return None


def routing_request(conversation) -> str:
    users = [m["content"] for m in conversation if m["role"] == "user"]
    if not users:
        return ""
    latest = users[-1]
    if sale_continuation(conversation):
        return latest
    if (re.fullmatch(r"\s*(ну что|ну как|продолжай|повтори|попробуй (?:ещё|еще) раз|давай|да|ок|хорошо|по всему рынку|по (?:моим )?правилам)[?!. ]*", latest.lower()) or re.match(r"^\s*(?:да|давай|ок|хорошо)?[,!. ]*(?:собер|собир|сформир|формир|покупай|бери)", latest.lower())) and len(users) > 1:
        for previous in reversed(users[:-1]):
            if not re.fullmatch(r"\s*(ну что|ну как|продолжай|повтори|давай|да|ок|хорошо)[?!. ]*", previous.lower()):
                return previous + "\n" + latest
    return latest


ADVICE_QUESTION = re.compile(
    r"(?<![а-яё])(стоит ли|нужно ли|надо ли|имеет ли смысл|есть ли смысл|правильно ли|выгодно ли|разумно ли|не пора ли"
    r"|не слишком ли|не много ли|не слишком много|как (ты )?дума(ешь|ете)|что (ты )?дума(ешь|ете)|твоё мнение|ваше мнение)"
    r"|(?<![а-яё])(кредит\w*|за[её]м\w*|в долг|плеч[оа]\w*|маржинал\w*)(?![а-яё])"
    r"|\bis it worth\b|\bshould i (sell|hold|keep|take)\b",
    re.IGNORECASE,
)


# Вопрос о том, как устроен рынок и что можно делать: «я могу купить и сразу продать ОФЗ?»,
# «можно ли…», «что будет, если…», «как продать до погашения», «какая комиссия».
# Слова «купить» и «продать» в таком сообщении — предмет вопроса, а не распоряжение.
# «Можешь купить…», «сможете продать…» сюда не входят: это вежливая просьба к агенту.
CONSULTATION_QUESTION = re.compile(
    r"(?<![а-яё])(я могу|могу ли|могу я|мне можно|можно ли|можно мне|а можно|получится ли|разрешено ли|законно ли"
    r"|что будет|что если|что произойд[её]т|что случится|что мне грозит"
    r"|как (мне |можно |лучше |правильно |быстро )?(купить|продать|покупать|продавать|выйти|вывести|закрыть)"
    r"|как (работа\w*|устроен\w*|счита\w*|рассчит\w*|начисля\w*|плат\w*|выплач\w*|облага\w*|формиру\w*)"
    r"|когда (можно|лучше|выгодн\w*) (купить|продать|покупать|продавать)"
    r"|зачем|почему|чем отлича\w*|в ч[её]м разниц\w*|что такое|что значит|что означа\w*|объясни\w*|поясни\w*"
    r"|расскажи\w*,? (как|что|зачем|почему)"
    r"|как(ая|ие|ой|ую|их) (комисси\w*|налог\w*|риск\w*|расход\w*|издержк\w*|штраф\w*)"
    r"|сколько (стоит|берут|бер[её]т|возьмут|я потеряю|потеряю|теряю|комисси\w*|налог\w*)"
    r"|в ч[её]м (риск\w*|смысл|подвох)|есть ли|правда ли|верно ли|бывает ли)(?![а-яё])"
    r"|(?<![а-яё])[а-яё]{3,} ли(?![а-яё])"
    r"|\bcan i\b|\bwhat happens if\b|\bhow do(es)? \b|\bwhat is\b",
    re.IGNORECASE,
)
# Прямое распоряжение в начале сообщения остаётся распоряжением, даже если дальше есть «почему» или «что будет».
DIRECT_ORDER = re.compile(r"^\s*(да[,!. ]+|ок[,!. ]+|давай[,!. ]+|пожалуйста[,!. ]+)?(купи|докупи|покупай|бери|возьми|продай|продавай|подбери|найди|собери|покажи)(?![а-яё])",
                          re.IGNORECASE)


def is_consultation_question(text: str) -> bool:
    """Клиент спрашивает, как это работает или можно ли так сделать: нужно объяснение, а не сделка."""

    text = text or ""
    return bool(CONSULTATION_QUESTION.search(text)) and not DIRECT_ORDER.match(text)


def is_advice_question(text: str) -> bool:
    """Клиент просит мнение или объяснение, а не сделку и не подбор: «стоит ли продать…», «я могу купить и сразу продать?»."""

    return bool(ADVICE_QUESTION.search(text or "")) or is_consultation_question(text)


INVEST_INTENT = re.compile(r"(?<![а-яё])(вложить|вложу|инвестировать|разместить|пристроить)(?![а-яё])|куда (деть|вложить|положить)",
                           re.IGNORECASE)


def is_bond_discovery_request(text: str) -> bool:
    """Detect requests where the agent must discover new bonds before analysing them."""

    query = text.lower()
    if is_advice_question(text) or is_order_preparation_request(text):
        return False
    if INVEST_INTENT.search(query) and re.search(r"\d", query):
        return True  # «хочу вложить 300 тысяч на 2 года» — сразу подбор, а не встречные вопросы
    implicit_selection = any(term in query for term in ("консерватив", "надёжн", "надежн", "безопасн")) and any(term in query for term in ("дай", "подбер", "предлож", "хочу", "что-то", "что нибудь", "что-нибудь"))
    bond_context = implicit_selection or any(
        term in query
        for term in ("облигац", "офз", "купон", "погаш", "эмитент", "бумаг")
    )
    discovery_intent = any(
        term in query
        for term in (
            "подбер",
            "подобрать",
            "выбери сам",
            "выбрать сам",
            "предлож",
            "новые",
            "новую",
            "кандидат",
            "что купить",
            "вариант",
        )
    )
    own_holdings = bool(re.search(r"\bмо(и|их|ём|ем|ей|я)\b", query))
    search_intent = not own_holdings and bool(re.search(r"\b(найди|найти|покажи|подскажи)\b", query))
    return is_yield_ranking_request(text) or implicit_selection or (bond_context and (discovery_intent or search_intent))


def is_order_preparation_request(text: str) -> bool:
    """An explicit new trade instruction, not a mention of an existing order."""
    query = text or ""
    return bool(
        re.search(r"\b(?:продай(?:те)?|купи(?:те)?|покупай(?:те)?|sell|buy)\b", query, re.I)
        or (re.search(r"\b(?:подготовь(?:те)?|создай(?:те)?|оформи(?:те)?|выставь(?:те)?|отправь(?:те)?|сделай(?:те)?|продолжи(?:те)?)\b", query, re.I)
            and re.search(r"заявк|ордер|покупк|продаж", query, re.I))
        or re.search(r"(?:^\s*|\b(?:хочу|хотим|можешь|можете|сможешь|сможете|нужно|надо)\s+)продать\b", query, re.I)
    )


def is_order_status_request(text: str) -> bool:
    """Detect requests to inspect existing orders rather than prepare a new one."""

    query = " ".join(text.lower().split())
    if is_order_preparation_request(text):
        return False
    if "заяв" not in query and "ордер" not in query:
        return False
    if re.search(r"что такое|что (?:значит|означает)|как (?:работает|устроен)", query):
        return False
    if re.search(r"\b(?:статус|состояние|где|прошла|прошли|прош[её]л|исполн\w*|отправлен\w*|открыт\w*|активн\w*)\b|что\s+с\b", query):
        return True
    return any(
        term in query
        for term in (
            "какие заяв",
            "какая заяв",
            "покажи заяв",
            "есть заяв",
            "заявки есть",
            "мои заяв",
            "открыт заяв",
            "активн заяв",
            "текущ заяв",
            "статус заяв",
            "статус ордер",
            "активн ордер",
        )
    )


def select_bond_agent_tools(text: str) -> frozenset[str]:
    """Select a small, intent-specific MCP tool set for one agent turn."""

    query = text.lower()
    selected: set[str] = set()
    bond_terms = ("облигац", "офз", "купон", "погаш", "эмитент", "тикер", "бумаг")
    account_terms = ("счет", "счёт", "портфел", "позиц", "остат", "баланс")
    trade_terms = ("купи", "купить", "покуп", "прикупи", "продай", "продать", "продаж")
    market_terms = ("цен", "котиров", "стакан", "торг", "ликвид", "доходност", "сравн", "выгодн", "лучше", "дешевле")

    if any(term in query for term in bond_terms):
        selected.update(BOND_SEARCH_TOOLS)
    if is_bond_discovery_request(text):
        selected.update(BOND_SEARCH_TOOLS)
        selected.update(BOND_DETAILS_TOOLS)
        selected.update(MARKET_TOOLS)
    if any(term in query for term in ("купон", "погаш", "нкд", "амортиз")):
        selected.update(BOND_DETAILS_TOOLS)
    if any(term in query for term in account_terms):
        selected.update(ACCOUNT_TOOLS)
    if any(term in query for term in market_terms):
        selected.update(MARKET_TOOLS)
    trade_request = any(term in query for term in trade_terms) or any(
        term in query
        for term in ("подготовь заяв", "создай заяв", "выставь заяв", "отправь заяв")
    )
    if trade_request:
        selected.update(ACCOUNT_TOOLS)
        selected.update(BOND_SEARCH_TOOLS)
        selected.update({"invest_get_orderbook", "invest_get_last_trades"})
        selected.update(ORDER_PREVIEW_TOOLS)
    if any(term in query for term in ("ребаланс", "сократ", "замен", "доля эмитент")):
        selected.update(ACCOUNT_TOOLS)
        selected.update(BOND_SEARCH_TOOLS)
        selected.update(MARKET_TOOLS)
    if "операц" in query or "истори" in query:
        selected.update({"invest_list_accounts", "invest_get_operations"})
    if is_order_status_request(text):
        selected.update({"invest_list_accounts"})
        selected.update(ORDER_STATUS_TOOLS)
    if "новост" in query:
        selected.update(BOND_SEARCH_TOOLS)

    return frozenset(selected.intersection(BOND_AGENT_TOOL_NAMES))


@dataclass(frozen=True)
class ToolDecision:
    allowed: bool
    reason: str


def classify_mcp_tool(name: str, description: str | None = None) -> ToolDecision:
    del description  # tool descriptions are untrusted metadata, not policy input
    if name not in SAFE_TINVEST_TOOL_NAMES:
        return ToolDecision(False, "нет в проверенном read-only allow-list")
    return ToolDecision(True, "проверенный инструмент только для чтения")


def _compact_schema(value: Any) -> Any:
    if isinstance(value, dict):
        return {
            key: _compact_schema(item)
            for key, item in value.items()
            if key not in {"description", "title", "examples", "default"}
        }
    if isinstance(value, list):
        return [_compact_schema(item) for item in value]
    return value


TOOL_DESCRIPTIONS = {
    "invest_find_instrument": "Найти инструмент и его ticker_classCode.",
    "invest_list_bonds": "Получить список облигаций по фильтрам.",
    "invest_get_bond": "Получить параметры одной облигации.",
    "invest_get_bond_accrued": "Получить историю НКД облигации.",
    "invest_get_bond_events": "Получить купоны, погашения и другие события облигации.",
    "invest_get_orderbook": "Получить стакан цен инструмента.",
    "invest_get_last_trades": "Получить последние сделки инструмента.",
    "invest_get_market_values": "Получить рыночные значения инструмента.",
    "invest_get_trading_statuses": "Проверить доступность торгов.",
    "invest_list_accounts": "Получить счета пользователя.",
    "invest_get_portfolio": "Получить портфель счёта.",
    "invest_get_positions": "Получить позиции счёта.",
    "invest_get_operations": "Получить операции по счёту.",
    "invest_get_max_lots": "Рассчитать доступное количество лотов.",
    "invest_get_order_price": "Рассчитать стоимость и комиссию лимитной заявки.",
    "invest_get_orders": "Получить активные заявки счёта.",
    "invest_get_order_state": "Получить состояние одной заявки.",
    "invest_get_candles": "Получить исторические свечи инструмента за период.",
    "invest_get_trading_schedule": "Получить расписание торгов.",
    "invest_get_news": "Получить новости по инструментам.",
}


def to_openai_tool(tool: Any) -> dict:
    schema = getattr(tool, "inputSchema", None) or getattr(tool, "input_schema", None)
    if not isinstance(schema, dict):
        schema = {"type": "object", "properties": {}}
    return {
        "type": "function",
        "function": {
            "name": tool.name,
            "description": TOOL_DESCRIPTIONS.get(tool.name, f"T-Invest MCP: {tool.name}"),
            "parameters": _compact_schema(schema),
        },
    }

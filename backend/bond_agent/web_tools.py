from __future__ import annotations

from typing import Any


WEB_INTENT_TERMS = (
    "http://",
    "https://",
    "web search",
    "websearch",
    "web fetch",
    "webfetch",
    "в интернете",
    "интернет",
    "веб-поиск",
    "веб поиск",
    "найди в сети",
    "поищи в сети",
    "сайт",
    "страниц",
    "источник",
    "релиз",
    "новост",
    "актуальн",
    "свежие данные",
    "парс",
)

DATETIME_INTENT_TERMS = (
    "сегодня",
    "сейчас",
    "текущая дата",
    "текущее время",
    "который час",
    "сколько времени",
    "до конца дня",
    "до конца недели",
    "до конца месяца",
    "до конца квартала",
    "до конца года",
)


def needs_web_tools(text: str) -> bool:
    """Return whether a turn can benefit from OpenRouter-operated web tools."""

    query = " ".join(text.lower().split())
    return any(term in query for term in WEB_INTENT_TERMS)


def needs_datetime_tool(text: str) -> bool:
    """Detect questions that need an exact current date or time."""

    query = " ".join(text.lower().split())
    return any(term in query for term in DATETIME_INTENT_TERMS)


def openrouter_datetime_tools(settings: Any, text: str) -> list[dict[str, str]]:
    """Expose OpenRouter Datetime only when exact temporal context is relevant."""

    if not getattr(settings, "openrouter_datetime_tool_enabled", True):
        return []
    if not needs_datetime_tool(text):
        return []
    return [{"type": "openrouter:datetime"}]


def openrouter_web_tools(settings: Any, text: str) -> list[dict[str, Any]]:
    """Build bounded OpenRouter server tools for a web-related turn.

    OpenRouter executes these tools inside the model request. They are intentionally
    advertised only for web intents so ordinary chat never incurs a search charge.
    """

    if not getattr(settings, "openrouter_web_tools_enabled", True):
        return []
    if not needs_web_tools(text):
        return []

    return [
        {
            "type": "openrouter:web_search",
            "parameters": {
                "engine": settings.openrouter_web_search_engine,
                "max_results": settings.openrouter_web_max_results,
                "max_total_results": settings.openrouter_web_max_total_results,
            },
        },
        {
            "type": "openrouter:web_fetch",
            "parameters": {
                "engine": settings.openrouter_web_fetch_engine,
                "max_content_tokens": settings.openrouter_web_fetch_max_content_tokens,
            },
        },
    ]

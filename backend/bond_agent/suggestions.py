from __future__ import annotations

from collections.abc import Mapping, Sequence
import json
from typing import Any


DEFAULT_QUESTION = "Подбери рублёвые облигации на 3 года с умеренным риском"
TABLE_QUESTION = (
    "Сколько я получу, если куплю этих облигаций по 1 000 ₽ "
    "со сроком погашения 3 года?"
)


def next_question(
    messages: Sequence[Mapping[str, Any]],
    has_pending_order: bool = False,
) -> str:
    """Build one useful composer prompt from the latest assistant result.

    This is intentionally deterministic: the suggestion appears instantly and does
    not spend an additional OpenRouter request merely to populate the composer.
    """

    if has_pending_order:
        return "Покажи итоговую стоимость заявки перед отправкой"

    assistant = next(
        (message for message in reversed(messages) if message.get("role") == "assistant"),
        None,
    )
    if assistant is None or not any(message.get("role") == "user" for message in messages):
        return DEFAULT_QUESTION
    if assistant.get("table_artifact"):
        return TABLE_QUESTION

    text = str(assistant.get("content") or "").lower()
    tools = {
        str(event.get("tool") or "")
        for event in assistant.get("tool_events") or []
        if isinstance(event, Mapping)
    }
    if "read_csv_document" in tools or any(word in text for word in ("csv", "таблиц")):
        return "Сравни строки этой таблицы и подготовь итоговый CSV"
    if "lookup_credit_ratings" in tools or any(
        word in text for word in ("рейтинг", "акра", "эксперт ра", "нкр")
    ):
        return "Какие из этих выпусков имеют самый высокий подтверждённый рейтинг?"
    if any(word in text for word in ("облигац", "офз", "купон", "погашен")):
        return TABLE_QUESTION
    if any(word in text for word in ("декларац", "риск", "горизонт")):
        return "Подбери облигации по этим ограничениям"
    return "Что логично проверить следующим шагом?"


def tab_completion_script(suggestion: str) -> str:
    """Return an invisible component script that accepts the suggestion with Tab."""

    encoded = json.dumps(suggestion, ensure_ascii=False).replace("</", "<\\/")
    return f"""
<script>
(() => {{
  const suggestion = {encoded};
  const parentWindow = window.parent;
  const parentDocument = parentWindow.document;
  const stateKey = "__bondAgentTabCompletion";
  const previous = parentWindow[stateKey];
  if (previous) {{
    parentDocument.removeEventListener("keydown", previous, true);
  }}

  const handler = (event) => {{
    if (
      event.key !== "Tab" || event.shiftKey || event.altKey ||
      event.ctrlKey || event.metaKey || event.isComposing
    ) {{
      return;
    }}
    const field = event.target.closest?.('[data-testid="stChatInput"] textarea');
    if (!field || field.disabled || field.value.trim()) {{
      return;
    }}

    event.preventDefault();
    event.stopPropagation();
    const setter = Object.getOwnPropertyDescriptor(
      parentWindow.HTMLTextAreaElement.prototype,
      "value"
    )?.set;
    if (!setter) {{
      return;
    }}
    setter.call(field, suggestion);
    field.dispatchEvent(new parentWindow.InputEvent("input", {{
      bubbles: true,
      composed: true,
      inputType: "insertText",
      data: suggestion,
    }}));
    field.setSelectionRange(suggestion.length, suggestion.length);
  }};

  parentDocument.addEventListener("keydown", handler, true);
  parentWindow[stateKey] = handler;
}})();
</script>
"""

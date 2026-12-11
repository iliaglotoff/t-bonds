from __future__ import annotations

from collections.abc import Sequence


def _truncate(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    if limit < 80:
        return text[:limit]
    head = int(limit * 0.7)
    tail = limit - head - 35
    return text[:head].rstrip() + "\n[…часть сообщения сокращена…]\n" + text[-tail:].lstrip()


def compact_conversation(
    conversation: Sequence[dict[str, str]],
    *,
    max_chars: int = 8_000,
    max_messages: int = 10,
) -> tuple[list[dict[str, str]], bool]:
    """Keep the newest useful context within a predictable prompt budget."""

    selected_reversed: list[dict[str, str]] = []
    remaining = max_chars
    for message in reversed(conversation):
        if len(selected_reversed) >= max_messages or remaining <= 0:
            break
        role = message.get("role", "")
        if role not in {"user", "assistant"}:
            continue
        content = str(message.get("content", "")).strip()
        if not content:
            continue
        if len(content) > remaining:
            if not selected_reversed:
                content = _truncate(content, remaining)
            else:
                break
        selected_reversed.append({"role": role, "content": content})
        remaining -= len(content)

    compacted = list(reversed(selected_reversed))
    valid_messages = [
        {"role": message.get("role", ""), "content": str(message.get("content", "")).strip()}
        for message in conversation
        if message.get("role") in {"user", "assistant"} and str(message.get("content", "")).strip()
    ]
    original_tail = valid_messages[-len(compacted) :] if compacted else []
    return compacted, len(compacted) < len(valid_messages) or compacted != original_tail


def conversation_size(conversation: Sequence[dict[str, str]]) -> int:
    return sum(
        len(str(message.get("content", "")))
        for message in conversation
        if message.get("role") in {"user", "assistant"}
    )


def auto_compact_conversation(
    conversation: Sequence[dict[str, str]],
    *,
    capacity_chars: int,
    trigger_pct: int = 85,
    target_pct: int = 55,
) -> tuple[list[dict[str, str]], bool]:
    if not 0 < target_pct < trigger_pct <= 100:
        raise ValueError("Context percentages must satisfy 0 < target < trigger <= 100")
    if conversation_size(conversation) * 100 < capacity_chars * trigger_pct:
        return [dict(message) for message in conversation], False
    target_chars = max(1, capacity_chars * target_pct // 100)
    compacted, _ = compact_conversation(conversation, max_chars=target_chars)
    return compacted, True

from __future__ import annotations


def preview_message(message: str, limit: int = 72) -> str:
    compact = " ".join(message.split())
    if len(compact) <= limit:
        return compact
    return compact[: max(1, limit - 1)].rstrip() + "…"


def move_to_front(messages: list[str], index: int) -> list[str]:
    if index < 0 or index >= len(messages):
        raise IndexError("Queue index is out of range")
    updated = list(messages)
    selected = updated.pop(index)
    updated.insert(0, selected)
    return updated


def remove_at(messages: list[str], index: int) -> list[str]:
    if index < 0 or index >= len(messages):
        raise IndexError("Queue index is out of range")
    updated = list(messages)
    updated.pop(index)
    return updated

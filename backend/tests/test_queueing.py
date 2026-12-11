import pytest

from bond_agent.queueing import move_to_front, preview_message, remove_at


def test_preview_is_compact() -> None:
    assert preview_message("  сообщение   с   пробелами ") == "сообщение с пробелами"
    assert preview_message("123456", limit=5) == "1234…"


def test_move_item_to_front_without_mutating_source() -> None:
    source = ["первое", "второе", "третье"]
    assert move_to_front(source, 2) == ["третье", "первое", "второе"]
    assert source == ["первое", "второе", "третье"]


def test_remove_item() -> None:
    assert remove_at(["первое", "второе"], 0) == ["второе"]
    with pytest.raises(IndexError):
        remove_at([], 0)

from bond_agent.context import auto_compact_conversation, compact_conversation, conversation_size


def test_keeps_latest_messages_under_budget() -> None:
    conversation = [
        {"role": "user", "content": "старое " * 1000},
        {"role": "assistant", "content": "ответ " * 1000},
        {"role": "user", "content": "актуальный вопрос"},
    ]
    compacted, changed = compact_conversation(conversation, max_chars=2000)

    assert changed is True
    assert compacted[-1]["content"] == "актуальный вопрос"
    assert sum(len(message["content"]) for message in compacted) <= 2000


def test_truncates_one_oversized_latest_message() -> None:
    compacted, changed = compact_conversation(
        [{"role": "user", "content": "x" * 5000}],
        max_chars=2000,
    )
    assert changed is True
    assert len(compacted[0]["content"]) <= 2000
    assert "сокращена" in compacted[0]["content"]


def test_auto_compacts_at_threshold() -> None:
    conversation = [
        {"role": "user", "content": "x" * 4000},
        {"role": "assistant", "content": "y" * 4000},
        {"role": "user", "content": "последний вопрос"},
    ]
    compacted, changed = auto_compact_conversation(
        conversation,
        capacity_chars=8000,
        trigger_pct=85,
        target_pct=55,
    )
    assert changed is True
    assert conversation_size(compacted) <= 4400
    assert compacted[-1]["content"] == "последний вопрос"


def test_auto_compact_leaves_small_context_untouched() -> None:
    conversation = [{"role": "user", "content": "коротко"}]
    compacted, changed = auto_compact_conversation(conversation, capacity_chars=8000)
    assert changed is False
    assert compacted == conversation

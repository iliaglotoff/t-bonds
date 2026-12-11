import asyncio
from types import SimpleNamespace

import pytest

from bond_agent.agent import BondAgent


class FakeAPIError(Exception):
    def __init__(self, message: str, status_code: int) -> None:
        super().__init__(message)
        self.status_code = status_code


class FakeCompletions:
    def __init__(self, failures: dict[str, Exception]) -> None:
        self.failures = failures
        self.calls: list[str] = []

    async def create(self, **request):
        model = request["model"]
        self.calls.append(model)
        if model in self.failures:
            raise self.failures[model]
        return SimpleNamespace(model=model, choices=[SimpleNamespace(message=SimpleNamespace(tool_calls=None, content="Готово"))])


def make_agent(failures: dict[str, Exception]) -> tuple[BondAgent, FakeCompletions]:
    agent = object.__new__(BondAgent)
    completions = FakeCompletions(failures)
    agent.client = SimpleNamespace(chat=SimpleNamespace(completions=completions))
    agent.settings = SimpleNamespace(
        openrouter_model="model/primary",
        openrouter_fallback_model_list=("model/first", "model/second"),
    )
    return agent, completions


def test_tries_all_fallbacks_in_order_until_one_succeeds() -> None:
    agent, completions = make_agent(
        {
            "model/primary": FakeAPIError("Too many requests", 429),
            "model/first": FakeAPIError("Bad gateway", 502),
        }
    )

    response, selected = asyncio.run(
        agent._completion_with_fallbacks({"messages": []}, "model/primary")
    )

    assert selected == "model/second"
    assert response.model == "model/second"
    assert completions.calls == ["model/primary", "model/first", "model/second"]


def test_stops_immediately_on_non_retryable_auth_error() -> None:
    agent, completions = make_agent(
        {"model/primary": FakeAPIError("Invalid API key", 403)}
    )

    with pytest.raises(FakeAPIError, match="Invalid API key"):
        asyncio.run(
            agent._completion_with_fallbacks({"messages": []}, "model/primary")
        )

    assert completions.calls == ["model/primary"]


def test_raw_tool_protocol_causes_model_failover():
    agent, completions = make_agent({})
    original = completions.create
    async def create(**request):
        if request["model"] == "model/primary":
            completions.calls.append(request["model"])
            return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(tool_calls=None, content="Начинаю ernie:tool_call invest_list_bonds"))])
        return await original(**request)
    completions.create = create
    _, model = asyncio.run(agent._completion_with_fallbacks({"messages": []}, "model/primary"))
    assert model == "model/first"
    assert completions.calls == ["model/primary", "model/first"]


def test_stalled_provider_is_cancelled_and_next_model_answers(monkeypatch):
    monkeypatch.setattr("bond_agent.agent.MODEL_RESPONSE_TIMEOUT_SECONDS", 0.01)
    agent, completions = make_agent({})
    original = completions.create
    cancelled = []

    async def create(**request):
        if request["model"] == "model/primary":
            completions.calls.append(request["model"])
            try:
                await asyncio.sleep(60)
            finally:
                cancelled.append(True)
        return await original(**request)

    completions.create = create
    _, model = asyncio.run(agent._completion_with_fallbacks({"messages": []}, "model/primary"))
    assert model == "model/first"
    assert cancelled == [True]
    assert completions.calls == ["model/primary", "model/first"]


def test_stream_delivers_text_before_generation_finishes_and_closes():
    agent, _ = make_agent({})
    snapshots = []
    released = asyncio.Event()
    closed = []
    first = "Купон — это выплата владельцу облигации. " * 4

    class Stream:
        def __aiter__(self):
            return self.chunks()

        async def chunks(self):
            yield SimpleNamespace(choices=[SimpleNamespace(delta=SimpleNamespace(content=first, tool_calls=None))])
            await asyncio.wait_for(released.wait(), timeout=1)
            yield SimpleNamespace(choices=[SimpleNamespace(delta=SimpleNamespace(content="Доходность учитывает цену покупки.", tool_calls=None))])

        async def close(self):
            closed.append(True)

    async def create(**request):
        assert request["stream"] is True
        assert "tools" not in request
        return Stream()

    agent.client.chat.completions.create = create

    def receive(text):
        snapshots.append(text)
        if text:
            released.set()

    response, _ = asyncio.run(agent._completion_with_fallbacks({"messages": []}, "model/primary", receive))
    assert len(snapshots) >= 2
    assert snapshots[0] and snapshots[0] != response.choices[0].message.content
    assert snapshots[-1] == response.choices[0].message.content
    assert closed == [True]


def test_stream_protocol_failure_resets_partial_text_before_fallback():
    agent, _ = make_agent({})
    snapshots = []
    closed = []

    class Stream:
        def __init__(self, model):
            self.model = model

        def __aiter__(self):
            return self.chunks()

        async def chunks(self):
            parts = ["Предварительный ответ. " * 5, "ernie:tool_call invest_list_bonds"] if self.model == "model/primary" else ["Безопасный ответ"]
            for text in parts:
                yield SimpleNamespace(choices=[SimpleNamespace(delta=SimpleNamespace(content=text, tool_calls=None))])

        async def close(self):
            closed.append(self.model)

    async def create(**request):
        return Stream(request["model"])

    agent.client.chat.completions.create = create
    result, model = asyncio.run(agent._completion_with_fallbacks({"messages": []}, "model/primary", snapshots.append))
    assert model == "model/first"
    assert "" in snapshots
    assert snapshots[-1] == result.choices[0].message.content == "Безопасный ответ"
    assert all("ernie:" not in text and "invest_" not in text for text in snapshots)
    assert closed == ["model/primary", "model/first"]


def test_reasoning_only_stream_times_out_before_response_deadline(monkeypatch):
    monkeypatch.setattr('bond_agent.agent.MODEL_FIRST_TEXT_TIMEOUT_SECONDS', 0.01)
    agent, _ = make_agent({})
    closed = []

    class Stream:
        def __init__(self, model):
            self.model = model

        def __aiter__(self):
            return self.chunks()

        async def chunks(self):
            if self.model == 'model/primary':
                while True:
                    yield SimpleNamespace(choices=[SimpleNamespace(delta=SimpleNamespace(content=None, tool_calls=None))])
                    await asyncio.sleep(0.001)
            else:
                yield SimpleNamespace(choices=[SimpleNamespace(delta=SimpleNamespace(content='Готовый ответ', tool_calls=None))])

        async def close(self):
            closed.append(self.model)

    async def create(**request):
        return Stream(request['model'])

    agent.client.chat.completions.create = create
    snapshots=[]
    _, model = asyncio.run(agent._completion_with_fallbacks({'messages': []}, 'model/primary', snapshots.append))
    assert model == 'model/first'
    assert snapshots[-1] == 'Готовый ответ'
    assert closed == ['model/primary', 'model/first']

@pytest.mark.parametrize("empty", [None, "", "  \n"])
def test_empty_provider_answer_tries_next_model(empty):
    agent, completions = make_agent({})
    original = completions.create
    async def create(**request):
        if request["model"] == "model/primary":
            completions.calls.append(request["model"])
            return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(tool_calls=None, content=empty))])
        return await original(**request)
    completions.create = create
    response, model = asyncio.run(agent._completion_with_fallbacks({"messages": []}, "model/primary"))
    assert model == "model/first"
    assert response.choices[0].message.content == "Готово"


def test_exhausted_model_deadline_still_identifies_model_source(monkeypatch):
    from bond_agent.errors import ModelResponseTimeout

    monkeypatch.setattr(BondAgent, "_unavailable_until", {})
    agent, completions = make_agent(
        {name: TimeoutError() for name in ("model/primary", "model/first", "model/second")}
    )
    with pytest.raises(ModelResponseTimeout):
        asyncio.run(agent._completion_with_fallbacks({"messages": []}, "model/primary"))
    assert completions.calls == ["model/primary", "model/first", "model/second"]


def test_paid_selected_model_is_retried_alone(monkeypatch):
    # «Используй только платную модель, которая сейчас выбрана»: никаких бесплатных запасных.
    monkeypatch.setattr("bond_agent.agent.asyncio.sleep", _no_sleep)
    agent, completions = make_agent({})
    agent.settings.openrouter_selected_model_only = True
    agent.settings.openrouter_model = "openai/gpt-4o-mini"
    original = completions.create
    failures = [FakeAPIError("Too many requests", 429), FakeAPIError("Bad gateway", 502)]

    async def create(**request):
        if failures:
            completions.calls.append(request["model"])
            raise failures.pop(0)
        return await original(**request)

    completions.create = create
    _, model = asyncio.run(agent._completion_with_fallbacks({"messages": []}, "openai/gpt-4o-mini"))
    assert model == "openai/gpt-4o-mini"
    assert completions.calls == ["openai/gpt-4o-mini"] * 3


def test_paid_selected_model_gives_up_after_three_attempts(monkeypatch):
    monkeypatch.setattr("bond_agent.agent.asyncio.sleep", _no_sleep)
    agent, completions = make_agent({"openai/gpt-4o-mini": FakeAPIError("Too many requests", 429)})
    agent.settings.openrouter_selected_model_only = True
    agent.settings.openrouter_model = "openai/gpt-4o-mini"
    with pytest.raises(FakeAPIError):
        asyncio.run(agent._completion_with_fallbacks({"messages": []}, "openai/gpt-4o-mini"))
    assert completions.calls == ["openai/gpt-4o-mini"] * 3


def test_settings_drop_fallbacks_for_paid_selection():
    from bond_agent.config import Settings
    settings = Settings(_env_file=None, openrouter_api_key="x", t_invest_token="t")
    assert settings.fallback_models_for("openai/gpt-4o-mini") == ()
    assert settings.fallback_models_for("openrouter/free") == settings.openrouter_fallback_model_list


async def _no_sleep(*args, **kwargs):
    return None

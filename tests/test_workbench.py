import asyncio
import json
from pathlib import Path
from uuid import uuid4

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from backend.app import create_app
from backend.contracts import AppError, Capabilities, Generate, Message, Model, PromptMessage, ProviderConfig, Settings
from backend.harness import Harness, prepare
from backend.providers import OpenAIProvider, PolyStrataProvider, ProviderError, ProviderEvent
from backend.store import Store, now


def packet(data):
    return "data: " + json.dumps(data) + "\n\n"


class Fake:
    def __init__(self, *, fail=False, stall=False):
        self.fail = fail
        self.stall = stall
        self.closed = False

    async def list_models(self):
        if self.fail:
            raise ProviderError("The local inference process is offline.", 503)
        return [Model(id="test-model", context=1024, capabilities=Capabilities())]

    async def count_prompt(self, _messages, _settings):
        return 24

    def generation_parameters(self, settings):
        return {"max_tokens": settings.max_tokens}

    async def stream(self, _messages, _settings):
        try:
            yield ProviderEvent("reasoning", text="Check the answer.")
            if self.stall:
                await asyncio.sleep(60)
            yield ProviderEvent("answer", text="42")
            yield ProviderEvent("finished", finish_reason="stop")
        finally:
            self.closed = True

    async def hardware_sample(self):
        return {}


def test_configuration_is_loopback_only():
    for value in ("https://example.com/v1", "http://localhost@evil.test/v1", "http://127.0.0.1:0/v1",
                  "http://127.0.0.1/v1?secret=x", "ftp://127.0.0.1/v1"):
        with pytest.raises(ValidationError):
            ProviderConfig(base_url=value)
    assert ProviderConfig(base_url="http://[::1]:8080/v1/").base_url == "http://[::1]:8080/v1"
    with pytest.raises(ValidationError):
        Settings(temperature=float("nan"))
    with pytest.raises(ValidationError):
        Settings(top_k=65)


def test_context_keeps_system_and_history_and_clamps_output():
    async def check():
        history = [
            Message(id=str(uuid4()), role="user", content="Earlier", created_at=now()),
            Message(id=str(uuid4()), role="assistant", content="Unfinished", status="cancelled", created_at=now()),
            Message(id=str(uuid4()), role="user", content="Current", created_at=now()),
        ]
        provider = Fake()
        model = (await provider.list_models())[0]
        plan = await prepare(provider, model, history, Settings(max_tokens=900, context_window=256,
                                                               system_prompt="Use SI units.", prompt_policy="efficient"))
        assert [message.role for message in plan.messages] == ["system", "user", "user"]
        assert plan.messages[0].content.startswith("Use SI units.")
        assert "computational efficiency" in plan.messages[0].content
        assert plan.context.included_message_ids == [history[0].id, history[2].id]
        assert plan.settings.max_tokens == 208
        with pytest.raises(AppError, match="support for top_k"):
            await prepare(provider, model, history, Settings(top_k=4))
        with pytest.raises(AppError, match="maximum context"):
            await prepare(provider, model, history, Settings(context_window=2048))

    asyncio.run(check())


def test_polystrata_responses_payload_and_telemetry():
    sent = {}

    def respond(request):
        sent.update(json.loads(request.content))
        return httpx.Response(200, headers={"content-type": "text/event-stream"}, text="".join([
            packet({"type": "response.reasoning_text.delta", "delta": "Check."}),
            packet({"type": "response.output_text.delta", "delta": "OK"}),
            packet({"type": "response.incomplete",
                    "response": {"incomplete_details": {"reason": "max_output_tokens"},
                                 "usage": {"input_tokens": 31, "input_tokens_details": {"cached_tokens": 0},
                                           "output_tokens": 80, "output_tokens_details": {"reasoning_tokens": 25}}},
                    "timings": {"predicted_per_second": 50}}),
        ]))

    async def check():
        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
            provider = PolyStrataProvider(client, ProviderConfig())
            return [event async for event in provider.stream(
                [PromptMessage(role="user", content="Test")],
                Settings(model="qwen4", reasoning="instant", max_tokens=80, temperature=0.21, top_p=0.8,
                         top_k=21, min_p=0.12, repetition_penalty=1.05, seed=19),
            )]

    events = asyncio.run(check())
    assert [event.type for event in events] == ["reasoning", "answer", "metrics", "finished"]
    assert events[-1].finish_reason == "length"
    assert events[2].metrics["cached_tokens"].value == 0
    assert events[2].metrics["reasoning_tokens"].value == 25
    assert "answer_tokens" not in events[2].metrics
    assert events[2].metrics["decode_tokens_per_second"].value == 50
    assert sent == {
        "model": "qwen4", "input": [{"role": "user", "content": "Test"}], "stream": True, "store": False,
        "max_output_tokens": 80, "temperature": 0.21, "top_p": 0.8, "top_k": 21, "min_p": 0.12,
        "repetition_penalty": 1.05, "seed": 19, "reasoning": {"effort": "none"},
    }


def test_experimental_thinking_budget_and_verbosity_are_independent():
    async def check():
        provider = PolyStrataProvider(None, ProviderConfig())
        assert provider.generation_parameters(Settings(provider_sampling_defaults=True)) == {"max_output_tokens": 2048}
        model = Model(id="qwen4", context=1024, capabilities=provider._capabilities("qwen4"))
        provider.count_prompt = Fake().count_prompt
        settings = Settings(reasoning="high", verbosity="concise", max_tokens=900, reasoning_budget_tokens=128,
                            provider_sampling_defaults=True)
        history = [Message(id="u", role="user", content="Give three examples.", created_at=now())]
        plan = await prepare(provider, model, history, settings)
        assert plan.context.provider_parameters == {
            "max_output_tokens": 900, "reasoning": {"effort": "high"}, "reasoning_budget_tokens": 128,
        }
        assert plan.messages[0].role == "system"
        assert "When the user leaves scope open" in plan.messages[0].content
        assert plan.messages[1].content == history[0].content
        limited = await prepare(provider, model, history, settings.model_copy(update={
            "context_window": 256, "reasoning_budget_tokens": 250,
        }))
        assert limited.context.requested_reasoning_budget == 250
        assert limited.context.effective_reasoning_budget == 78
        assert limited.context.answer_reserve_tokens == 104
        assert "Thinking threshold reduced" in limited.context.budget_notes[-1]

    asyncio.run(check())
    with pytest.raises(ValidationError):
        Settings(reasoning="instant", reasoning_budget_tokens=128)
    with pytest.raises(ValidationError):
        Settings(provider_sampling_defaults=True, seed=19)


def test_generic_stream_usage_fallback_and_interruption():
    requests = []

    def respond(request):
        body = json.loads(request.content)
        requests.append(body)
        if "stream_options" in body:
            return httpx.Response(400, json={"error": {"message": "stream_options is unsupported"}})
        return httpx.Response(200, headers={"content-type": "text/event-stream"}, text=packet(
            {"choices": [{"delta": {"content": "partial"}, "finish_reason": None}]}
        ))

    async def check():
        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
            provider = OpenAIProvider(client, ProviderConfig(kind="openai"))
            with pytest.raises(ProviderError, match="before reporting completion"):
                async for event in provider.stream([PromptMessage(role="user", content="a")], Settings(model="a")):
                    assert event.text == "partial"

    asyncio.run(check())
    assert len(requests) == 2
    assert "stream_options" not in requests[1]


def test_api_history_rename_edit_regenerate_and_restart(tmp_path: Path):
    path = tmp_path / "db.sqlite"
    factory = lambda *_: Fake()
    with TestClient(create_app(path, factory=factory), base_url="http://localhost") as api:
        assert api.get("/api/provider/status").json()["models"][0]["id"] == "test-model"
        conversation = api.post("/api/conversations").json()
        endpoint = "/api/conversations/" + conversation["id"]
        generated = api.post(endpoint + "/generate", json={"content": "Initial question"})
        assert generated.status_code == 200
        events = [json.loads(line[6:]) for line in generated.text.splitlines() if line.startswith("data: ")]
        assert [event["type"] for event in events] == [
            "generation_started", "reasoning_delta", "answer_delta", "generation_finished"
        ]
        original_user, original_assistant = api.get(endpoint).json()["messages"]
        assert original_assistant["reasoning"] == ""
        assert original_assistant["metrics"]["first_answer_ms"]["source"] == "app"
        api.post(endpoint + "/generate", json={"mode": "regenerate"}).raise_for_status()
        regenerated = api.get(endpoint).json()["messages"]
        assert regenerated[0]["id"] == original_user["id"]
        assert regenerated[1]["id"] != original_assistant["id"]
        api.post(endpoint + "/generate", json={"mode": "edit", "message_id": original_user["id"],
                                              "content": "Revised question"}).raise_for_status()
        api.patch(endpoint, json={"title": "Renamed"}).raise_for_status()
        assert api.get(endpoint).json()["title"] == "Renamed"
        assert api.get(endpoint).json()["messages"][0]["content"] == "Revised question"
        assert api.put("/api/settings", json=Settings(temperature=0.3).model_dump()).status_code == 200
    with TestClient(create_app(path, factory=factory), base_url="http://127.0.0.1") as restarted:
        assert restarted.get(endpoint).json()["messages"][1]["content"] == "42"
        assert restarted.get("/api/settings").json()["temperature"] == 0.3
        assert restarted.delete(endpoint).status_code == 204
        assert restarted.get(endpoint).status_code == 404


def test_cancellation_closes_upstream_and_persists_partial(tmp_path: Path):
    async def check():
        fake = Fake(stall=True)
        config = ProviderConfig()
        store = Store(tmp_path / "db.sqlite")
        store.initialize(config)
        conversation = store.create()
        harness = Harness(store)

        async def connected():
            return False

        job = await harness.start(conversation.id, Generate(content="Question"), fake, config, connected)
        assert (await asyncio.wait_for(job.events.get(), 2)).type == "reasoning_delta"
        with pytest.raises(AppError, match="already active"):
            await harness.start(conversation.id, Generate(content="Another"), fake, config, connected)
        job.stop()
        assert (await asyncio.wait_for(job.events.get(), 2)).type == "generation_cancelled"
        message = store.conversation(conversation.id).messages[-1]
        assert fake.closed and message.status == "cancelled" and message.reasoning == ""
        assert not harness.busy

    asyncio.run(check())


def test_offline_before_start_preserves_history_and_cross_origin_is_rejected(tmp_path: Path):
    with TestClient(create_app(tmp_path / "db.sqlite", factory=lambda *_: Fake(fail=True)),
                    base_url="http://127.0.0.1") as api:
        assert not api.get("/api/provider/status").json()["online"]
        assert api.post("/api/conversations", headers={"Origin": "https://foreign.test"}).status_code == 403
        view = api.post("/api/conversations").json()
        endpoint = "/api/conversations/" + view["id"]
        result = api.post(endpoint + "/generate", json={"content": "Retry me"})
        assert result.status_code == 503 and "offline" in result.json()["detail"]
        assert api.get(endpoint).json()["messages"] == []
        assert api.get("/api/health", headers={"Host": "foreign.test"}).status_code == 400

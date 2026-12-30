"""Model servers of other people: Ollama, LM Studio and llama.cpp."""
import asyncio
import json

import httpx
import pytest

from backend import app as app_module
from backend.contracts import PromptMessage, ProviderConfig, Settings
from backend.llama import SMALLEST, LlamaProvider
from backend.providers import make_provider, sized


@pytest.fixture(autouse=True)
def fresh():
    LlamaProvider.asked.clear()
    LlamaProvider.silent.clear()


def ask(respond, check):
    async def main():
        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
            return await check(make_provider(client, ProviderConfig(kind="openai", base_url="http://127.0.0.1:9/v1")))
    return asyncio.run(main())


def ollama(state, sent=None):
    able = {"small": ["completion", "tools", "thinking"], "eyes": ["completion", "vision"], "vectors": ["embedding"]}

    def respond(request):
        path = request.url.path
        if path == "/v1/models":
            return httpx.Response(200, json={"data": [{"id": name} for name in ("eyes", "vectors", "small")]})
        if path == "/api/version":
            return httpx.Response(200, json={"version": "0.32"})
        if path == "/api/ps":
            return httpx.Response(200, json={"models": [{"name": "small", "context_length": 16384}] if state.get("loaded") else []})
        if path == "/api/show":
            return httpx.Response(200, json={"capabilities": able[json.loads(request.content)["model"]]})
        if path == "/v1/chat/completions":
            state["loaded"] = True
            if sent is not None:
                sent.append(json.loads(request.content))
            line = {"choices": [{"delta": {"reasoning": "Hm.", "content": "Hi"}, "finish_reason": "stop"}]}
            if json.loads(request.content)["stream"]:
                return httpx.Response(200, headers={"content-type": "text/event-stream"}, text=f"data: {json.dumps(line)}\n\ndata: [DONE]\n\n")
            return httpx.Response(200, json={"choices": []})
        return httpx.Response(404, text="404 page not found")
    return respond


def test_ollama_says_what_each_model_can_do():
    models = ask(ollama({}), lambda provider: provider.list_models())
    assert [model.id for model in models] == ["small", "eyes"]      # tools first, and nothing that only makes embeddings
    small, eyes = (model.capabilities for model in models)
    assert small.native_tools and not small.images and small.reasoning == ("default", "instant")
    assert eyes.images and not eyes.native_tools and eyes.reasoning == ("default",)


def test_the_context_of_an_unloaded_model_is_found_by_loading_it():
    async def check(provider):
        model = (await provider.list_models())[0]
        assert model.context is None
        return (await sized(provider, model, Settings(model="small"))).context
    assert ask(ollama({}), check) == 16384


def test_a_server_that_never_tells_its_context_is_asked_once():
    sent = []

    def respond(request):
        sent.append(request.url.path)
        if request.url.path == "/v1/models":
            return httpx.Response(200, json={"data": [{"id": "plain"}]})
        return httpx.Response(200, json={"choices": []}) if request.method == "POST" else httpx.Response(404)

    async def check(provider):
        model = (await provider.list_models())[0]
        assert not model.capabilities.native_tools
        return [(await sized(provider, model, Settings(model="plain"))).context for _ in range(2)]
    assert ask(respond, check) == [SMALLEST, SMALLEST] and sent.count("/v1/chat/completions") == 1


def test_ollama_answers_without_thinking_when_asked():
    sent = []

    async def check(provider):
        await provider.list_models()
        for mode in ("instant", "default"):
            events = [event async for event in provider.stream([PromptMessage(role="user", content="Hello")], Settings(model="small", reasoning=mode))]
        return [(event.type, event.text) for event in events[:2]]
    assert ask(ollama({}, sent), check) == [("reasoning", "Hm."), ("answer", "Hi")]
    assert sent[0]["reasoning_effort"] == "none" and "reasoning_effort" not in sent[1] and "tools" not in sent[1]


def test_lm_studio_says_what_each_model_can_do():
    def respond(request):
        if request.url.path == "/v1/models":
            return httpx.Response(200, json={"data": [{"id": "a"}, {"id": "b"}]})
        if request.url.path == "/api/v0/models":
            return httpx.Response(200, json={"data": [{"id": "a", "type": "embeddings"}, {"id": "b", "type": "vlm", "capabilities": ["tool_use"], "loaded_context_length": 8192}]})
        return httpx.Response(200, json={"error": "Unexpected endpoint or method."})
    only, = ask(respond, lambda provider: provider.list_models())
    assert (only.id, only.context, only.capabilities.native_tools, only.capabilities.images) == ("b", 8192, True, True)


def test_core_finds_the_servers_on_this_pc(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    class Line:
        def close(self): pass

    async def connect(host, port):
        assert host == "127.0.0.1"
        if port != 11434:
            raise OSError("nobody")
        return None, Line()
    monkeypatch.setattr(app_module.asyncio, "open_connection", connect)
    app = app_module.create_app(tmp_path / "x.sqlite", transport=httpx.MockTransport(ollama({})))
    with TestClient(app, base_url="http://localhost") as client:
        assert client.get("/api/provider/find").json() == [
            {"name": "Ollama", "kind": "openai", "base_url": "http://127.0.0.1:11434/v1", "models": 2, "tools": 1}]

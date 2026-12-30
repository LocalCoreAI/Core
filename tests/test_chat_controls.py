from time import sleep
from uuid import UUID

import httpx
import pytest
from fastapi.testclient import TestClient

from backend.app import create_app
from backend.contracts import AppError, Capabilities, ContextReport, Generate, Model, ProviderConfig, Settings
from backend.engine_profiles import MODEL, PROFILES
from backend.providers import PolyStrataProvider, ProviderEvent
from backend.store import Store


def add_turn(store, chat, content):
    planned = store.plan(chat, Generate(content=content))
    state = ContextReport(included_message_ids=[], included_system_prompt=False, context_window=8192,
                          requested_max_tokens=32, effective_max_tokens=32)
    answer = store.begin(chat, planned, state, Settings(), ProviderConfig())
    answer.status, answer.finish_reason, answer.content = "complete", "stop", "A reply"
    store.save_message(chat, answer)
    return planned[-1]


def test_edit_only_changes_latest_prompt_and_never_removes_old_turns(tmp_path):
    store = Store(tmp_path / "edits.db")
    store.initialize(ProviderConfig())
    chat = store.create().id
    first = add_turn(store, chat, "First question")
    latest = add_turn(store, chat, "Second question")
    with pytest.raises(AppError, match="Only the latest") as rejected:
        store.plan(chat, Generate(mode="edit", message_id=UUID(first.id), content="Change the first question"))
    assert rejected.value.status == 409
    assert len(store.conversation(chat).messages) == 4
    plan = store.plan(chat, Generate(mode="edit", message_id=UUID(latest.id), content="Revised second question"))
    assert [item.content for item in plan] == ["First question", "A reply", "Revised second question"]


def test_summary_is_local_and_manual_rename_wins(tmp_path):
    class Titles:
        async def list_models(self):
            return [Model(id=MODEL, context=8192, capabilities=Capabilities())]

        async def summarize_title(self, messages, model):
            assert model == MODEL and '"How do Page tables work?"' in messages[-1].content
            return '"Virtual Memory Page Tables"'

    db = tmp_path / "titles.db"
    store = Store(db)
    with TestClient(create_app(db, factory=lambda *_: Titles()), base_url="http://localhost") as client:
        chat = client.post("/api/conversations").json()["id"]
        first = add_turn(store, chat, "How do Page tables work?")
        route = f"/api/conversations/{chat}"
        assert client.post(route + "/summarize-title").json() == {"changed": True}
        assert client.get(route).json()["title"] == "Virtual Memory Page Tables"
        assert client.post(route + "/summarize-title").json() == {"changed": False}
        client.patch(route, json={"title": "My Custom Name"}).raise_for_status()
        assert not store.save_automatic_title(chat, first.id, "Stale generated title")
        assert client.get(route).json()["title"] == "My Custom Name"


def test_context_control_switches_installed_profile_and_persists_selection(tmp_path):
    active = 8192

    def server(request):
        nonlocal active
        path = request.url.path
        if path == "/health":
            return httpx.Response(200, json={"service": "strata", "model": PROFILES[active],
                                             "max_context": active, "loaded": True})
        if path == "/v1/models":
            return httpx.Response(200, json={"data": [{"id": PROFILES[active], "context_length": active}]})
        if path == "/api/models":
            return httpx.Response(200, json={"models": [{"id": name, "context": n, "current": n == active}
                                                       for n, name in PROFILES.items()]})
        if path == "/api/models/load":
            assert request.method == "POST" and PROFILES[16384].encode() in request.content
            active = 16384
            return httpx.Response(200, json={"status": "loaded"})
        pytest.fail(f"Unexpected provider request {path}")

    db = tmp_path / "context.db"
    with TestClient(create_app(db, transport=httpx.MockTransport(server)), base_url="http://localhost") as client:
        client.put("/api/settings", json={"model": MODEL}).raise_for_status()
        assert client.get("/api/provider/status").json()["context_choices"] == list(PROFILES)
        assert client.put("/api/provider/context", json={"tokens": 65536}).status_code == 422
        switched = client.put("/api/provider/context", json={"tokens": 16384})
        switched.raise_for_status()
        assert switched.json()["provider"]["engine_context"] == 16384
        assert switched.json()["settings"]["model"] == ""
        assert Store(db).engine_context() == 16384


def test_a_chat_is_named_at_its_own_end(tmp_path):
    """A request of its own would push the chat out of the engine's memory."""
    asked = []

    class Local(PolyStrataProvider):
        def __init__(self):
            super().__init__(None, ProviderConfig(kind="polystrata", base_url="http://127.0.0.1:1/v1"), "")

        async def list_models(self):
            return [Model(id=MODEL, context=32768, capabilities=Capabilities())]

        async def count_prompt(self, *_, **__):
            return None

        async def summarize_title(self, messages, model):
            return "A title of its own"

        async def stream_with_tools(self, items, settings, tools, *, allow_calls, required_tool=None):
            asked.append((list(items), settings.model, tools))
            yield ProviderEvent("answer", text='"Blauer Himmel am Tag"' if "sidebar" in items[-1].content else "Wegen der Streuung.")
            yield ProviderEvent("finished", finish_reason="stop")

    local = Local()
    with TestClient(create_app(tmp_path / "inside.db", factory=lambda *_: local), base_url="http://localhost") as client:
        chat = client.post("/api/conversations").json()["id"]
        client.post(f"/api/conversations/{chat}/generate", json={"content": "Warum ist der Himmel blau?"}).raise_for_status()
        for _ in range(100):
            if (title := client.get(f"/api/conversations/{chat}").json()["title"]) == "Blauer Himmel am Tag":
                break
            sleep(.05)
        assert title == "Blauer Himmel am Tag"
        (first, *_), (naming, _, tools) = asked[0], asked[-1]
        assert naming[:len(first)] == first and naming[len(first)].content == "Wegen der Streuung." and tools == asked[0][2]

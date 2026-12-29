"""Memories and earlier chats: scope, updates, secrets, budget, and the switch that turns them off."""
import json

import pytest
from fastapi.testclient import TestClient
from test_images import engine

from backend import memory
from backend.app import create_app
from backend.contracts import AppError, Settings
from backend.store import Store
from backend.tool_registry import ToolContext, ToolFailure


@pytest.fixture
def app(tmp_path):
    seen = []
    path = tmp_path / "memory.db"
    with TestClient(create_app(path, transport=engine(seen)), base_url="http://localhost") as api:
        api.seen, api.store = seen, Store(path)
        yield api


def context(store, chat=None, project=None, memories=()):
    return ToolContext(Settings(), state=dict(store=store, chat=chat, project=project, message=None, memories=list(memories)))


def test_save_update_conflict_and_forget(app):
    store, now = app.store, context(app.store)
    assert memory.remember(memory.Remember(text="The user's NAS uses port 7423."), now).status == "saved"
    assert memory.remember(memory.Remember(text="the user's NAS uses port 7423"), now).status == "already saved"
    clash = memory.remember(memory.Remember(text="The user's NAS uses port 8080."), now)
    assert clash.status == "similar entry exists" and "7423" in memory.remembered(clash)
    done = memory.remember(memory.Remember(text="The user's NAS uses port 8080.", replaces=clash.label), now)
    assert done.status == "updated" and done.previous.endswith("7423.")
    rows = memory.visible(store, None)
    assert len(rows) == 1 and rows[0]["previous"].endswith("7423.")
    assert memory.remember(memory.Remember(replaces="m1"), context(store, memories=rows)).status == "forgotten"
    assert memory.visible(store, None) == []
    with pytest.raises(ToolFailure):
        memory.remember(memory.Remember(text="x y z", replaces="m9"), now)


@pytest.mark.parametrize("text", ["The user's Wi-Fi password is hunter22", "API key: sk-abcdefghijklmnop1234", "Card 4111 1111 1111 1111",
                                  "The user's SSN is 078-05-1120", "Token ghp_abcdefghijklmnopqrstuv"])
def test_secrets_are_refused(app, text):
    with pytest.raises(AppError):
        memory.add(app.store, text)


@pytest.mark.parametrize("text", ["The user prefers a password manager over sticky notes.", "The user's NAS uses port 7423.", "The user was born in 1984."])
def test_ordinary_facts_are_not_mistaken_for_secrets(text):
    assert not memory.sensitive(text)


def test_projects_do_not_see_each_other(app):
    blue, red = (app.post("/api/projects", json={"name": name}).json()["id"] for name in ("Blue", "Red"))
    memory.add(app.store, "The launch date is 4 May.", project=blue)
    memory.add(app.store, "The user writes British English.", kind="preference")
    assert len(memory.visible(app.store, blue)) == 2
    assert [row["text"] for row in memory.visible(app.store, red)] == ["The user writes British English."]
    assert len(memory.visible(app.store, None)) == 1


def test_only_matching_memories_reach_a_prompt(app):
    memory.add(app.store, "The user's NAS uses port 7423.")
    memory.add(app.store, "The user has a dog named Biscuit.")
    chat = app.post("/api/conversations").json()["id"]
    app.post(f"/api/conversations/{chat}/generate", json={"content": "Which port does my NAS use?", "settings": {"verification": "auto"}})
    sent = json.dumps(app.seen[-1])
    assert "7423" in sent and "Biscuit" not in sent
    app.post(f"/api/conversations/{chat}/generate", json={"content": "Which port does my NAS use?", "settings": {"verification": "auto", "memory": "off"}})
    assert "saved 20" not in json.dumps(app.seen[-1]["input"][-1])


def test_budget_holds_with_many_memories(app):
    for i in range(60):
        memory.add(app.store, f"The server number {i} has a long description, which is {'word ' * 40}{i}.")
    found = memory.relevant(app.store, None, "Tell me about the server description")
    assert len(found) <= memory.SHOWN and len(memory.block(found)) < memory.BUDGET + 400


def test_recall_finds_other_chats_but_not_this_one(app):
    first, second = (app.post("/api/conversations").json()["id"] for _ in range(2))
    app.post(f"/api/conversations/{first}/generate", json={"content": "We picked the Heron database for the archive.", "settings": {}})
    found = memory.recall(memory.Recall(query="which database for the archive"), context(app.store, chat=second))
    assert "Heron" in found.chats[0]["text"] and found.chats[0]["who"] == "User"
    assert not any("Heron" in item["text"] for item in memory.recall(memory.Recall(query="Heron database"), context(app.store, chat=first)).chats)


def test_managing_and_export(app):
    key = app.post("/api/memories", json={"text": "The user lives near Leeds."}).json()["id"]
    assert app.post("/api/memories", json={"text": "The user lives near Leeds"}).status_code == 409
    assert app.put(f"/api/memories/{key}", json={"text": "The user lives near York."}).status_code == 200
    assert app.get("/api/memories").json()[0]["previous"] == "The user lives near Leeds."
    exported = json.loads(open(app.post("/api/memories/export").json()["directory"], encoding="utf-8").read())
    assert exported["memories"][0]["text"] == "The user lives near York."
    assert app.delete(f"/api/memories/{key}").status_code == 200 and app.get("/api/memories").json() == []


def test_deleting_a_chat_keeps_the_memory_without_its_source(app):
    chat = app.post("/api/conversations").json()["id"]
    memory.add(app.store, "The user cycles to work.", chat=chat)
    app.delete(f"/api/conversations/{chat}")
    assert app.get("/api/memories").json()[0]["chat"] is None


@pytest.mark.parametrize("text,wanted", [
    ("Please remember that my cat is called Miso.", True), ("Hey, can you remember my shoe size is 44", True), ("Don't forget: invoices go out on Fridays.", True),
    ("Do you remember when we fixed the parser?", False), ("Remember when we fixed the parser", False), ("How do I remember names better?", False),
    ("Remember to close the file in this function.\n" + "x = 1\n" * 400, False), ("What should I remember about Rust lifetimes?", False),
])
def test_orders_to_remember_are_recognised(text, wanted):
    from backend.memory import ordered
    assert ordered(text) is wanted


def test_only_statements_about_saving_count_as_claims():
    from backend.memory import claimed
    assert claimed("Done. I've saved that to memory.") and claimed("Got it, I\u2019ll remember that your cat is called Miso.")
    for text in ("I've updated the function below.", "I have removed the unused import.", "You can save notes in OneNote.", "I'll note three risks in the summary."):
        assert not claimed(text), text


def test_a_claim_without_a_save_is_taken_back(tmp_path):
    from test_agent import call, completed
    from test_reasoning import ask, client

    def respond(n, body):
        if n == 1:
            return completed(answer="Nice. I've saved that to memory for next time.")
        if n == 2:
            assert "did not run" in json.dumps(body["input"])
            return completed(call("remember", json.dumps({"text": "The user's cat is called Miso."}), "m"))
        return completed(answer="Saved: your cat is Miso [m1].")
    seen, api = client(tmp_path, respond)
    with api:
        message = ask(api, "By the way, my cat is called Miso and she is nine years old, which matters for her food.")
        kept = api.get("/api/memories").json()
    assert "for next time" not in message["content"] and message["content"].startswith("Saved: your cat is Miso") and len(seen) == 3
    assert [row["text"] for row in kept] == ["The user's cat is called Miso."]
    assert message["tool_runs"][0]["name"] == "remember"


def test_an_order_to_remember_always_reaches_the_tool(tmp_path):
    from test_agent import call, completed
    from test_reasoning import ask, client
    seen, api = client(tmp_path, lambda n, body: completed(call("remember", json.dumps({"text": "The user's cat is called Miso."}), "m")) if n == 1 else completed(answer="Saved."))
    with api:
        ask(api, "Please remember that my cat is called Miso.")
        ask(api, "Hello there")
    assert seen[0]["tool_choice"] == {"type": "function", "name": "remember"} and seen[1]["tool_choice"] == "auto" and seen[2]["tool_choice"] == "auto"

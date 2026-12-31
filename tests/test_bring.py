"""Chats from the exports of other apps. The files here are made up after the published formats."""
import json
import zipfile

from fastapi.testclient import TestClient
import pytest

from backend.app import create_app
from backend.bring import bring
from backend.contracts import AppError, ProviderConfig
from backend.store import Store
from test_workbench import Fake


def node(key, parent, role, text, **more):
    return {"id": key, "parent": parent, "message": {"author": {"role": role}, "create_time": 1700000000.5, "content": {"content_type": "text", "parts": [text]}, "recipient": "all", "metadata": {}} | more}


CHATGPT = {"conversation_id": "c1", "title": "Bread", "create_time": 1700000000, "update_time": 1700000100, "current_node": "e", "mapping": {
    "root": {"id": "root", "parent": None, "message": None},
    "s": node("s", "root", "system", "hidden rules"),
    "a": node("a", "s", "user", "How long does bread rise?"),
    "old": node("old", "a", "assistant", "An answer that was replaced."),
    "t": node("t", "a", "assistant", "search('bread')", recipient="web"),
    "b": node("b", "t", "assistant", "About an hour. \ue200cite\ue202turn0\ue201"),
    "c": node("c", "b", "assistant", "Longer when it is cold."),
    "d": node("d", "c", "user", "", content={"content_type": "multimodal_text", "parts": [{"content_type": "image_asset_pointer"}, "And this one?"]}),
    "e": node("e", "d", "assistant", "That is ready.")}}
CLAUDE = {"uuid": "u1", "name": "", "created_at": "2025-01-02T03:04:05.000Z", "updated_at": "2025-01-02T03:05:05Z", "chat_messages": [
    {"sender": "human", "text": "Hi", "created_at": "2025-01-02T03:04:05Z", "content": [{"type": "text", "text": "Hi"}]},
    {"sender": "assistant", "text": "", "created_at": "bad", "content": [{"type": "thinking", "thinking": "x"}, {"type": "text", "text": "Hello!"}]},
    {"sender": "human", "text": "Bye", "content": []}]}


@pytest.fixture
def store(tmp_path):
    made = Store(tmp_path/"core.sqlite3")
    made.initialize(ProviderConfig())
    return made


def test_chatgpt_and_claude_chats_arrive_once(store, tmp_path):
    file = tmp_path/"export.zip"
    with zipfile.ZipFile(file, "w") as pack:
        pack.writestr("conversations-000.json", json.dumps([CHATGPT, {"mapping": {}}, {"mapping": 5}, "junk"]))
        pack.writestr("folder/conversations.json", json.dumps([CLAUDE]))
        pack.writestr("user.json", "{}")
    assert bring(store, file) == {"added": 2, "known": 0, "skipped": 2}
    assert bring(store, file) == {"added": 0, "known": 2, "skipped": 2}
    claude, bread = store.conversations()
    assert (bread.title, claude.title) == ("Bread", "Chat") and bread.project_id != claude.project_id
    said = [(m.role, m.content) for m in store.conversation(bread.id).messages]
    assert said == [("user", "How long does bread rise?"), ("assistant", "About an hour.\n\nLonger when it is cold."), ("user", "[Picture]\n\nAnd this one?"), ("assistant", "That is ready.")]
    assert [m.content for m in store.conversation(claude.id).messages] == ["Hi", "Hello!", "Bye", "[The export has no answer to this message.]"]
    assert sum(window.replies for window in store.profile_usage()) == 0


@pytest.mark.parametrize("content", [b"", b"no", b"[]", b"{}", b'[{"a":1}]', b"PK\x03\x04broken"])
def test_other_files_are_refused(store, tmp_path, content):
    (tmp_path/"x.zip").write_bytes(content)
    with pytest.raises(AppError):
        bring(store, tmp_path/"x.zip")
    assert store.conversations() == []


def test_an_imported_chat_continues(tmp_path):
    (tmp_path/"conversations.json").write_text(json.dumps([CHATGPT]), encoding="utf-8")
    with TestClient(create_app(tmp_path/"db.sqlite", factory=lambda *_: Fake()), base_url="http://127.0.0.1") as client:
        assert client.post("/api/import/app", json={"path": str(tmp_path/"conversations.json")}).json() == {"added": 1, "known": 0, "skipped": 0}
        chat = client.get("/api/conversations").json()[0]["id"]
        done = client.post(f"/api/conversations/{chat}/generate", json={"mode": "send", "content": "And rye?"})
        assert done.status_code == 200
        assert len(client.get(f"/api/conversations/{chat}").json()["messages"]) == 6

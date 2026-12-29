"""Task files from chats made before Core had its own space stay readable, reviewable and exportable."""
import json
import sqlite3
from zipfile import ZipFile

from fastapi.testclient import TestClient

from backend.app import create_app
from backend.artifacts import changes, digest
from test_agent import completed, fake_engine

PASSING = {"candidate.py": "def value(): return 7"}


def old_task(db, chat, api):
    """A finished task as an earlier version stored it."""
    message = api.get(chat).json()["messages"][-1]["id"]
    files = {"candidate.py": "def value(): return 8", "notes.md": "Eight"}
    record = dict(version=2, parent=None, criteria=["Return seven", "Keep it short"], revision=digest(files), requirements="Return seven",
                  tests="def test_value(): assert value()==7", budget={}, files=files, events=[], passing=PASSING, remaining="Rerun the checks.")
    with sqlite3.connect(db) as rows:
        rows.execute("INSERT INTO artifacts VALUES(?,?)", (message, json.dumps(record)))
        rows.execute("UPDATE messages SET document=json_set(document,'$.has_artifact',json('true')) WHERE id=?", (message,))
    return message, record


def test_old_task_files_stay_available(tmp_path):
    db = tmp_path / "scratch.db"
    with TestClient(create_app(db, transport=fake_engine(lambda body: completed(answer="Done"))), base_url="http://localhost") as api:
        def chat():
            return "/api/conversations/" + api.post("/api/conversations").json()["id"]
        url = chat()
        api.post(url + "/generate", json={"content": "Return seven"}).raise_for_status()
        run, record = old_task(db, url, api)
        key = "/artifacts/" + run
        other = chat()
        assert api.get(other + key).status_code == 404 and api.post(other + key + "/export").status_code == 404
        data = api.get(url + key + "/inspect").json()
        assert "return 8" in data["changes"]["candidate.py"] and data["files"] == record["files"]
        review = dict(revision=data["revision"], index=1, reviewed=True)
        assert api.post(other + key + "/review", json=review).status_code == 404
        assert api.post(url + key + "/review", json=dict(review, revision="0" * 64)).status_code == 409
        assert api.post(url + key + "/review", json=dict(review, index=9)).status_code == 409
        for state in (True, True, False, True):
            assert api.post(url + key + "/review", json=dict(review, reviewed=state)).json() == ([1] if state else [])
        with ZipFile(api.post(url + key + "/export").json()["directory"]) as archive:
            assert archive.read("acceptance.py").decode() == record["tests"]
            assert "return 8" in archive.read("candidate.py").decode() and "return 7" in archive.read("passing/candidate.py").decode()
        # A chat that branches keeps the files with the original reply.
        api.post(url + "/generate", json=dict(mode="regenerate")).raise_for_status()
        branch = next(row for row in api.get("/api/conversations").json() if row["title"].startswith("Original"))
        old = "/api/conversations/" + branch["id"]
        clone = api.get(old).json()["messages"][-1]
        assert api.get(old + "/artifacts/" + clone["id"]).json()["files"] == record["files"]
        assert api.get(url + key).status_code == 404


def test_threads_have_no_way_to_change_files(tmp_path):
    from backend.tools import REGISTRY
    assert not {"workspace", "write_file", "edit_file", "run_command"} & set(REGISTRY.tools)
    requests = []

    def respond(body):
        requests.append(body)
        return completed(answer="Here is the text for notes.md.")

    with TestClient(create_app(tmp_path / "plain.db", transport=fake_engine(respond)), base_url="http://localhost") as api:
        url = "/api/conversations/" + api.post("/api/conversations").json()["id"]
        api.post(url + "/generate", json={"content": "Create files in the workspace called notes.md", "settings": {"verification": "local"}}).raise_for_status()
        message = api.get(url).json()["messages"][-1]
        assert message["status"] == "complete" and not message.get("has_artifact")
        assert message["context"]["policy"]["verification"] == "auto"
        assert "you never create, change or save files" in json.dumps(requests[0])
        assert api.post(url + "/generate", json={"content": "Go on", "resume_run": message["id"]}).status_code == 422


def test_difference_view():
    data = changes({"passing": {"a.py": "pass", "old.txt": "x"}, "files": {"a.py": "pass\n", "new.txt": ""}})
    assert "No newline" in data["a.py"] and "-x" in data["old.txt"] and "added" in data["new.txt"]

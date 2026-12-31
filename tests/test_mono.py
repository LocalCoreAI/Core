import asyncio
from fastapi.testclient import TestClient
from backend.app import create_app
import pytest
from backend.contracts import Settings
from backend.sandbox import wasi_installed
from backend.tool_routing import select_tools
from test_workbench import Fake
from test_tasks import wait_state


@pytest.mark.skipif(not wasi_installed(), reason="requires bundled WASI")
def test_math_does_not_request_files():
    prompt = "Can you run Python to calculate 13 * 19?"
    def route(text):
        selection = asyncio.run(select_tools(text, "simple", Settings(verification="auto"), (), True))
        return {tool.name for tool in selection.offered}
    tools = route(prompt)
    assert "python" in tools and "workspace" not in tools
    assert "workspace" not in route("Create files in the workspace")


def test_thread_archive_task(tmp_path, monkeypatch):
    monkeypatch.setenv("CORE_LOCAL_TASKS", "1")
    with TestClient(create_app(tmp_path/"mono.db", factory=lambda *_: Fake()), base_url="http://localhost") as api:
        key = api.post("/api/conversations").json()["id"]
        uri = f"/api/conversations/{key}"
        assert "generation_finished" in api.post(uri+"/generate", json={"content":"Answer with 42"}).text
        assert api.get(uri).json()["messages"][-1]["content"] == "42"
        for archived in (True, False):
            assert api.post(uri+"/archive", params={"archived":archived}).json()["archived"] is archived
            for scope in (True, False):
                hits = api.post("/api/history/search",json={"text":"Answer with","archived":scope}).json()
                assert (key in hits) == (scope == archived)
        api.post("/api/tasks",json={"operation":"create","minutes":0,"prompt":"Answer with 42"}).raise_for_status()
        assert wait_state(api,["completed","failed"])["result"]=="42"


@pytest.mark.skipif(not wasi_installed(), reason="requires bundled WASI")
def test_core_math_executes_in_guest_without_file_plan(tmp_path):
    from test_agent import fake_engine, completed, call
    import json
    requests = []

    def respond(body):
        requests.append(body)
        if len(requests) == 1:
            return completed(call("python", json.dumps({"code":"print(13*19)"}),"math"))
        return completed(answer="247")

    with TestClient(create_app(tmp_path/"math.db", transport=fake_engine(respond)), base_url="http://localhost") as api:
        uri = "/api/conversations/"+api.post("/api/conversations").json()["id"]
        api.post(uri+"/generate",json={"content":"Can you run Python to calculate 13 * 19?",
                "settings":{"verification":"local"},"allow_execution":True}).raise_for_status()
        answer = api.get(uri).json()["messages"][-1]
        assert not answer["context"].get("steps")
        assert answer["content"] == "247"
        assert "247" in answer["tool_runs"][0]["output"] and answer["tool_runs"][0]["ok"]
        assert not answer.get("verification_report")
        system = json.dumps(requests[0])
        assert "Start with write" not in system


def test_offline_calculator(tmp_path):
    with TestClient(create_app(tmp_path/"local.db"),base_url="http://localhost") as api:
        uri = "/api/conversations/"+api.post("/api/conversations").json()["id"]
        api.post(uri+"/generate",json={"content":"Calculate 13 * 19","settings":{"verification":"local"}}).raise_for_status()
        answer = api.get(uri).json()["messages"][-1]
        assert "247" in answer["content"] and not answer["context"].get("steps")
        assert answer["tool_runs"][0]["name"] == "calculate"

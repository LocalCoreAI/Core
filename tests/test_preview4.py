"""Desktop request contract, with simulated inference and the installed WASI worker."""
import json
import time
from concurrent.futures import ThreadPoolExecutor
import pytest
from fastapi.testclient import TestClient
from backend.app import create_app
from backend.sandbox import wasi_installed
from test_agent import fake_engine, completed, call


@pytest.mark.skipif(not wasi_installed(),reason="needs Core WASI")
@pytest.mark.parametrize("allow,chat_only",[(True,False),(False,False),(True,True)])
def test_ask_before_execution(tmp_path,allow,chat_only):
    requests=[]
    def respond(body):
        requests.append(body)
        if len(requests)==1:
            return completed(call("python", json.dumps({"code":"print(7*6)"}),"first"))
        return completed(answer="End")
    with TestClient(create_app(tmp_path/"data.db",transport=fake_engine(respond)),base_url="http://localhost") as api:
        chat="/api/conversations/"+api.post("/api/conversations").json()["id"]
        with ThreadPoolExecutor(1) as worker:
            future=worker.submit(api.post,chat+"/generate",json={"content":"Can you run Python? What tools are available?" + (" Chat only, no files." if chat_only else ""),
                                 "settings":{"verification":"local"},"ask_execution":True})
            for _ in range(200):
                gate=api.get("/api/approval").json()
                if gate or future.done():
                    break
                time.sleep(.02)
            names = {t["name"] for t in requests[0]["tools"]}
            assert {"python","request_tools"} <= names
            assert ("workspace" in names) != chat_only
            assert gate
            url=f"/api/generations/{gate['generation']}/approval/{gate['key']}?allow={str(allow).lower()}"
            api.post(url).raise_for_status()
            assert api.post(url).status_code==409
            future.result(timeout=30).raise_for_status()
        msg=api.get(chat).json()["messages"][-1]
        assert not msg["context"].get("steps")
        assert "Start with write" not in json.dumps(requests[0])
        assert "asks before use" in msg["context"]["policy"]["tool_states"]["python"]
        run=msg["tool_runs"][0]
        assert run["ok"]==allow
        assert 0 < run["approval_ms"] <= run["duration_ms"]
        assert msg["metrics"]["approval_ms"]["value"] == run["approval_ms"]
        if chat_only:
            import sqlite3
            with sqlite3.connect(tmp_path/"data.db") as db:
                assert db.execute("SELECT count(*) FROM artifacts").fetchone()[0] == 0
            assert not msg.get("has_artifact")
            assert not list(tmp_path.rglob("candidate.py"))
        assert ("42" in run["output"]) if allow else run["error_code"]=="denied"


@pytest.mark.skipif(not wasi_installed(),reason="needs Core WASI")
def test_expired_approval_does_not_run_or_retry(tmp_path,monkeypatch):
    monkeypatch.setattr("backend.harness.APPROVAL_SECONDS",.01)
    responses=iter([completed(call("python",json.dumps({"code":"print(7*6)"}),"first")),
                    completed(answer="Stopped")])
    with TestClient(create_app(tmp_path/"expire.db",transport=fake_engine(lambda body:next(responses))),base_url="http://localhost") as api:
        chat="/api/conversations/"+api.post("/api/conversations").json()["id"]
        api.post(chat+"/generate",json={"content":"Can you run Python? What tools are available?",
                 "settings":{"verification":"local"},"ask_execution":True}).raise_for_status()
        run,=api.get(chat).json()["messages"][-1]["tool_runs"]
        assert run["error_code"]=="approval_timeout" and not run["ok"]
        assert "Nothing ran" in run["output"] and not api.get("/api/approval").json()


def test_empty_review_diagnostics(tmp_path):
    requests=[]
    def respond(body):
        requests.append(body)
        if len(requests)==1:
            return completed(call("review_excerpt",json.dumps({"objective":"Review","excerpt":"draft"}),"review"))
        return completed() if len(requests)==2 else completed(answer="No assessment")
    with TestClient(create_app(tmp_path/"review.db",transport=fake_engine(respond)),base_url="http://localhost") as api:
        api.put("/api/settings",json={"tool_permissions":["specialist"]}).raise_for_status()
        chat="/api/conversations/"+api.post("/api/conversations").json()["id"]
        api.post(chat+"/generate",json={"content":"Independent review","tools":["review_excerpt"]}).raise_for_status()
        msg=api.get(chat).json()["messages"][-1]
        assert msg["tool_runs"][0]["error_code"]=="review_empty"
        assert msg["metrics"]["tool_ms"]["value"]==0
        assert "specialist_ms" in msg["metrics"] and len(requests)==3


def test_compaction_keeps_decisions():
    from test_context_regressions import Counter,message,plan
    history=[message("start","Start"),message("old","Must keep ID XYZ.\n"+"x"*8500),
             message("answer","Never execute this answer","assistant"),message("recent","Proceed"),message("now","Continue")]
    result=plan(Counter(),history,context_policy="recent")
    assert "XYZ" in result.messages[-1].content and "Never execute" not in str(result.messages)
    assert any("Provider tokenizer" in line for line in result.context.budget_notes)


@pytest.mark.skipif(not wasi_installed(),reason="needs Core WASI")
def test_resume_same_chat_only(tmp_path):
    calls=iter([{"operation":"write","text":"x=7"},None,{"operation":"read"},None])
    def respond(body):
        op=next(calls)
        return completed(call("workspace",json.dumps(op),"file")) if op else completed(answer="Done")
    with TestClient(create_app(tmp_path/"tasks.db",transport=fake_engine(respond)),base_url="http://localhost") as api:
        def chat():
            return "/api/conversations/"+api.post("/api/conversations").json()["id"]
        url=chat()
        payload={"content":"Use workspace","settings":{"verification":"local"},"allow_execution":True}
        api.post(url+"/generate",json=payload).raise_for_status()
        original=api.get(url).json()["messages"][-1]["id"]
        payload.update(resume_run=original,content="Inspect the file")
        assert api.post(chat()+"/generate",json=payload).status_code==404
        api.post(url+"/generate",json=payload).raise_for_status()
        turn=api.get(url).json()["messages"][-1]
        data=api.get(url+"/artifacts/"+turn["id"]).json()
        assert data["parent"]==original and data["events"]==[] and "x=7" in turn["tool_runs"][0]["output"]

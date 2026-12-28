import asyncio
import os
from pathlib import Path
import sqlite3
import time

import pytest
from fastapi.testclient import TestClient
from backend.app import create_app
from backend.providers import ProviderEvent
from test_workbench import Fake


def wait_state(client, states):
    for _ in range(150):
        row=client.get("/api/tasks").json()[0]
        if row["state"] in states:
            return row
        time.sleep(.04)
    raise AssertionError(row)


def test_schedule_restart_and_priority(tmp_path):
    class Provider(Fake):
        async def stream(self,messages,settings):
            if messages[-1].content=="slow task":
                assert settings.verification=="off" and not settings.tool_permissions and len(messages)==1
                await asyncio.sleep(10)
            yield ProviderEvent("answer", text="done")
            yield ProviderEvent("finished", finish_reason="stop")

    db=tmp_path/"jobs.db"
    def open_client():
        return TestClient(create_app(db,factory=lambda *_:Provider()),base_url="http://localhost")
    with open_client() as c:
        key=c.post("/api/tasks",json={"operation":"create","minutes":5,"prompt":"scheduled"}).json()[0]["id"]
        assert c.post("/api/tasks",json={"operation":"pause","id":key}).json()[0]["state"]=="paused"
    with open_client() as c:
        assert c.get("/api/tasks").json()[0]["state"]=="paused"
        c.post("/api/tasks",json={"operation":"edit","id":key,"prompt":"slow task"}).raise_for_status()
        wait_state(c,["running"])
        chat=c.post("/api/conversations").json()["id"]
        assert "generation_finished" in c.post(f"/api/conversations/{chat}/generate",json={"content":"interactive"}).text
        wait_state(c,["preempted"])
        c.post("/api/tasks",json={"operation":"edit","id":key,"prompt":"new work"}).raise_for_status()
        assert wait_state(c,["completed"])["result"]=="done"
        c.post("/api/tasks",json={"operation":"resume","id":key,"minutes":1}).raise_for_status()
    with sqlite3.connect(db) as conn:
        conn.execute("UPDATE task_text SET due=0")
    with open_client() as c:
        wait_state(c,["missed"])
        c.post("/api/tasks",json={"operation":"resume","id":key,"minutes":1}).raise_for_status()
        c.post("/api/tasks",json={"operation":"cancel","id":key}).raise_for_status()
        wait_state(c,["cancelled"])
        assert c.post("/api/tasks",json={"operation":"delete","id":key}).json()==[]


@pytest.mark.skipif(not os.environ.get("CORE_LIVE"),reason="requires loaded local model")
def test_sources_and_scheduling_live(tmp_path):
    with TestClient(create_app(tmp_path/"live.db"),base_url="http://localhost") as c:
        c.post("/api/tasks",json={"operation":"create","prompt":"Output only the word CHERRY.","budget":64}).raise_for_status()
        row=wait_state(c,["completed","failed","unavailable","truncated"])
        assert row["state"]=="completed" and row["result"].strip()=="CHERRY"
        assert c.get("/api/conversations").json()==[]
        project=c.post("/api/projects",json={"name":"Cards","instructions":"Reply with the requested key only."}).json()["id"]
        url="/api/conversations?project="+project
        first, second=[c.post(url).json()["id"] for _ in range(2)]
        c.post("/api/conversations/"+first+"/documents?shared=true",json={"name":"card.txt","body":"The south card key is ALPHA-679."}).raise_for_status()
        thread="/api/conversations/"+second
        result=c.post(thread+"/generate",json={"content":"What is the south card key?","settings":{"verification":"off","reasoning":"instant"}})
        assert "generation_finished" in result.text
        messages=c.get(thread).json()["messages"]
        assert "ALPHA-679" not in messages[0]["content"] and "ALPHA-679" in messages[-1]["content"]
        assert any("card.txt" in note for note in messages[-1]["context"]["budget_notes"])

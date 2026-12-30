import json
import os
import time
from pathlib import Path
import pytest
from fastapi.testclient import TestClient
from backend.app import create_app
from backend import sandbox
from backend.lab import public_metrics


def test_private_fields():
    payload = public_metrics(dict(suite="agent", prompt="private", answer="private", input_tokens="private",
                                  model="private", success=True, elapsed_ms=99.3, serial="private", rounds=True))
    assert payload == {"version":1,"suite":"agent","success":True,"metrics":{"elapsed_ms":99.3}}
    assert public_metrics({"suite":"custom"}) is None


@pytest.mark.skipif(not os.environ.get("CORE_LIVE"), reason="needs idle local PolyStrata")
def test_lab_live(tmp_path):
    with TestClient(create_app(tmp_path/"live.db"), base_url="http://localhost") as c:
        for suite in ["provider","direct","agent","needle"]:
            c.post("/api/lab",json={"suite":suite,"repeats":2,"tokens":4096}).raise_for_status()
            while (report:=c.get("/api/lab").json())["state"]=="running":
                time.sleep(.25)
            assert report["state"]=="completed", report["progress"]
        assert not c.get("/api/conversations").json()
        export = Path(c.post("/api/lab/export").json()["directory"])
        rows = json.loads((export/"local.json").read_text())
        assert len(rows)==8 and (export/"local.csv").is_file() and (export/"summary.md").is_file()
        Path("docs/lab-validation.json").write_text(json.dumps(report["rows"],indent=2))
        assert all(r["success"] for r in rows)


def test_exact_export_preview(tmp_path):
    from backend.store import Store
    path=tmp_path/"preview.db"
    with TestClient(create_app(path),base_url="http://localhost") as api:
        with Store(path).connection() as db:
            for i,suite in enumerate(("custom","orchard-core")):
                db.execute("INSERT INTO trials VALUES(?,?)",(str(i), json.dumps(dict(suite=suite,answer="secret",grade="private",elapsed_ms=42,success=True))))
        data=api.post("/api/lab/export").json()
        assert data["preview"]==(Path(data["directory"])/"synthetic.json").read_text()
        assert json.loads(data["preview"])==[dict(version=1,suite="orchard-core",success=True,metrics={"elapsed_ms":42})]


def test_group_cost_and_spread():
    from backend.lab import compare
    base = dict(batch="A", suite="direct", adapter="polystrata", model="fixture", capacity=8192, target=None, reasoning="default")
    rows = [{**base,"elapsed_ms":n,"success":n<5,"output_tokens":2} for n in (1,3,9)]
    report = compare(rows)[0]
    assert report["elapsed_ms"] == {"median":2,"minimum":1,"maximum":3,"n":2}
    assert report["elapsed_ms_per_success"] == 6.5 and report["output_tokens_per_success"] == 3


@pytest.mark.skipif(not os.environ.get("CORE_LIVE"), reason="needs idle local PolyStrata")
def test_sweeps(tmp_path):
    with TestClient(create_app(tmp_path/"sweep.db"), base_url="http://localhost") as c:
        before=c.get("/api/settings").json()
        for suite in ("sweep","effort"):
            c.post("/api/lab",json={"suite":suite,"repeats":2,"tokens":24576}).raise_for_status()
            while (report:=c.get("/api/lab").json())["state"]=="running":
                time.sleep(.5)
            assert report["state"]=="completed", report["progress"]
        assert c.get("/api/settings").json()==before
        Path("docs/sweeps.json").write_text(json.dumps(report,indent=2))
        assert len(report["comparisons"])>=4 and not c.get("/api/conversations").json()


def test_two_turn_retrieval_contract():
    import asyncio
    from types import SimpleNamespace
    from backend import records
    class Provider:
        async def count_prompt(self, messages, settings):
            return len(messages[0].content.splitlines())*25
        async def stream(self, messages, settings):
            if len(messages)>1:
                assert messages[1].content==expected[0]
            yield SimpleNamespace(type="answer",text=expected[len(messages)//2])
            yield SimpleNamespace(type="finished",finish_reason="stop")
    provider=Provider()
    prompt,follow,expected,size=asyncio.run(records.prepare(provider,None,4096))
    assert all(answer in prompt for answer in expected)
    assert 3800<size<4146
    row=dict(prompt=prompt,follow=follow,expected=expected)
    asyncio.run(records.measure(row,provider,None))
    assert row["success"] and row["rounds"]==2 and "cached_tokens" not in row


@pytest.mark.skipif(not sandbox.wasi_installed(),reason="requires bundled WASI")
def test_orchard_positive_control_in_guest():
    import asyncio
    from backend.challenges import grade
    source=Path(__file__).with_name("fixtures").joinpath("night-orchard.txt").read_text(encoding="utf8")
    fence=chr(96)*3
    def check(text):
        return asyncio.run(grade("orchard",f"{fence}python\n{text}\n{fence}"))
    ok,detail=check(source)
    assert ok and "Independent score reload" in detail,detail
    bad=source.replace('text in ("", "play", "1")','text in ("play", "1")')
    ok,detail=check(bad)
    assert not ok and "menu says Enter" in detail


def test_failure_evidence():
    from backend.lab import failed_check
    assert "Actual calls 1" in failed_check(dict(
        suite="agent", answer="42", expected="42", successful_calls=1, rounds=2))
    assert "character 4" in failed_check(dict(suite="direct", answer="1, 2!", expected="1,2,3"))
    assert "Record lookup 2" in failed_check(dict(suite="records", turns=[{"correct": True}, {"correct": False}]))
    assert "secret" not in failed_check(dict(suite="custom", answer="secret", expected="private"))


def test_scratch_generation_task_and_lab(tmp_path, monkeypatch):
    monkeypatch.setenv("CORE_LOCAL_TASKS", "1")
    from test_workbench import Fake
    from test_tasks import wait_state
    with TestClient(create_app(tmp_path/"ui.db", factory=lambda *_: Fake()), base_url="http://localhost") as api:
        project = api.post("/api/projects", json={"name":"Scope test"}).json()["id"]
        chat = api.post("/api/conversations?project="+project).json()["id"]
        response = api.post(f"/api/conversations/{chat}/generate", json={"content":"Answer with 42"})
        assert "generation_finished" in response.text
        assert api.get("/api/conversations").json()[0]["project_id"] == project
        assert not api.post("/api/history/search", json={"text":"Answer with"}).json()
        assert chat in api.post("/api/history/search", json={"text":"Answer with","project":project}).json()
        api.post("/api/tasks", json={"operation":"create","prompt":"Answer with 42"}).raise_for_status()
        assert wait_state(api, ["completed","failed"])["state"] == "completed"
        api.post("/api/lab", json={"suite":"provider"}).raise_for_status()
        for _ in range(100):
            report = api.get("/api/lab").json()
            if report["state"] != "running":
                break
            time.sleep(.03)
        assert report["state"] == "completed"
        trial = report["rows"][0]
        assert not trial["success"] and "Actual 2" in trial["failure"]
        assert not {"answer","expected","grade","prompt"}.intersection(trial)
        detail=api.get("/api/lab/evidence/"+trial["id"]).json()
        assert "Expected" in detail and "Actual" in detail and "Finish" in detail
        assert api.get("/api/lab/evidence/unknown").status_code==404

import asyncio
import json
from zipfile import ZipFile
import pytest
from fastapi.testclient import TestClient
from backend.app import create_app
from backend.artifacts import Workspace,Action,operate
from backend.contracts import Settings
from backend.tool_registry import ToolContext,ToolFailure
from backend import sandbox
from test_agent import fake_engine,call,completed


@pytest.mark.skipif(not sandbox.wasi_installed(),reason="requires Windows WASI")
def test_real_repair_and_export(tmp_path):
    operations=iter([dict(operation="write",text="def square(x): return x+x"),
                     dict(operation="test"),dict(operation="patch",find="x+x",text="x*x"),
                     dict(operation="test")])
    requests=[]
    def stream(body):
        requests.append(body)
        op=next(operations,None)
        if not op:
            return completed(answer=chr(96)*3+"python\ndef square(x): return 77\n"+chr(96)*3)
        return completed(call("workspace",json.dumps(op),str(len(requests))))
    db=tmp_path/"scratch.db"
    with TestClient(create_app(db,transport=fake_engine(stream)),base_url="http://localhost") as c:
        path="/api/conversations"
        chat=c.post(path).json()["id"]
        other=c.post(path).json()["id"]
        tests="from candidate import square\ndef test_square(): assert square(3)==9, 'expected nine'"
        endpoint=path+"/"+chat
        response=c.post(endpoint+"/generate",json=dict(content="Use workspace and test square in Python.",
            tools=["workspace"],allow_execution=True,verification_tests=tests,settings={"max_tokens":4096,"agent":{"rounds":6}}))
        assert response.status_code==200
        last=c.get(endpoint).json()["messages"][-1]
        assert last["has_artifact"] and last["verification_report"]["status"]=="verified",last["tool_runs"]
        assert "return 77" not in last["content"] and "x*x" in last["content"]
        assert last["verification_report"]["duration_ms"]>0
        assert "expected nine" in requests[2]["input"][-1]["output"]
        key="/artifacts/"+last["id"]
        assert c.get(path+"/"+other+key).status_code==404
        assert c.post(path+"/"+other+key+"/export").status_code==404
        data=c.get(endpoint+key).json()
        assert [e["status"] for e in data["events"]]==["failed","verified"]
        assert data["tests"]==tests and data["passing"]==data["files"]
        with ZipFile(c.post(endpoint+key+"/export").json()["directory"]) as archive:
            assert archive.read("acceptance.py").decode()==tests
            assert "x*x" in archive.read("candidate.py").decode()
        c.post(endpoint+"/generate",json=dict(mode="regenerate"))
        branch=next(r for r in c.get(path).json() if r["title"].startswith("Original"))
        old=path+"/"+branch["id"]
        clone=c.get(old).json()["messages"][-1]
        assert c.get(old+"/artifacts/"+clone["id"]).json()==data
        assert c.get(endpoint+key).status_code==404


def test_atomicity_and_pass_preservation():
    context=ToolContext(Settings())
    w=Workspace(None,"test","repair",None,context.settings)
    w.persist=lambda:None
    context.state["workspace"]=w
    def act(op,**kwargs):
        return asyncio.run(operate(Action(operation=op,**kwargs),context))
    for name in ("../entry.py","CON.py","run.bat","acceptance.py","C:secret.txt","a/b.py"):
        with pytest.raises(ToolFailure):
            act("write",name=name,text="x")
    act("write",text="word word")
    w.record("verified","OK","user")
    with pytest.raises(ToolFailure):
        act("patch",find="word",text="new")
    assert act("read").detail=="word word"
    act("patch",find="word word",text="new")
    assert context.verification.status=="untested"
    assert "+new" in act("diff").detail
    assert "candidate.py:1" in act("search",find="new").detail
    assert w.saved["candidate.py"]=="word word"

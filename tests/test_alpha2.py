"""Consent, execution and revision boundaries. Synthetic profiles only."""
import asyncio
from dataclasses import replace
import json
import os
import sqlite3
import pytest
from fastapi.testclient import TestClient
from backend.app import create_app
from backend.contracts import Settings
from backend.python_tool import PYTHON
from backend.sandbox import wasi_installed
from backend.tool_registry import ToolCall, ToolContext, execute, record_for
from backend.tool_routing import excludes_files


@pytest.mark.parametrize("request_text", ["Chat-only", "No files please", "don't write any files",
                                          "without saving a file", "do not create files"])
def test_chat_only(request_text):
    assert excludes_files(request_text)
    assert not excludes_files("Write files in this workspace")


def test_changed_final_code_needs_fresh_consent(monkeypatch):
    from backend.python_tool import verify_final_python, VERIFIERS
    from backend.contracts import VerificationReport
    ctx=ToolContext(Settings(verification="local"),trusted_tests="attached")
    ctx.state["ask_execution"]=True
    ctx.verification=VerificationReport(status="verified",method="python_tests",
        provenance="user",attempt=1,candidate_sha256="earlier",detail="earlier")
    async def never(*args):
        pytest.fail("Changed answer reached checker without fresh consent")
    monkeypatch.setattr(VERIFIERS,"check",never)
    asyncio.run(verify_final_python(ctx,"~~~python\nprint(42)\n~~~",{}))
    assert ctx.verification.status=="untested" and "approval" in ctx.verification.detail


def test_approval_is_transient_and_cancellation_is_terminal():
    async def scenario():
        ctx = ToolContext(Settings(verification="local"), trusted_tests="independent")
        call = ToolCall(name="python",call_id="approval",arguments=json.dumps(
            dict(code="pass",tests="model_tests",files={"data.txt":"example"})))
        run = record_for(call, PYTHON)
        seen = asyncio.Event()

        async def wait(record):
            assert record.inputs["files"] == {"data.txt":"example"}
            assert record.inputs["tests"] == "model_tests"
            assert record.inputs["attached_tests"] == "independent"
            seen.set()
            await asyncio.Event().wait()

        ctx.state.update(approve=wait, ask_execution=True)
        task = asyncio.create_task(execute(call,(PYTHON,),ctx,run=run))
        await asyncio.wait_for(seen.wait(), 2)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert run.status == "cancelled" and run.approval_ms is not None
        assert "files" not in run.inputs and "attached_tests" not in run.inputs
    asyncio.run(scenario())


@pytest.mark.parametrize("error",["timeout","execution_failed"])
def test_executor_failure_reason(error):
    async def fault(*args):
        if error=="timeout":
            await asyncio.sleep(2)
        raise OSError("private path")
    tool=replace(PYTHON, handler=fault, limits=replace(PYTHON.limits,timeout=.01))
    call=ToolCall(name="python",call_id="f",arguments='{"code":"pass"}')
    _,run=asyncio.run(execute(call,(tool,),ToolContext(Settings(verification="local"))))
    assert run.status=="failed" and run.error_code==error
    assert "private path" not in run.output


@pytest.mark.skipif(not wasi_installed(),reason="bundled WASI required")
def test_stream_is_not_exit_status():
    async def check():
        for code,ok in [('import sys\nprint("OK",file=sys.stderr)',True),
                        ('raise ValueError("specific failure")',False)]:
            call=ToolCall(name="python",call_id="test",arguments=json.dumps(dict(code=code)))
            _,run=await execute(call,(PYTHON,),ToolContext(Settings(verification="local")))
            raw=json.loads(run.output)
            assert run.ok==ok and (raw["exit_code"]==0)==ok
            assert ("OK" if ok else "specific failure") in raw["stderr"]
    asyncio.run(check())


@pytest.mark.skipif(not os.environ.get("CORE_ALPHA_LIVE") or not wasi_installed(),reason="opt-in local model and WASI")
def test_live_ordered_dedup(tmp_path):
    prompt="Chat only, no files. Implement Python unique(items) retaining first occurrence by equality, including unhashable lists. Return one Python code block. The attached tests cover three cases."
    checks="""from candidate import unique
def test_empty(): assert unique([])==[]
def test_order(): assert unique([3,1,3,2,1])==[3,1,2]
def test_lists(): assert unique([[2],[1],[2],[],[]])==[[2],[1],[]]
"""
    db=tmp_path/"fresh.db"
    with TestClient(create_app(db),base_url="http://localhost") as api:
        chat="/api/conversations/"+api.post("/api/conversations").json()["id"]
        api.post(chat+"/generate",json=dict(content=prompt,verification_tests=checks,
            allow_execution=True,settings=dict(verification="local",max_tokens=2400,
            tool_permissions=["sandbox_python"],auto_verify=True))).raise_for_status()
        m=api.get(chat).json()["messages"][-1]
        with sqlite3.connect(db) as conn:
            count=conn.execute("select count(*) from artifacts").fetchone()[0]
        print(json.dumps(dict(prompt=prompt,answer=m["content"],settings=m.get("settings"),
            report=m.get("verification_report"),metrics=m["metrics"],artifact_rows=count)))
        assert count==0 and not m.get("has_artifact") and not list(tmp_path.rglob("candidate.py"))
        assert m["verification_report"]["provenance"]=="user"
        assert m["verification_report"]["status"]=="verified"
